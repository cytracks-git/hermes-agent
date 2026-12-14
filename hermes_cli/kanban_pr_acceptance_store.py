"""Persist acceptance with the same ownership snapshot as the terminal write."""

from __future__ import annotations

import json

from hermes_cli.kanban_db_connect import write_txn
from hermes_cli.kanban_pr_acceptance import _PR, collect_acceptance, collect_review_head


def _snapshot(conn, task_id):
    row = conn.execute(
        "SELECT current_run_id, status, completion_contract, idempotency_key, "
        "(SELECT MAX(id) FROM task_events WHERE task_id=tasks.id AND kind='pr_requested'), "
        "assignee "
        "FROM tasks WHERE id=?",
        (task_id,),
    ).fetchone()
    return tuple(row) if row else None


def prepare_acceptance(conn, task_id, expected_run_id, metadata):
    snapshot = _snapshot(conn, task_id)
    if snapshot is None:
        return False
    run_id, status, contract, key, request_id, assignee = snapshot
    meta = metadata if isinstance(metadata, dict) else {}
    published_pr = meta.get("published_pr")
    match = _PR.fullmatch(published_pr) if isinstance(published_pr, str) else None
    if "published_pr" in meta and not match:
        return False
    if (not contract or contract == "local-only") and not published_pr:
        return None
    if status not in {"running", "ready", "blocked", "review"} or (
        expected_run_id is not None and run_id != expected_run_id
    ):
        return False
    # Publicação vinculada uma só vez, inclusive no fechamento sem request_review.
    if match and (
        not contract or contract == "local-only" or contract.lower() == match[1].lower()
    ):
        with write_txn(conn):
            if _snapshot(conn, task_id) != snapshot:
                return False
            conn.execute(
                "UPDATE tasks SET completion_contract=? WHERE id=?",
                (published_pr, task_id),
            )
        contract = published_pr
        snapshot = (run_id, status, contract, key, request_id, assignee)
    if not contract or contract == "local-only":
        return False
    requested = None
    if request_id is not None:
        payload = conn.execute(
            "SELECT payload FROM task_events WHERE id=?", (request_id,)
        ).fetchone()[0]
        requested = json.loads(payload)["head_sha"]
    accepted = meta.get("accepted_sha")
    if (
        published_pr
        and isinstance(published_pr, str)
        and published_pr.lower() == contract.lower()
    ):
        published_pr = contract
    local_review = conn.execute(
        "SELECT 1 FROM task_events WHERE task_id=? AND kind='local_review_bound' "
        "AND json_extract(payload,'$.pr')=? COLLATE NOCASE",
        (task_id, contract),
    ).fetchone()
    if local_review and (not published_pr or published_pr == contract):
        receipt = collect_review_head(contract)
    else:
        receipt = collect_acceptance(contract, published_pr, accepted_sha=accepted)
    head = receipt.get("head_sha")
    # O pedido delimita o alvo, mas só o parecer declara o SHA julgado.
    # Um claim muda review para running; o evento sobrevive a essa transição.
    review = (
        (key or "").startswith("pr-opinion:")
        or assignee in {"revisor", "guardiao"}
        or meta.get("independent_review_on_accepted_sha")
        or "review_outcome" in meta
        or conn.execute(
            "SELECT 1 FROM task_events WHERE task_id=? AND kind='review_requested' LIMIT 1",
            (task_id,),
        ).fetchone()
    )
    if receipt["ok"] and (
        any(
            sha is not None and sha != head
            for sha in (
                accepted,
                meta.get("head_sha"),
                meta.get("head"),
                requested,
            )
        )
        or (review and not (accepted or meta.get("head_sha")))
    ):
        receipt.update(
            ok=False,
            classification="stale",
            detail="Review must name the exact current PR head in accepted_sha or head_sha.",
        )
    if receipt["ok"]:
        receipt["accepted_sha"] = head
    return snapshot, receipt


def record_acceptance(conn, task_id, acceptance):
    """Called under complete_task's write_txn, before its terminal UPDATE."""
    from hermes_cli.kanban_db import _append_event

    snapshot, receipt = acceptance
    if _snapshot(conn, task_id) != snapshot:
        return False
    if receipt["ok"] and (snapshot[3] or "").startswith("review-ci:"):
        # O pedido automático mais recente de cada perfil substitui os anteriores
        # daquele perfil, não os de outro revisor nem os pareceres manuais.
        if conn.execute(
            """
            WITH parents AS (SELECT p.id, p.idempotency_key, p.accepted_sha, p.completion_contract,
                                    p.delivery_status, p.status FROM tasks p JOIN task_links l
                             ON p.id=l.parent_id WHERE l.child_id=?),
            latest AS (
                SELECT MAX(e.id) AS event_id FROM task_events e JOIN parents p ON p.id=e.task_id
                WHERE e.kind='review_requested' AND json_extract(e.payload,'$.ci_child')=?
                GROUP BY json_extract(e.payload,'$.reviewer')
            )
            SELECT 1 FROM parents p
            WHERE (p.idempotency_key LIKE 'pr-opinion:%' OR p.id IN (
                SELECT task_id FROM task_events WHERE id IN (SELECT event_id FROM latest)
            )) AND (p.accepted_sha IS NOT ? OR p.completion_contract IS NOT ? COLLATE NOCASE
                    OR p.delivery_status='invalidated' OR p.status!='done') LIMIT 1
            """,
            (task_id, task_id, receipt["head_sha"], snapshot[2]),
        ).fetchone():
            receipt.update(
                ok=False,
                classification="stale",
                detail="Current-head opinions required.",
            )
    _append_event(conn, task_id, "pr_acceptance", receipt, run_id=snapshot[0])
    if not receipt["ok"]:
        detail = f"PR acceptance {receipt['classification']}: {receipt.get('detail', '')} {receipt['recovery']}"
        conn.execute(
            "UPDATE tasks SET last_failure_error=? WHERE id=?", (detail, task_id)
        )
    return receipt["ok"]
