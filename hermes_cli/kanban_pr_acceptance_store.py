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


def _approved_opinion(conn, task_id, key, request, head, *, active=None):
    """Confere o claim do parecer, não a atribuição mutável do card."""
    from hermes_cli.kanban_db import _json_dict

    manual = (key or "").startswith("pr-opinion:")
    if manual:
        reviewer = key.split(":", 2)[1]
    else:
        reviewer = request["reviewer"]
    run = conn.execute(
        """
        SELECT r.id, r.profile, r.outcome, r.metadata, c.id AS claim_id, c.payload
        FROM task_runs r JOIN task_events c ON c.run_id=r.id AND c.task_id=r.task_id
        WHERE r.id=(SELECT MAX(id) FROM task_runs WHERE task_id=?) AND c.kind='claimed'
        """,
        (task_id,),
    ).fetchone()
    if not reviewer or not run or run["profile"] != reviewer:
        return False
    if not manual and (
        run["claim_id"] <= request["id"]
        or _json_dict(run["payload"]).get("source_status") != "review"
        or not request["implementer"]
        or reviewer == request["implementer"]
    ):
        return False
    if active is not None:
        run_id, meta = active
        return run["id"] == run_id and meta.get("review_outcome") == "approved"
    meta = _json_dict(run["metadata"])
    return (
        run["outcome"] == "completed"
        and meta.get("review_outcome") == "approved"
        and (meta.get("accepted_sha") or meta.get("head_sha")) == head
        and all(
            meta.get(k) in (None, head) for k in ("accepted_sha", "head_sha", "head")
        )
    )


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
    request = conn.execute(
        "SELECT id, json_extract(payload,'$.reviewer') AS reviewer, "
        "json_extract(payload,'$.implementer') AS implementer FROM task_events "
        "WHERE task_id=? AND kind='review_requested' ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    review = (
        (key or "").startswith("pr-opinion:")
        or assignee in {"revisor", "guardiao"}
        or meta.get("independent_review_on_accepted_sha")
        or "review_outcome" in meta
        or request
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
    if receipt["ok"] and (request or (key or "").startswith("pr-opinion:")):
        if not _approved_opinion(
            conn, task_id, key, request, head, active=(expected_run_id, meta)
        ):
            receipt.update(
                ok=False,
                classification="review_required",
                detail="The requested reviewer must claim and approve this head with review_outcome=approved.",
            )
    elif (
        receipt["ok"]
        and "review_outcome" in meta
        and meta["review_outcome"] != "approved"
    ):
        receipt.update(
            ok=False, classification="review_required", detail="Review not approved."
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
        # Sem evento do pedido, o run publicado não vira dispensa de parecer.
        opinions = conn.execute(
            """
            WITH parents AS (SELECT p.id, p.idempotency_key, p.accepted_sha, p.completion_contract,
                                    p.delivery_status, p.status FROM tasks p JOIN task_links l
                             ON p.id=l.parent_id WHERE l.child_id=?),
            latest AS (
                SELECT MAX(e.id) AS event_id FROM task_events e JOIN parents p ON p.id=e.task_id
                WHERE e.kind='review_requested' AND json_extract(e.payload,'$.ci_child')=?
                GROUP BY json_extract(e.payload,'$.reviewer')
            )
            SELECT p.id AS parent_id, p.idempotency_key, e.id,
                   json_extract(e.payload,'$.reviewer') AS reviewer,
                   json_extract(e.payload,'$.implementer') AS implementer,
                   (p.accepted_sha IS ? AND p.completion_contract IS ? COLLATE NOCASE
                    AND p.delivery_status IS NOT 'invalidated' AND p.status='done') AS current
            FROM parents p LEFT JOIN task_events e ON e.task_id=p.id
                AND e.id IN (SELECT event_id FROM latest)
            WHERE p.idempotency_key LIKE 'pr-opinion:%' OR e.id IS NOT NULL
               OR EXISTS (
                   SELECT 1 FROM task_runs r WHERE r.task_id=p.id AND r.outcome='review_requested'
                   AND json_extract(r.metadata,'$.published_pr')=p.completion_contract COLLATE NOCASE
                   AND NOT EXISTS (SELECT 1 FROM task_events h WHERE h.task_id=p.id
                       AND h.run_id=r.id AND h.kind='review_requested'
                       AND json_extract(h.payload,'$.ci_child')=?)
               )
            """,
            (task_id, task_id, receipt["head_sha"], snapshot[2], task_id),
        )
        if any(
            not row["current"]
            or not _approved_opinion(
                conn, row["parent_id"], row["idempotency_key"], row, receipt["head_sha"]
            )
            for row in opinions
        ):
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
