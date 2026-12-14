"""Contrato de espera de cota: relógio controlado, DB e homes reais e isolados."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def lab(tmp_path, monkeypatch, all_assignees_spawnable):
    home = tmp_path / ".hermes"
    profile = home / "profiles" / "worker"
    profile.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "300")
    monkeypatch.setenv("HERMES_KANBAN_CRASH_GRACE_SECONDS", "0")
    monkeypatch.setattr(kbd, "_memory_pressure_level", lambda: "normal")
    monkeypatch.setattr(kb, "_pid_alive", lambda pid: False)
    clock = [2_000_000_000]
    monkeypatch.setattr(kbd.time, "time", lambda: clock[0])
    kbd._recent_worker_exits.clear()
    kb.init_db()
    (profile / "config.yaml").write_text(
        "model:\n  provider: xai-oauth\n  default: primary-model\n"
        "fallback_providers:\n  - provider: openai-codex\n    model: backup-model\n"
    )
    return home, profile, clock


def pool(profile, *, reset, fallback=False, exhausted=True):
    # Canário exclusivamente de teste; não é credencial funcional.
    entries = {
        "xai-oauth": [
            {
                "last_status": "exhausted" if exhausted else "ok",
                "last_error_code": 402 if exhausted else None,
                "last_error_reset_at": reset,
                "access_token": "CANARY_NOT_A_REAL_SECRET",
            }
        ]
    }
    entries["openai-codex"] = [
        {
            "last_status": "ok" if fallback else "exhausted",
            "last_error_code": None if fallback else 429,
            "last_error_reset_at": None if fallback else reset,
            "refresh_token": "CANARY_NOT_A_REAL_SECRET",
        }
    ]
    (profile / "auth.json").write_text(json.dumps({"credential_pool": entries}))


def card(conn, tid):
    task = kb.get_task(conn, tid)
    assert task is not None
    return task


def limited(conn, tid, clock):
    task = card(conn, tid)
    if task.status != "running":
        kb.claim_task(conn, tid)
    kbd._set_worker_pid(conn, tid, 987654)
    kbd._record_worker_exit(987654, 75 << 8)
    kbd.detect_crashed_workers(conn)
    assert card(conn, tid).consecutive_failures == 0
    assert (
        conn.execute(
            "SELECT ended_at FROM task_runs WHERE task_id=? ORDER BY id DESC LIMIT 1",
            (tid,),
        ).fetchone()[0]
        == clock[0]
    )


def tick(conn, captured, **kwargs):
    def spawn(task, workspace, board=None):
        captured.append((task.model_override, task.provider_override))
        return None

    return kbd.dispatch_once(conn, spawn_fn=spawn, reconcile_orphans=False, **kwargs)


@pytest.mark.parametrize("lane", ["ready", "review"])
def test_wait_survives_ticks_and_connection_then_reopens_at_reset(lab, lane):
    home, profile, clock = lab
    reset = clock[0] + 3600
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="quota", assignee="worker")
        limited(conn, tid, clock)
        if lane == "review":
            conn.execute("UPDATE tasks SET status='review' WHERE id=?", (tid,))
            conn.commit()
        pool(profile, reset=reset)
        before_auth = (profile / "auth.json").read_bytes()
        captured = []
        for i in range(8):
            clock[0] = reset - 3600 + i * 400
            tick(conn, captured)
        assert captured == []
        assert conn.execute("SELECT count(*) FROM task_runs WHERE task_id=?", (tid,)).fetchone()[0] == 1
        waits = conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND kind='quota_wait'",
            (tid,),
        ).fetchall()
        assert len(waits) == 1
        assert json.loads(waits[0][0])["retry_at"] == reset
        assert json.loads(waits[0][0])["lane"] == lane
        assert kb._task_status(conn, tid) == "scheduled"
        assert (
            conn.execute(
                "SELECT count(*) FROM task_events WHERE task_id=? AND kind='respawn_guarded'",
                (tid,),
            ).fetchone()[0]
            == 0
        )
        snapshot = list(conn.iterdump())
        tick(conn, captured, dry_run=True)
        assert snapshot == list(conn.iterdump())
        assert (profile / "auth.json").read_bytes() == before_auth
    # Uma conexão nova não perde o deadline nem antecipa o despacho.
    with kbc.connect() as conn:
        clock[0] = reset - 1
        tick(conn, captured)
        assert captured == []
        clock[0] = reset
        assert not tick(conn, captured, dry_run=True).spawned
        assert kb._task_status(conn, tid) == "scheduled"
        tick(conn, captured)
        assert len(captured) == 1
        assert kb._retry_status_for_run(conn, tid) == lane
        assert card(conn, tid).consecutive_failures == 0
        assert "CANARY_NOT_A_REAL_SECRET" not in "\n".join(conn.iterdump())


@pytest.mark.parametrize("case", ["fallback", "pin", "backoff", "healthy", "unreadable", "profile-isolation"])
def test_route_policy_and_bounded_retry(lab, case):
    home, profile, clock = lab
    captured = []
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title=case, assignee="worker")
        reset = clock[0] + 3600
        pool(
            profile,
            reset=reset,
            fallback=case in {"fallback", "pin"},
            exhausted=case != "healthy",
        )
        if case == "pin":
            conn.execute(
                "UPDATE tasks SET model_override='primary-model', provider_override='xai-oauth' WHERE id=?",
                (tid,),
            )
            conn.commit()
        if case == "unreadable":
            (profile / "auth.json").write_text("{not-json")
        if case == "backoff":
            pool(profile, reset=None)
            limited(conn, tid, clock)
        if case == "profile-isolation":
            other = home / "profiles" / "other"
            other.mkdir()
            (other / "config.yaml").write_bytes((profile / "config.yaml").read_bytes())
            pool(other, reset=None, exhausted=False, fallback=True)
            other_id = kb.create_task(conn, title="healthy-other", assignee="other")
        tick(conn, captured)
        if case in {"fallback", "healthy", "profile-isolation"}:
            assert len(captured) == 1
            if case == "fallback":
                assert captured[0] == ("backup-model", "openai-codex")
                assert card(conn, tid).model_override is None
            if case == "profile-isolation":
                assert kb._task_status(conn, tid) == "scheduled"
                assert kb._task_status(conn, other_id) == "running"
        else:
            assert captured == []
        if case == "backoff":
            delays = []
            for _ in range(9):
                wait = json.loads(
                    conn.execute(
                        "SELECT payload FROM task_events WHERE task_id=? AND kind='quota_wait' ORDER BY id DESC LIMIT 1",
                        (tid,),
                    ).fetchone()[0]
                )
                delays.append(wait["retry_at"] - clock[0])
                clock[0] = wait["retry_at"]
                tick(conn, captured)
                assert kb._task_status(conn, tid) == "running"
                limited(conn, tid, clock)
                tick(conn, captured)
            assert delays == sorted(delays)
            assert delays[1] > delays[0]
            assert delays[-1] == delays[-2] == 14400
        if case == "pin":
            clock[0] = reset
            tick(conn, captured)
            assert captured == [("primary-model", "xai-oauth")]


@pytest.mark.parametrize("option", ["api_key", "key_env", "api_key_env", "base_url", "paid", "missing"])
def test_ineligible_route_waits_without_publishing_config(lab, option):
    _, profile, clock = lab
    reset = clock[0] + 90
    pool(profile, reset=reset, fallback=True)
    config = profile / "config.yaml"
    text = config.read_text()
    if option == "paid":
        text = text.replace("openai-codex", "openai-api")
    elif option == "missing":
        text = text.replace("openai-codex", "qwen-oauth")
    else:
        text += f"    {option}: PRIVATE_CANARY\n"
    config.write_text(text)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="eligibility", assignee="worker")
        limited(conn, tid, clock)
        captured = []
        tick(conn, captured)
        assert not captured
        wait = conn.execute("SELECT payload FROM task_events WHERE kind='quota_wait'").fetchone()
        assert json.loads(wait[0])["skipped"] == [
            {"paid": "not_native_oauth", "missing": "no_pool"}.get(option, "custom_endpoint_or_key")
        ]
        assert "PRIVATE_CANARY" not in "\n".join(conn.iterdump())
        clock[0] = reset
        if option == "api_key":
            pool(profile, reset=None, exhausted=False, fallback=True)
        tick(conn, captured)
        assert captured == [(None, None)]


def test_rate_limited_cycles(lab):
    _, profile, clock = lab
    reset = clock[0] + 1800
    captured = []
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="cycles", assignee="worker")
        for _ in range(6):
            if tick(conn, captured).spawned:
                pool(profile, reset=reset)
                limited(conn, tid, clock)
            clock[0] += 300
        count = conn.execute(
            "SELECT COUNT(*) FROM task_runs WHERE task_id=? AND outcome='rate_limited'",
            (tid,),
        ).fetchone()[0]
        assert count == 1, f"6 cycles: {count} rate_limited"
        assert clock[0] == reset
        assert tick(conn, captured).spawned
        assert len(captured) == 2


def test_tries_configured_routes_once_before_backoff(lab):
    _, profile, clock = lab
    pool(profile, reset=None, exhausted=False, fallback=True)
    config = profile / "config.yaml"
    config.write_text(config.read_text() + "  - provider: openai-codex\n    model: third-model\n")
    captured = []
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="fallback order", assignee="worker")
        for route in [
            (None, None),
            ("backup-model", "openai-codex"),
            ("third-model", "openai-codex"),
        ]:
            assert tick(conn, captured).spawned
            assert captured[-1] == route
            limited(conn, tid, clock)
        assert not tick(conn, captured).spawned
        assert kb._task_status(conn, tid) == "scheduled"
        clock[0] += 1200
        assert tick(conn, captured).spawned
        assert captured[-1] == (None, None)


def test_dead_fallback_does_not_mask_renewal(lab):
    _, profile, clock = lab
    pool(profile, reset=clock[0] + 600, fallback=True)
    auth = profile / "auth.json"
    data = json.loads(auth.read_text())
    data["credential_pool"]["openai-codex"][0]["last_status"] = "dead"
    auth.write_text(json.dumps(data))
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="dead", assignee="worker")
        assert not tick(conn, []).spawned
        event = kb._latest_event(conn, tid, "quota_wait")
        assert event
        wait = json.loads(event["payload"])
        assert wait["skipped"] == ["dead_pool"]
        assert wait["retry_at"] == clock[0] + 600


def test_known_reset_beats_unknown_exhausted_fallback(lab):
    _, profile, clock = lab
    reset = clock[0] + 3600
    pool(profile, reset=reset)
    auth = profile / "auth.json"
    data = json.loads(auth.read_text())
    data["credential_pool"]["openai-codex"][0]["last_error_reset_at"] = None
    auth.write_text(json.dumps(data))
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="known", assignee="worker")
        assert not tick(conn, []).spawned
        event = kb._latest_event(conn, tid, "quota_wait")
        assert event and json.loads(event["payload"])["retry_at"] == reset


def test_claim_changes_invalidate_fallback(lab):
    from dataclasses import replace
    from hermes_cli.kanban_quota import quota_plan, routed_task

    _, profile, clock = lab
    pool(profile, reset=clock[0] + 600, fallback=True)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="claim", assignee="worker")
        plan = quota_plan(conn, tid)
        assert plan.fallback
        claimed = kb.claim_task(conn, tid)
        assert claimed
        for changed in (replace(claimed, model_override="pinned"), replace(claimed, assignee="other")):
            assert routed_task(conn, changed, plan) == changed
        assert not kb._latest_event(conn, tid, "quota_route")


def test_wait_does_not_wake_a_manual_schedule(lab):
    _, profile, clock = lab
    pool(profile, reset=clock[0] + 60)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="manual", assignee="worker")
        assert not tick(conn, []).spawned
        assert kb.unblock_task(conn, tid)
        assert kb.schedule_task(conn, tid, reason="manual")
        clock[0] += 60
        assert not tick(conn, []).spawned
        assert kb._task_status(conn, tid) == "scheduled"


@pytest.mark.linux_only
def test_unreadable_pool_and_restored_access(lab):
    import os

    _, profile, clock = lab
    pool(profile, reset=None, exhausted=False)
    auth = profile / "auth.json"
    if os.geteuid() == 0:
        pytest.skip("root ignora chmod; exige usuário comum")
    with kbc.connect() as conn:
        kb.create_task(conn, title="permission", assignee="worker")
        auth.chmod(0)
        try:
            with pytest.raises(PermissionError):
                auth.read_bytes()
            assert not tick(conn, []).spawned
            wait = json.loads(
                conn.execute("SELECT payload FROM task_events WHERE kind='quota_wait'").fetchone()[0]
            )
            assert wait["reason"] == "quota_state_unreadable"
        finally:
            auth.chmod(0o600)
        clock[0] = wait["retry_at"]
        assert tick(conn, []).spawned


def test_metadata_projection_and_read_only_planning(lab):
    from hermes_cli.kanban_quota import _pool_metadata
    from hermes_cli import config_effective as effective

    _, profile, clock = lab
    pool(profile, reset=clock[0] + 10)
    entry = _pool_metadata(profile)["xai-oauth"][0]
    assert entry.model_dump() == {
        "last_status": "exhausted",
        "last_error_code": 402,
        "last_error_reset_at": clock[0] + 10,
    }
    with kbc.connect() as conn:
        kb.create_task(conn, title="read only", assignee="worker")
        assert not tick(conn, [], dry_run=True).spawned
        path = str(profile / "config.yaml")
        assert path not in effective._EFFECTIVE_CACHE
        assert path not in effective._config._RAW_CONFIG_CACHE
        assert path not in effective._LAST_GOOD_USER_RAW
        assert not (profile / "backups").exists()


@pytest.mark.linux_only
def test_fallback_child_argv_and_exit(lab, monkeypatch):
    import os
    import sys

    _, profile, clock = lab
    pool(profile, reset=clock[0] + 3600, fallback=True)
    # Subprocesso real, sem CLI de agente ou rede. Só o executável é substituído.
    probe = "import sys;print(*sys.argv[1:]);sys.exit(75)"
    monkeypatch.setattr(kbd, "_resolve_hermes_argv", lambda: [sys.executable, "-c", probe])
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="worker argv", assignee="worker")
        result = kbd.dispatch_once(conn, reconcile_orphans=False)
        assert result.spawned
        task = kb.get_task(conn, tid)
        assert task and task.worker_pid
        pid = task.worker_pid
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 75
        log = (kb.worker_logs_dir() / f"{tid}.log").read_text()
        assert "-m backup-model --provider openai-codex" in log
        kbd._record_worker_exit(pid, status)
        kbd.detect_crashed_workers(conn)
        assert not tick(conn, []).spawned
        task = kb.get_task(conn, tid)
        assert task and task.model_override is None
        assert conn.execute("SELECT outcome FROM task_runs").fetchone()[0] == "rate_limited"


def test_worker_does_not_reselect_profile_fallback(lab, monkeypatch):
    from hermes_cli.fallback_config import get_fallback_chain
    from agent.delegation_context import non_dispatcher_owned_context

    config = {"fallback_providers": [{"provider": "openai-api", "model": "other"}]}
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_test")
    assert not get_fallback_chain(config)
    with non_dispatcher_owned_context():
        assert get_fallback_chain(config) == config["fallback_providers"]
