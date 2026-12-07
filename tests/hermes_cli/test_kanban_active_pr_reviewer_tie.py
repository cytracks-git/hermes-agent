"""active_pr: veredito do revisor no MESMO segundo do ``changes_requested``.

O revisor comenta o PR (com URL) e chama ``request_changes`` dentro do mesmo
segundo. A guarda exigia evento de handoff ``created_at >`` o comentario, entao
o implementador ficava preso ate a janela de 24h vencer. Medido no board atlas:
t_d84b34fd (199 ``respawn_guarded``) e t_d61568d0 (337), ambos com o
``commented`` do revisor e o ``changes_requested`` do run de review no mesmo
segundo.

A excecao so vale com proveniencia gravada pelo proprio lifecycle: autor do
comentario = revisor do ``changes_requested``; run de review do mesmo perfil,
encerrado com esse desfecho naquele segundo e reivindicado a partir de
``review``; ``commented`` do revisor anterior ao veredito. Os demais empates
seguem guardados (fail closed).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd

PR = "https://github.com/example/repo/pull/44"


@pytest.fixture
def kanban_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch):
    """Relogio controlado: ``clock.set(t)`` congela ``time.time`` em ``t``."""

    class _Clock:
        def set(self, t: int) -> int:
            monkeypatch.setattr(time, "time", lambda: float(t))
            return t

    return _Clock()


def _review_run(conn, clock, tid: str) -> tuple[int, int]:
    """dev abre o PR, pede revisao; ``reviewer`` reivindica. Devolve
    ``(run_id do review, segundo T do veredito)``."""
    t0 = int(time.time()) - 600
    clock.set(t0)
    claimed = kb.claim_task(conn, tid)
    kb.add_comment(conn, tid, author="dev", body=f"Opened {PR}")
    clock.set(t0 + 10)
    assert kb.request_review(
        conn, tid, summary="PR ready", reviewer="reviewer",
        expected_run_id=claimed.current_run_id,
    )
    clock.set(t0 + 20)
    rclaim = kb.claim_review_task(conn, tid)
    assert rclaim is not None
    return rclaim.current_run_id, clock.set(t0 + 60)


def _verdict(conn, tid: str, run_id: int, comment_author: str = "reviewer") -> None:
    kb.add_comment(conn, tid, author=comment_author, body=f"REPROVA {PR} head abc")
    ok, implementer = kb.request_changes(conn, tid, reason="fix", expected_run_id=run_id)
    assert (ok, implementer) == (True, "dev")


def _tie_task(conn, clock, title: str) -> tuple[str, int, int]:
    tid = kb.create_task(conn, title=title, assignee="dev")
    run_id, t = _review_run(conn, clock, tid)
    return tid, run_id, t


# --- Positivo ---------------------------------------------------------------

def test_reviewer_verdict_same_second_lifts_active_pr(kanban_home, clock) -> None:
    with kbc.connect() as conn:
        tid, run_id, t = _tie_task(conn, clock, "tie")
        _verdict(conn, tid, run_id)
        ts = {r[0]: r[1] for r in conn.execute(
            "SELECT kind, created_at FROM task_events WHERE task_id = ? "
            "AND kind IN ('commented', 'changes_requested') AND created_at = ?", (tid, t))}
        assert ts == {"commented": t, "changes_requested": t}  # empate real
        assert kb.get_task(conn, tid).status == "ready"
        assert kbd.check_respawn_guard(conn, tid) is None


# --- Negativos: o empate continua guardado ----------------------------------

def test_implementer_comment_same_second_stays_guarded(kanban_home, clock) -> None:
    with kbc.connect() as conn:
        tid, run_id, _ = _tie_task(conn, clock, "implementer tie")
        _verdict(conn, tid, run_id, comment_author="dev")
        assert kbd.check_respawn_guard(conn, tid) == "active_pr"


def test_newer_same_second_comment_by_other_author_decides(kanban_home, clock) -> None:
    """O comentario MAIS NOVO decide, inclusive dentro do mesmo segundo."""
    with kbc.connect() as conn:
        tid, run_id, _ = _tie_task(conn, clock, "newer same second")
        _verdict(conn, tid, run_id)
        kb.add_comment(conn, tid, author="dev", body=f"Reopened {PR}")
        assert kbd.check_respawn_guard(conn, tid) == "active_pr"


def test_reviewer_comment_after_the_verdict_stays_guarded(kanban_home, clock) -> None:
    with kbc.connect() as conn:
        tid, run_id, t = _tie_task(conn, clock, "later comment")
        _verdict(conn, tid, run_id)
        clock.set(t + 1)
        kb.add_comment(conn, tid, author="reviewer", body=f"Also see {PR}")
        assert kbd.check_respawn_guard(conn, tid) == "active_pr"


def test_reviewer_comment_without_changes_requested_stays_guarded(kanban_home, clock) -> None:
    with kbc.connect() as conn:
        tid, _run_id, _ = _tie_task(conn, clock, "no event")
        kb.add_comment(conn, tid, author="reviewer", body=f"Looked at {PR}")
        with kb.write_txn(conn):
            conn.execute("UPDATE tasks SET status = 'ready', claim_lock = NULL, "
                         "current_run_id = NULL WHERE id = ?", (tid,))
        assert kbd.check_respawn_guard(conn, tid) == "active_pr"


def test_same_second_assign_and_reassign_stay_guarded(kanban_home, clock) -> None:
    with kbc.connect() as conn:
        clock.set(int(time.time()) - 30)
        assigned = kb.create_task(conn, title="assign tie", assignee="dev")
        kb.add_comment(conn, assigned, author="dev", body=f"Opened {PR}")
        assert kb.assign_task(conn, assigned, "closer") is True
        assert kbd.check_respawn_guard(conn, assigned) == "active_pr"

        reassigned = kb.create_task(conn, title="reassign tie", assignee="dev")
        kb.add_comment(conn, reassigned, author="closer", body=f"Opened {PR}")
        assert kb.reassign_task(conn, reassigned, "closer", reclaim_first=True) is True
        assert kbd.check_respawn_guard(conn, reassigned) == "active_pr"


# --- Proveniencia ausente ou malformada: fail closed -------------------------

def _set_payload(kind: str, payload):
    def apply(conn, tid, run_id):
        conn.execute("UPDATE task_events SET payload = ? WHERE task_id = ? AND kind = ?",
                     (payload, tid, kind))
    return apply


def _sql(stmt: str):
    def apply(conn, tid, run_id):
        conn.execute(stmt, {"tid": tid, "run": run_id})
    return apply


@pytest.mark.parametrize("corrupt", [
    _set_payload("changes_requested", "not json"),
    _set_payload("changes_requested", '["reviewer"]'),
    _set_payload("changes_requested", '{"implementer": "dev"}'),
    _set_payload("changes_requested", '{"implementer": "dev", "reviewer": "other"}'),
    _set_payload("changes_requested", '{"implementer": "reviewer", "reviewer": "reviewer"}'),
    _set_payload("commented", "not json"),
    _set_payload("commented", '{"author": "dev", "len": 1}'),
    _sql("UPDATE task_events SET run_id = NULL WHERE task_id = :tid AND kind = 'changes_requested'"),
    _sql("UPDATE task_runs SET profile = 'dev' WHERE id = :run"),
    _sql("UPDATE task_runs SET outcome = 'blocked' WHERE id = :run"),
    _sql("UPDATE task_runs SET ended_at = ended_at + 1 WHERE id = :run"),
    _sql("UPDATE task_runs SET started_at = ended_at + 1 WHERE id = :run"),
    _sql("UPDATE task_events SET payload = '{}' WHERE task_id = :tid AND kind = 'claimed' "
         "AND run_id = :run"),
    _sql("DELETE FROM task_events WHERE task_id = :tid AND kind = 'commented' "
         "AND payload LIKE '%reviewer%'"),
    _sql("UPDATE task_events SET id = id + 1000 WHERE task_id = :tid AND kind = 'commented' "
         "AND payload LIKE '%reviewer%'"),
], ids=[
    "cr-not-json", "cr-not-object", "cr-no-reviewer", "cr-other-reviewer",
    "cr-reviewer-is-implementer", "commented-not-json", "commented-other-author",
    "cr-no-run", "run-other-profile", "run-other-outcome", "run-ended-other-second",
    "run-started-after-comment", "run-not-claimed-from-review", "no-commented-event",
    "commented-after-verdict",
])
def test_missing_or_malformed_provenance_stays_guarded(kanban_home, clock, corrupt) -> None:
    with kbc.connect() as conn:
        tid, run_id, _ = _tie_task(conn, clock, "malformed")
        _verdict(conn, tid, run_id)
        assert kbd.check_respawn_guard(conn, tid) is None  # controle: libera antes
        with kb.write_txn(conn):
            corrupt(conn, tid, run_id)
        assert kbd.check_respawn_guard(conn, tid) == "active_pr"
