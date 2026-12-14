"""A review handoff that names a published PR spawns a ``[ci]`` child whose
completion is the PR's exact-head CI, so CI waits never sit on (and never
block-loop) the implementation card. Real SQLite + local GitHub HTTP contract.
"""

import json

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect
from tests.hermes_cli.test_kanban_pr_acceptance import github  # noqa: F401  (fixture)

PR = "https://github.com/acme/repo/pull/7"


def _children(conn, tid):
    return [
        r[0]
        for r in conn.execute(
            "SELECT child_id FROM task_links WHERE parent_id=?", (tid,)
        )
    ]


def _review(conn, tid, run_id, **metadata):
    assert kb.request_review(
        conn,
        tid,
        summary="done",
        metadata=metadata or None,
        reviewer="revisor",
        expected_run_id=run_id,
    )


def test_review_with_published_pr_spawns_ci_child_gated_on_latest_exact_head(github):  # noqa: F811
    sha = "a" * 40
    with connect() as conn:
        tid = kb.create_task(conn, title="impl", assignee="executor")
        run = kb.claim_task(conn, tid).current_run_id
        _review(conn, tid, run, published_pr=PR, head_sha=sha)
        (child_id,) = _children(conn, tid)
        child = kb.get_task(conn, child_id)
        assert child is not None
        assert child.assignee == "default" and child.assignee != "executor"
        parent = kb.get_task(conn, tid)
        assert parent is not None and parent.completion_contract == PR
        assert parent.assignee == "revisor"
        assert child.completion_contract == PR
        assert child.status == "todo"  # waits for the implementation review
        assert sha[:8] in child.title and child.title.startswith("[ci]")
        payload = json.loads(
            conn.execute(
                "SELECT payload FROM task_events WHERE task_id=? AND kind='review_requested'",
                (tid,),
            ).fetchone()[0]
        )
        assert payload["ci_child"] == child_id

        # Re-review after changes reuses the same CI card (no fan-out per round).
        review_run = kb.claim_review_task(conn, tid).current_run_id
        assert kb.request_changes(conn, tid, reason="fix", expected_run_id=review_run)[
            0
        ]
        run = kb.claim_task(conn, tid).current_run_id
        assert kb.request_review(
            conn,
            tid,
            expected_run_id=run,
            metadata={"published_pr": PR, "head_sha": "c" * 40},
        )
        resumed = kb.get_task(conn, tid)
        assert resumed is not None and resumed.assignee == "revisor"
        assert _children(conn, tid) == [child_id]
        assert "c" * 40 in kb.list_comments(conn, child_id)[-1].body

        claimed = kb.claim_review_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        approved = {"review_outcome": "approved"}
        assert not kb.complete_task(
            conn, tid, expected_run_id=run, metadata=dict(approved, accepted_sha=sha)
        )
        github.update(head="c" * 40, conclusion="pending")
        assert not kb.complete_task(
            conn, tid, expected_run_id=run, summary="miolo PASSA", metadata=approved
        )
        pending = kb.get_task(conn, tid)
        assert pending is not None and "exact current PR head" in (
            pending.last_failure_error or ""
        )
        assert kb.complete_task(
            conn, tid, expected_run_id=run, metadata=dict(approved, head_sha="c" * 40)
        )
        parent = kb.get_task(conn, tid)
        assert parent is not None and parent.accepted_sha == "c" * 40
        sha = "c" * 40
        assert kb.get_task(conn, child_id).status == "ready"

        # Negative controls: an old-head success and a latest cancelled rerun
        # (over an older success) both refuse the CI card.
        github.update(conclusion="success", head=sha, stale=True)
        assert not kb.complete_task(conn, child_id, metadata={"published_pr": PR})
        github.pop("stale")
        github.update(
            conclusion="cancelled", extra_runs=[{"id": 41, "conclusion": "success"}]
        )
        assert not kb.complete_task(conn, child_id, metadata={"published_pr": PR})
        assert kb.get_task(conn, child_id).status != "done"
        # Positive control: latest run success over a superseded cancelled one.
        github.update(
            conclusion="success", extra_runs=[{"id": 41, "conclusion": "cancelled"}]
        )
        assert kb.complete_task(conn, child_id, metadata={"published_pr": PR})
        assert kb.get_task(conn, child_id).status == "done"


def test_review_without_valid_pr_spawns_no_ci_child(github):  # noqa: F811
    with connect() as conn:
        plain = kb.create_task(conn, title="no pr", assignee="executor")
        _review(conn, plain, kb.claim_task(conn, plain).current_run_id, commit="abc")
        assert _children(conn, plain) == []


@pytest.mark.parametrize(
    "publication",
    [
        {"url": PR, "head_sha": "a" * 40},
        "https://github.com/acme/repo/pulls",
        {},
        None,
        "",
    ],
)
def test_invalid_publication_refused_before_ending_run(github, publication):  # noqa: F811
    with connect() as conn:
        tid = kb.create_task(conn, title="impl", assignee="executor")
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        before = list(conn.iterdump())
        metadata = {"published_pr": publication}
        ok, reason = kb.request_review(
            conn,
            tid,
            reviewer="revisor",
            expected_run_id=run,
            metadata=metadata,
            with_reason=True,
        )
        assert not ok and "published_pr" in reason
        assert not kb.complete_task(conn, tid, expected_run_id=run, metadata=metadata)
        assert list(conn.iterdump()) == before
        assert not github["requests"]
        _review(conn, tid, run, published_pr=PR)
        task = kb.get_task(conn, tid)
        assert task is not None and task.completion_contract == PR
        (coord,) = _children(conn, tid)
        claimed = kb.claim_review_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        assert kb.complete_task(
            conn,
            tid,
            expected_run_id=run,
            metadata={"accepted_sha": "a" * 40, "review_outcome": "approved"},
        )
        assert kb.complete_task(conn, coord)
        child = kb.get_task(conn, coord)
        assert child is not None and child.accepted_sha == "a" * 40


@pytest.mark.parametrize("contract", [PR, "acme/repo"])
def test_contract_review_resolves_pr_before_handoff(github, contract):  # noqa: F811
    a, b = "a" * 40, "b" * 40
    with connect() as conn:
        tid = kb.create_task(
            conn, title="impl", assignee="executor", completion_contract=contract
        )
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        before = list(conn.iterdump())
        ok, reason = kb.request_review(
            conn,
            tid,
            expected_run_id=run,
            metadata={"head_sha": a},
            reviewer="revisor" if contract != PR else None,
            with_reason=True,
        )
        error = "independent reviewer" if contract == PR else "published_pr"
        assert not ok and error in reason
        assert not kb.request_review(
            conn,
            tid,
            expected_run_id=run,
            reviewer="revisor",
            metadata={"published_pr": None},
        )
        assert list(conn.iterdump()) == before
        publication = {} if contract == PR else {"published_pr": PR}
        _review(conn, tid, run, head_sha=a, **publication)
        (coord,) = _children(conn, tid)
        assert a in kb.list_comments(conn, coord)[-1].body
        claimed = kb.claim_review_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        github.update(head=b)
        for evidence in ({}, {"accepted_sha": a}, {"accepted_sha": b}):
            assert not kb.complete_task(
                conn,
                tid,
                expected_run_id=run,
                metadata=dict(evidence, review_outcome="approved"),
            )
        assert kb.request_changes(
            conn, tid, reason="head changed", expected_run_id=run
        )[0]
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        assert kb.request_review(
            conn, tid, expected_run_id=claimed.current_run_id, metadata={"head_sha": b}
        )
        assert _children(conn, tid) == [coord]
        assert b in kb.list_comments(conn, coord)[-1].body
        claimed = kb.claim_review_task(conn, tid)
        assert claimed is not None
        assert kb.complete_task(
            conn,
            tid,
            expected_run_id=claimed.current_run_id,
            metadata={"head_sha": b, "review_outcome": "approved"},
        )
        assert kb.complete_task(conn, coord, metadata={"accepted_sha": b})
        for card in (tid, coord):
            row = conn.execute(
                "SELECT completion_contract, accepted_sha FROM tasks WHERE id=?",
                (card,),
            ).fetchone()
            assert tuple(row) == (PR, b)


@pytest.mark.parametrize("reviewer", [None, "Executor"])
@pytest.mark.parametrize("running", [False, True])
def test_pr_requires_independent_reviewer_before_handoff(github, reviewer, running):  # noqa: F811
    with connect() as conn:
        metadata = {"published_pr": PR, "head_sha": "a" * 40}
        tid = kb.create_task(conn, title="impl", assignee="executor")
        run = None
        if running:
            claimed = kb.claim_task(conn, tid)
            assert claimed is not None
            run = claimed.current_run_id
        before = list(conn.iterdump())
        ok, reason = kb.request_review(
            conn,
            tid,
            reviewer=reviewer,
            expected_run_id=run,
            metadata=metadata,
            with_reason=True,
        )
        assert not ok and "independent reviewer" in reason
        assert list(conn.iterdump()) == before
        assert kb.request_review(
            conn, tid, reviewer="revisor", expected_run_id=run, metadata=metadata
        )
        parent = kb.get_task(conn, tid)
        assert parent is not None and parent.completion_contract == PR
        (child_id,) = _children(conn, tid)
        child = kb.get_task(conn, child_id)
        assert (
            child is not None
            and child.assignee == "default"
            and child.completion_contract == PR
        )
