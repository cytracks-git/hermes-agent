"""`hermes pause` e `--dry-run` no dispatcher kanban, por TODOS os chamadores.

Defeitos medidos na revisao da janela PR25 (R-A / R-B):
- R-A: so o loop do gateway checava o ESTOP; ``hermes kanban dispatch`` e o
  nudge do dashboard chamavam ``dispatch_once`` direto e rodavam a fase de
  reclaim (reclaim de claim vencido, promote, reconcile) com a pausa ligada.
- R-B: ``dry_run=True`` rodava a mesma fase de reclaim antes de olhar o flag,
  entao a "previa" alterava o board.

Cada cenario tem controle: o mesmo board, sem pausa / sem dry_run, MUDA. Se o
fixture nao provocasse escrita, "nada mudou" nao provaria nada.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

from agent import estop
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    # O ESTOP olha HERMES_HOME e a raiz da frota; as duas apontam para o tmp.
    monkeypatch.setattr(estop, "_hermes_home", lambda: home)
    monkeypatch.setattr(estop, "_canonical_root", lambda: home)
    estop._logged_components.clear()
    kb.init_db()
    yield home
    estop._logged_components.clear()


@pytest.fixture
def spawns(monkeypatch):
    calls: list[str] = []

    def spy(task, workspace, board=None):
        calls.append(task.id)
        return None  # sem PID: nada de processo real

    monkeypatch.setattr(kbd, "_default_spawn", spy)
    monkeypatch.setattr(
        kbd, "resolve_dispatch_caps",
        lambda cfg=None: {"max_spawn": None, "max_in_progress": None,
                          "max_in_progress_per_profile": None, "default_assignee": None},
    )
    return calls


def _seed(conn) -> dict:
    """Board que QUALQUER fase de reclaim/promote/claim altera:
    - ``stale``: running com claim vencido e sem worker -> reclaim escreve;
    - ``child``: todo cujo pai esta done -> recompute_ready promove;
    - ``ready``: pronto -> claim + spawn."""
    stale = kb.create_task(conn, title="stale claim", assignee="alice")
    host = kb._claimer_id().split(":", 1)[0]
    kb.claim_task(conn, stale, claimer=f"{host}:worker")
    with kb.write_txn(conn):
        conn.execute("UPDATE tasks SET claim_expires = ? WHERE id = ?",
                     (int(time.time()) - 3600, stale))
    parent = kb.create_task(conn, title="parent", assignee="alice")
    p = kb.claim_task(conn, parent)
    assert kb.complete_task(conn, parent, expected_run_id=p.current_run_id)
    child = kb.create_task(conn, title="child", assignee="alice", parents=[parent])
    with kb.write_txn(conn):
        conn.execute("UPDATE tasks SET status='todo' WHERE id=?", (child,))
    ready = kb.create_task(conn, title="ready", assignee="alice")
    return {"stale": stale, "child": child, "ready": ready}


def _board_digest(conn) -> str:
    """Hash do CONTEUDO logico do board (todas as tabelas, todas as linhas)."""
    h = hashlib.sha256()
    for line in conn.iterdump():
        h.update(line.encode("utf-8", "surrogatepass"))
    return h.hexdigest()


def _digest() -> str:
    with kbc.connect() as conn:
        return _board_digest(conn)


def _dashboard_api():
    name = "hermes_dashboard_plugin_kanban_estop_dryrun_test"
    if name not in sys.modules:
        f = Path(__file__).resolve().parents[2] / "plugins" / "kanban" / "dashboard" / "plugin_api.py"
        spec = importlib.util.spec_from_file_location(name, f)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def _cli_args(dry_run: bool) -> argparse.Namespace:
    return argparse.Namespace(dry_run=dry_run, max=None, json=True,
                              failure_limit=kbd.DEFAULT_FAILURE_LIMIT)


def _gateway_dispatcher():
    from gateway.kanban_watchers_dispatcher import _DispatcherSettings, _KanbanDispatcher
    settings = _DispatcherSettings(
        interval=60.0, max_spawn=None, max_in_progress=None,
        failure_limit=kbd.DEFAULT_FAILURE_LIMIT, stale_timeout_seconds=0,
        reconcile_orphans=True, default_assignee=None, max_in_progress_per_profile=None,
    )
    return _KanbanDispatcher(kb, settings)


def _run_cli(dry_run, capsys):
    from hermes_cli import kanban_ops
    assert kanban_ops._cmd_dispatch(_cli_args(dry_run)) == 0
    return json.loads(capsys.readouterr().out)


# ── R-A: pausa barra o tick ANTES do reclaim, em cada chamador ──────────────

@pytest.mark.parametrize("caller", ["cli", "dashboard", "gateway"])
def test_pause_blocks_every_caller_before_reclaim(caller, kanban_home, spawns,
                                                  all_assignees_spawnable, capsys):
    with kbc.connect() as conn:
        ids = _seed(conn)
    before = _digest()
    estop.engage(reason="janela")

    if caller == "cli":
        out = _run_cli(False, capsys)
        assert out["paused"] is True and out["reclaimed"] == 0 and out["spawned"] == []
    elif caller == "dashboard":
        out = _dashboard_api().dispatch(dry_run=False, max_n=None, board=None)
        assert out["paused"] is True and out["reclaimed"] == 0 and out["spawned"] == []
    else:
        res = _gateway_dispatcher().tick_once_for_board("default")
        assert res.paused is True and res.reclaimed == 0 and res.spawned == []

    assert spawns == []
    assert _digest() == before, "pausa nao pode escrever no board"
    with kbc.connect() as conn:
        assert kb.get_task(conn, ids["stale"]).status == "running"

    # Controle positivo: mesma pausa levantada, o mesmo board e reclamado,
    # promovido e despachado — prova que o fixture provoca escrita.
    estop.disengage()
    with kbc.connect() as conn:
        res = kbd.dispatch_once(conn)
    assert res.paused is False
    assert res.reclaimed == 1
    assert res.promoted >= 1
    assert ids["ready"] in spawns
    assert _digest() != before
    with kbc.connect() as conn:
        assert kb.get_task(conn, ids["child"]).status != "todo"


def test_pause_also_blocks_dry_run_and_names_the_hold(kanban_home, spawns,
                                                      all_assignees_spawnable, capsys):
    with kbc.connect() as conn:
        _seed(conn)
    estop.engage()
    from hermes_cli import kanban_ops
    args = _cli_args(True)
    args.json = False
    assert kanban_ops._cmd_dispatch(args) == 0
    text = capsys.readouterr().out
    assert "Paused" in text and "Spawned" not in text
    assert kbd.describe_suppression([kbd.DispatchResult(paused=True)]) == "paused=1"


# ── R-B: dry_run nao altera o board ─────────────────────────────────────────

@pytest.mark.parametrize("caller", ["cli", "dashboard", "core"])
def test_dry_run_leaves_board_unchanged_and_still_reports(caller, kanban_home, spawns,
                                                          all_assignees_spawnable, capsys):
    with kbc.connect() as conn:
        ids = _seed(conn)
    before = _digest()

    if caller == "cli":
        out = _run_cli(True, capsys)
        spawned = [s["task_id"] for s in out["spawned"]]
        reclaimed = out["reclaimed"]
    elif caller == "dashboard":
        out = _dashboard_api().dispatch(dry_run=True, max_n=None, board=None)
        spawned = [s[0] for s in out["spawned"]]
        reclaimed = out["reclaimed"]
    else:
        with kbc.connect() as conn:
            res = kbd.dispatch_once(conn, dry_run=True)
        spawned = [s[0] for s in res.spawned]
        reclaimed = res.reclaimed

    assert _digest() == before, "dry_run nao pode escrever no board"
    assert spawns == [], "dry_run nao pode chamar spawn"
    assert reclaimed == 0
    # Continua util: reporta o que despacharia AGORA.
    assert spawned == [ids["ready"]]

    # Controle negativo do fixture: o tick real no mesmo board escreve.
    with kbc.connect() as conn:
        res = kbd.dispatch_once(conn, dry_run=False)
    assert res.reclaimed == 1
    assert _digest() != before


def test_dry_run_does_not_persist_default_assignee_or_guard_event(kanban_home, spawns,
                                                                  all_assignees_spawnable):
    """Contrato preexistente mantido: dry_run nao grava default_assignee nem
    evento ``respawn_guarded``."""
    with kbc.connect() as conn:
        orphan = kb.create_task(conn, title="sem dono")
        before = _board_digest(conn)
        res = kbd.dispatch_once(conn, dry_run=True, default_assignee="alice")
        assert orphan in res.auto_assigned_default
        assert kb.get_task(conn, orphan).assignee is None
        assert _board_digest(conn) == before
