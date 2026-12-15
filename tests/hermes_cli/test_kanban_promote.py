"""Tests for the kanban `promote` verb (issue #28822).

The realistic bug scenario from #28822 is: a child task ends up in
``todo`` with all its parents already ``done`` (because the
auto-promote daemon hasn't run, or a manual close raced it).
Direct-SQL setup is used to construct that state deterministically.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from hermes_cli import kanban as kb_cli
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    db_path = kb.kanban_db_path(board="default")
    kb._INITIALIZED_PATHS.discard(str(db_path.resolve()))
    kb.init_db()
    return home


@pytest.fixture
def conn(kanban_home):
    with kbc.connect() as c:
        yield c


def _stuck_todo(conn, *, parents_done=True, n_parents=1):
    """Build the #28822 scenario: child in 'todo' whose parents may
    have closed as 'done' without the auto-promote logic firing.
    """
    parent_ids = [
        kb.create_task(conn, title=f"parent{i}", assignee="setup")
        for i in range(n_parents)
    ]
    child_id = kb.create_task(
        conn, title="child", parents=parent_ids, assignee="setup"
    )
    assert kb.get_task(conn, child_id).status == "todo"
    if parents_done:
        for pid in parent_ids:
            conn.execute(
                "UPDATE tasks SET status='done' WHERE id=?", (pid,)
            )
    return child_id, parent_ids


def test_promote_stuck_todo_succeeds(conn):
    child, _ = _stuck_todo(conn, parents_done=True)
    ok, err = kb.promote_task(conn, child, actor="tester")
    assert ok and err is None
    assert kb.get_task(conn, child).status == "ready"


@pytest.mark.parametrize("with_parent", [False, True])
def test_promote_specified_triage_once(conn, with_parent):
    parents = [kb.create_task(conn, title="parent", assignee="setup")] if with_parent else []
    body = "91 ids recoded. Aceite: parecer do revisor."
    specified = kb.create_task(
        conn, title="T15 recode", assignee="revisor", body=body, triage=True, parents=parents,
    )
    original = kb.get_task(conn, specified)
    assert original is not None and original.status == "triage"
    before = kb.list_events(conn, specified)
    if parents:
        for dry_run in (True, False):
            ok, err = kb.promote_task(conn, specified, actor="rel", dry_run=dry_run)
            assert not ok and err and parents[0] in err
            assert kb.get_task(conn, specified) == original
            assert kb.list_events(conn, specified) == before
        assert kb.complete_task(conn, parents[0], summary="done")

    assert kb.promote_task(conn, specified, actor="rel", dry_run=True) == (True, None)
    assert kb.get_task(conn, specified) == original
    assert kb.list_events(conn, specified) == before

    assert kb.promote_task(conn, specified, actor="rel", reason="recovery") == (True, None)
    ok, err = kb.promote_task(conn, specified, actor="rel")
    assert not ok and err and "ready" in err
    task = kb.get_task(conn, specified)
    assert task is not None
    assert (task.status, task.body, task.assignee) == ("ready", body, "revisor")
    assert kb.parent_ids(conn, specified) == parents
    events = kb.list_events(conn, specified)
    assert events[:-1] == before
    assert events[-1].kind == "promoted_manual"
    assert events[-1].payload == {"actor": "rel", "reason": "recovery"}


@pytest.mark.parametrize("body, assignee", [
    ("", "revisor"), (" \t\n", "revisor"), (None, "revisor"), ("Review", None),
])
def test_promote_refuses_unspecified_triage(conn, body, assignee):
    empty = kb.create_task(conn, title="stub", body=body, assignee=assignee, triage=True)
    original = kb.get_task(conn, empty)
    assert original is not None and original.status == "triage"
    before = kb.list_events(conn, empty)
    for dry_run in (True, False):
        ok, err = kb.promote_task(conn, empty, actor="rel", dry_run=dry_run)
        assert not ok and err and "specify" in err
        assert kb.get_task(conn, empty) == original
        assert kb.list_events(conn, empty) == before


def test_promote_refuses_undone_parent_and_names_the_real_remedy(conn):
    # #106195: promotion must never report a 'ready' that the first claim reverts.
    child, (parent,) = _stuck_todo(conn, parents_done=False)
    ok, err = kb.promote_task(conn, child, actor="tester", reason="recovery")
    assert not ok
    assert err and parent in err
    assert kb.get_task(conn, child).status == "todo"
    assert kb.claim_task(conn, child) is None  # still gated; nothing pretended




# ---------------------------------------------------------------------------
# CLI `_cmd_promote` — bulk via `--ids` (the issue's anti-respawn use case:
# promote all children of a closed parent in one command).
# ---------------------------------------------------------------------------


def _promote_ns(task_id, *, ids=None, reason=None, force=False,
                dry_run=False, as_json=False):
    return argparse.Namespace(
        task_id=task_id,
        reason=list(reason or []),
        ids=list(ids or []) or None,
        force=force,
        dry_run=dry_run,
        json=as_json,
    )


def test_cli_promote_bulk_ids_promotes_all(kanban_home, capsys):
    with kbc.connect() as conn:
        parent = kb.create_task(conn, title="parent")
        children = [
            kb.create_task(conn, title=f"c{i}", parents=[parent])
            for i in range(3)
        ]
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (parent,))
    rc = kb_cli._cmd_promote(_promote_ns(children[0], ids=children[1:]))
    assert rc == 0
    out = capsys.readouterr().out
    for c in children:
        assert c in out
    with kbc.connect() as conn:
        for c in children:
            assert kb.get_task(conn, c).status == "ready"


