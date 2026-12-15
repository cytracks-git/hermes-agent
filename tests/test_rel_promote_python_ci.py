"""Contrato da CI exclusiva da base de promoção do fork."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github/workflows/rel-promote-python.yml"
)
HEAD = "${{ github.event.pull_request.head.sha }}"
BASE = "${{ github.event.pull_request.base.sha }}"
FOCAL = 'just test --fail-on-skip tests/hermes_cli/test_kanban_promote.py --junitxml="$RUNNER_TEMP/promote.xml"'
LINT = 'just check --base "$BASE_SHA"'


@pytest.fixture
def workflow():
    assert WORKFLOW.is_file(), "workflow de promoção ausente"
    return YAML(typ="safe").load(WORKFLOW.read_text(encoding="utf-8"))


def test_dedicated_pull_requests_only(workflow):
    assert workflow.keys() == {"name", "on", "permissions", "jobs"}
    assert workflow["on"] == {
        "pull_request": {
            "branches": ["base/rel-promote-1512"],
            "types": ["opened", "synchronize", "reopened", "ready_for_review"],
        }
    }
    assert workflow["permissions"] == {"contents": "read"}
    assert "secrets" not in json.dumps(workflow).lower()
    jobs = workflow["jobs"]
    assert jobs.keys() == {"tests", "lint", "gate"}
    assert len({job["name"] for job in jobs.values()}) == len(jobs)
    for job in jobs.values():
        assert job["runs-on"] == "ubuntu-latest"
        assert job["name"].startswith("Rel promote Python / ")


def _check_lane(job, lane):
    # Não permitir if, continue-on-error, troca de shell ou passos extras.
    assert job.keys() == {"name", "runs-on", "timeout-minutes", "outputs", "steps"}
    assert job["outputs"] == {"sha": "${{ steps.checkout.outputs.commit }}"}
    checkout, verify, setup, *commands = job["steps"]
    assert checkout.keys() == {"uses", "id", "with"}
    assert re.fullmatch(r"actions/checkout@[a-f0-9]{40}", checkout["uses"])
    assert checkout["id"] == "checkout"
    assert checkout["with"] == {
        "ref": HEAD,
        "persist-credentials": False,
        "fetch-depth": 0 if lane == "lint" else 1,
    }
    assert verify == {
        "env": {"HEAD_SHA": HEAD},
        "run": 'test "$(git rev-parse HEAD)" = "$HEAD_SHA"',
    }
    assert setup.keys() == {"uses", "with"}
    assert setup["uses"] == "./.github/actions/setup-pm"
    assert setup["with"]["test-environment"] == "true"
    if lane == "lint":
        assert setup["with"].keys() == {"test-environment"}
        assert commands == [{"env": {"BASE_SHA": BASE}, "run": LINT}]
        return
    assert setup["with"].keys() == {"test-environment", "packages", "extras"}
    assert set(setup["with"]["packages"].split(",")) == {"pnpm", "ripgrep"}
    assert "all" in json.loads(setup["with"]["extras"])
    focal, report, suite = commands
    limits = {"HERMES_TEST_WORKERS": "4", "PYTHON_CPU_COUNT": "4"}
    assert focal == {"run": FOCAL, "env": limits}
    assert report.keys() == {"shell", "run"} and report["shell"] == "python"
    assert suite == {"run": "just test-all", "env": limits}


@pytest.mark.parametrize("lane", ["tests", "lint"])
def test_required_commands(workflow, lane):
    _check_lane(workflow["jobs"][lane], lane)


@pytest.mark.parametrize("lane,index", [("tests", 3), ("tests", -1), ("lint", -1)])
@pytest.mark.parametrize("mutation", ["true", "masked", "skipped", "ignored"])
def test_no_silent_success(workflow, lane, index, mutation):
    job = workflow["jobs"][lane]
    _check_lane(job, lane)
    step = job["steps"][index]
    step.update(
        {
            "true": {"run": "true"},
            "masked": {"run": step["run"] + " || true"},
            "skipped": {"if": False},
            "ignored": {"continue-on-error": True},
        }[mutation]
    )
    with pytest.raises(AssertionError):
        _check_lane(job, lane)


def _execute(step, env, tmp_path):
    # Executa a decisão do YAML, sem reproduzir a lógica no teste.
    assert step["shell"] == "python"
    return subprocess.run(
        [sys.executable, "-I", "-c", step["run"]],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )


@pytest.mark.parametrize(
    "outcome", ["passed", "skipped", "failure", "error", "empty", "unrelated"]
)
def test_focal_requires_execution(workflow, tmp_path, outcome):
    report = workflow["jobs"]["tests"]["steps"][4]
    module = (
        "other" if outcome == "unrelated" else "tests.hermes_cli.test_kanban_promote"
    )
    status = f"<{outcome}/>" if outcome in {"skipped", "failure", "error"} else ""
    case = (
        ""
        if outcome == "empty"
        else f'<testcase classname="{module}" name="test_promote">{status}</testcase>'
    )
    (tmp_path / "promote.xml").write_text(
        f"<testsuites><testsuite>{case}</testsuite></testsuites>", encoding="utf-8"
    )
    result = _execute(report, {"RUNNER_TEMP": str(tmp_path)}, tmp_path)
    if outcome == "passed":
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1 and "promotion tests" in result.stderr


def _gate(workflow):
    job = workflow["jobs"]["gate"]
    assert job.keys() == {"name", "if", "needs", "runs-on", "permissions", "steps"}
    assert job["if"] == "always()"
    assert job["needs"] == ["tests", "lint"]
    assert job["permissions"] == {}
    (step,) = job["steps"]
    assert step.keys() == {"shell", "env", "run"}
    assert step["env"] == {
        "HEAD_SHA": HEAD,
        "TESTS_RESULT": "${{ needs.tests.result }}",
        "TESTS_SHA": "${{ needs.tests.outputs.sha }}",
        "LINT_RESULT": "${{ needs.lint.result }}",
        "LINT_SHA": "${{ needs.lint.outputs.sha }}",
    }
    return step


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({}, id="success"),
        pytest.param({"HEAD_SHA": "b" * 40}, id="both-checkouts-stale"),
        *[
            pytest.param(
                dict.fromkeys(("HEAD_SHA", "TESTS_SHA", "LINT_SHA"), sha), id=label
            )
            for label, sha in [
                ("empty", ""),
                ("short", "abcdef"),
                ("not-hex", "x" * 40),
            ]
        ],
        *[
            pytest.param({f"{job}_RESULT": state}, id=f"{job}-{state or 'missing'}")
            for job in ("TESTS", "LINT")
            for state in ("failure", "skipped", "cancelled", "")
        ],
        *[
            pytest.param({f"{job}_SHA": sha}, id=f"{job}-{label}")
            for job in ("TESTS", "LINT")
            for label, sha in [("wrong-sha", "b" * 40), ("missing-sha", "")]
        ],
    ],
)
def test_gate(workflow, tmp_path, changes):
    env = dict.fromkeys(("HEAD_SHA", "TESTS_SHA", "LINT_SHA"), "a" * 40)
    env.update(TESTS_RESULT="success", LINT_RESULT="success")
    result = _execute(_gate(workflow), env | changes, tmp_path)
    if changes:
        assert result.returncode == 1 and "invalid Python evidence" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
