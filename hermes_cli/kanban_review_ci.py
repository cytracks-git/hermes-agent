"""Coordenação de CI por PR, pareceres por perfil e reconciliação explícita.

O vínculo é o contrato, nunca uma URL inferida do corpo. A revisão do miolo
não espera os checks do filho; o coordenador mede o CI no head vivo.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Iterable, Optional

from hermes_cli.kanban_pr_acceptance import _PR, _REPO, _api

_SHA = re.compile(r"[0-9a-f]{40}")
_PASS = re.compile(r"^\[ci\]\s+PASSA(?:\s+final)?\s+do\s+PR\s*#?(\d+)\b", re.I)
CREATED_BY = "kanban_request_review"
RECONCILER = "kanban_reconcile_prs"
_ARCHIVABLE = {"triage", "todo", "ready", "blocked", "scheduled", "review"}
RATE_FLOOR = 200


def _pr_parts(url):
    match = _PR.fullmatch(url) if isinstance(url, str) else None
    return (match[1].lower(), int(match[2])) if match else None


def pr_key(url):
    repo, number = _pr_parts(url)
    return f"review-ci:{repo}#{number}"


def _title(number, head=None):
    return f"[ci] PASSA final do PR #{number}" + (f" no head {head}" if head else "")


def ci_identity(title, contract, assignee, key):
    """A entrada manual precisa declarar o repo; número sozinho é ambíguo."""
    title = title.strip()
    match = _PASS.match(title)
    parts = _pr_parts(contract)
    if match and not parts:
        raise ValueError("CI requires an exact PR URL in completion_contract")
    if not parts or not title.lower().startswith("[ci]"):
        if key and key.startswith(("review-ci:", "pr-opinion:")):
            raise ValueError("Reserved PR idempotency key")
        return None
    if match and int(match[1]) != parts[1]:
        raise ValueError("PR number differs from completion_contract")
    head = None
    if match and re.search(r"\bno\s+head\b", title, re.I):
        suffix = re.fullmatch(
            r"\s+no\s+head\s+([0-9a-f]{40})", title[match.end() :], re.I
        )
        if not suffix:
            raise ValueError("Expected one full commit SHA after 'no head'")
        head = suffix[1].lower()
    if assignee in {"revisor", "guardiao"}:
        return f"pr-opinion:{assignee}:{pr_key(contract)}", assignee, head
    return pr_key(contract), "default", head


def mark_verdict_stale(conn, task_id, *, pr, accepted_sha, head_sha, source):
    from hermes_cli.kanban_db import _append_event

    cur = conn.execute(
        "UPDATE tasks SET delivery_status='invalidated' WHERE id=? AND completion_contract=? "
        "AND accepted_sha=? AND status!='archived' AND COALESCE(delivery_status,'')!='invalidated'",
        (task_id, pr, accepted_sha),
    )
    if cur.rowcount != 1:
        return False
    _append_event(
        conn,
        task_id,
        "verdict_stale",
        {
            "pr": pr,
            "accepted_sha": accepted_sha,
            "head_sha": head_sha,
            "source": source,
        },
    )
    return True


def reuse_ci(conn, pr, key, parents, tenant):
    """Sob o lock de criação. Adota também o filho automático anterior à chave por PR."""
    from hermes_cli import kanban_db as kb

    coordination = key == pr_key(pr)
    row = conn.execute(
        "SELECT id, status, tenant, delivery_status, assignee FROM tasks "
        "WHERE completion_contract=? COLLATE NOCASE AND (idempotency_key=? OR "
        "(? AND created_by=? AND idempotency_key LIKE 'review-ci:%')) "
        "ORDER BY (status!='archived') DESC, (idempotency_key=?) DESC, created_at DESC LIMIT 1",
        (pr, key, coordination, CREATED_BY, key),
    ).fetchone()
    if not row:
        return None
    tid, status = row["id"], row["status"]
    if row["tenant"] != tenant:
        raise ValueError("CI task belongs to another tenant")
    if coordination and status == "running" and row["assignee"] != "default":
        raise ValueError("Existing CI worker still active; retry after its run")
    for parent in parents:
        kb._require_task(conn, parent)
        if parent == tid or kb._would_cycle(conn, parent, tid):
            raise ValueError("CI dependency cycle")
        kb._link(conn, parent, tid)
    waiting = not kb._parents_satisfied(conn, tid)
    reopen = status == "archived" or (
        status == "done" and (waiting or row["delivery_status"] == "invalidated")
    )
    if reopen or (status == "ready" and waiting):
        conn.execute(
            "UPDATE tasks SET status=?, completed_at=NULL WHERE id=?",
            ("todo" if waiting else "ready", tid),
        )
    if coordination:
        conn.execute(
            "UPDATE tasks SET assignee='default', idempotency_key=? WHERE id=?",
            (key, tid),
        )
    else:
        ensure_coordinator(conn, tid, pr, tenant)
    kb.add_comment(
        conn,
        tid,
        CREATED_BY,
        f"Novo pedido para {pr}; pais: {', '.join(parents) or 'nenhum'}.",
    )
    kb._append_event(
        conn, tid, "ci_card_updated", {"parents": list(parents), "reopened": reopen}
    )
    return tid


def ensure_coordinator(conn, parent, pr, tenant):
    from hermes_cli.kanban_db import create_task

    return create_task(
        conn,
        title=_title(_pr_parts(pr)[1]),
        assignee="default",
        created_by=CREATED_BY,
        body=(
            f"Coordene o CI de {pr}. Confira os pareceres dos pais no mesmo SHA. "
            "Não assine pelos revisores. Meça os required no head vivo; conclua com "
            "metadata.published_pr e metadata.accepted_sha. Não faça merge."
        ),
        completion_contract=pr,
        creator_task_id=parent,
        parents=(parent,),
        workspace_kind="scratch",
        tenant=tenant,
    )


def record_ci_request(conn, task_id, pr, head, *, child=None):
    """Um pedido altera o alvo dos pareceres manuais, nunca o SHA julgado."""
    from hermes_cli import kanban_db as kb

    source = CREATED_BY if child else "kanban_create"
    coord = (
        child
        or conn.execute(
            "SELECT id FROM tasks WHERE idempotency_key=? AND status!='archived'",
            (pr_key(pr),),
        ).fetchone()[0]
    )
    payload = {"pr": pr, "head_sha": head, "from_task": task_id}
    if child:
        kb._append_event(conn, task_id, "pr_requested", payload)
    opinions = conn.execute(
        "SELECT p.id FROM task_links l JOIN tasks p ON l.parent_id=p.id "
        "WHERE l.child_id=? AND p.idempotency_key LIKE 'pr-opinion:%' "
        "AND p.completion_contract=? COLLATE NOCASE AND p.status!='archived'",
        (coord, pr),
    ).fetchall()
    if head:
        _invalidate_other_heads(conn, pr, head, source)
    # Reabrir os pareceres antes de recalcular as dependências do coordenador.
    for tid in [row[0] for row in opinions] + [coord]:
        if head:
            waiting = not kb._parents_satisfied(conn, tid)
            conn.execute(
                "UPDATE tasks SET status=?, completed_at=NULL WHERE id=? AND "
                "((status='done' AND (delivery_status='invalidated' OR accepted_sha IS NULL OR ?)) "
                "OR (status='ready' AND ?))",
                ("todo" if waiting else "ready", tid, waiting, waiting),
            )
        conn.execute(
            "UPDATE tasks SET title=? WHERE id=?", (_title(_pr_parts(pr)[1], head), tid)
        )
        kb.add_comment(
            conn,
            tid,
            source,
            f"Revisão de {task_id}: {pr}; head {head or 'não informado'}.",
        )
        kb._append_event(conn, tid, "pr_requested", payload)


def _invalidate_other_heads(conn, pr, head, source):
    for card in conn.execute(
        "SELECT id, completion_contract, accepted_sha FROM tasks WHERE completion_contract=? "
        "COLLATE NOCASE AND status!='archived' AND accepted_sha!=?",
        (pr, head),
    ).fetchall():
        mark_verdict_stale(
            conn,
            card["id"],
            pr=card["completion_contract"],
            accepted_sha=card["accepted_sha"],
            head_sha=head,
            source=source,
        )


def spawn_ci_child(conn, task_id, metadata):
    """Vincula o pedido ao PR sem promover o SHA solicitado a SHA aprovado."""
    from hermes_cli import kanban_db as kb

    pr = metadata.get("published_pr") if isinstance(metadata, dict) else None
    parts = _pr_parts(pr)
    if not isinstance(pr, str) or not parts:
        return None
    row = conn.execute(
        "SELECT completion_contract, tenant, idempotency_key FROM tasks WHERE id=?",
        (task_id,),
    ).fetchone()
    contract = row["completion_contract"] or "local-only"
    if contract.lower() not in {"local-only", parts[0], pr.lower()}:
        raise ValueError("published_pr differs from completion_contract")
    if row["idempotency_key"] == pr_key(pr):
        return None  # O coordenador nunca pode ser pai de si próprio.
    head = metadata.get("head_sha")
    if head is not None and (not isinstance(head, str) or not _SHA.fullmatch(head)):
        raise ValueError("head_sha must be a full commit SHA")
    if contract == "local-only":
        kb._append_event(conn, task_id, "local_review_bound", {"pr": pr})
    conn.execute("UPDATE tasks SET completion_contract=? WHERE id=?", (pr, task_id))
    child = ensure_coordinator(conn, task_id, pr, row["tenant"])
    record_ci_request(conn, task_id, pr, head, child=child)
    return child


def _graphql_pr_states(repo, numbers, *, want_open):
    owner, name = repo.split("/")
    aliases = " ".join(
        f"pr{n}: pullRequest(number:{n}){{number url state headRefOid}}"
        for n in numbers
    )
    query = (
        "{rateLimit{cost remaining resetAt} repository(owner:%s,name:%s){%s "
        "open:pullRequests(states:OPEN,first:100){totalCount nodes{number url headRefOid}}}}"
        % (json.dumps(owner), json.dumps(name), aliases)
    )
    data = _api("graphql", query=query)["data"]
    return data["repository"], data["rateLimit"]


def _validate_pr_node(repo, node, number=None):
    if not isinstance(node, dict):
        raise ValueError("missing PR evidence")
    n = node.get("number")
    if (
        type(n) is not int
        or n <= 0
        or (number is not None and number != n)
        or _pr_parts(node.get("url")) != (repo, n)
        or not isinstance(node.get("headRefOid"), str)
        or not _SHA.fullmatch(node["headRefOid"])
        or (
            number is not None and node.get("state") not in {"OPEN", "MERGED", "CLOSED"}
        )
    ):
        raise ValueError("invalid PR evidence")


def _validated_states(repo, repository, numbers):
    listing = repository["open"]
    nodes = listing["nodes"]
    if (
        not isinstance(nodes, list)
        or type(listing["totalCount"]) is not int
        or listing["totalCount"] != len(nodes)
    ):
        raise ValueError("incomplete open PR listing")
    states = {}
    for node in nodes:
        _validate_pr_node(repo, node)
        if node["number"] in states:
            raise ValueError("duplicate PR")
        states[node["number"]] = dict(node, state="OPEN")
    for n in numbers:
        node = repository[f"pr{n}"]
        _validate_pr_node(repo, node, n)
        if (node["state"] == "OPEN") != (n in states) or (
            n in states and states[n]["headRefOid"] != node["headRefOid"]
        ):
            raise ValueError("conflicting GitHub evidence")
        states[n] = node
    return states, nodes


def _targets(conn, repos):
    wanted = {r.lower() for r in repos} if repos else set()
    if any(not _REPO.fullmatch(r) for r in wanted):
        raise ValueError("Expected OWNER/REPO")
    targets = {repo: [] for repo in wanted}
    for row in conn.execute(
        "SELECT id, status, completion_contract, accepted_sha, delivery_status FROM tasks "
        "WHERE status!='archived' AND completion_contract!='local-only'"
    ):
        contract = row["completion_contract"]
        parts = _pr_parts(contract)
        repo = parts[0] if parts else contract.lower()
        if _REPO.fullmatch(repo) and (not wanted or repo in wanted):
            cards = targets.setdefault(repo, [])
            if parts:
                cards.append((parts[1], row))
    return targets


def _reconcile_card(conn, card, state, report, apply):
    from hermes_cli.kanban_db import archive_task
    from hermes_cli.kanban_db_connect import write_txn

    tid, pr, status = card["id"], card["completion_contract"], card["status"]
    accepted, head = card["accepted_sha"], state["headRefOid"]
    base = {"task_id": tid, "status": status, "pr": pr, "applied": False}
    if accepted and accepted != head and card["delivery_status"] != "invalidated":
        stale = dict(base, accepted_sha=accepted, head_sha=head)
        if apply:
            with write_txn(conn):
                stale["applied"] = mark_verdict_stale(
                    conn,
                    tid,
                    pr=pr,
                    accepted_sha=accepted,
                    head_sha=head,
                    source=RECONCILER,
                )
        report["stale_verdicts"].append(stale)
    if state["state"] != "OPEN" and status != "done":
        action = "archive" if status in _ARCHIVABLE else "skip_" + status
        closed = dict(base, pr_state=state["state"], action=action)
        if apply and action == "archive":
            reason = f"PR {pr} {state['state']}; arquivado pelo reconciliador (antes: {status})."
            closed["applied"] = archive_task(
                conn, tid, reason=reason, expected_pr=(pr, status)
            )
        report["closed_pr_cards"].append(closed)


def reconcile_prs(
    conn: sqlite3.Connection,
    *,
    apply: bool = False,
    repos: Optional[Iterable[str]] = None,
    rate_floor: int = RATE_FLOOR,
    fetch=None,
):
    """Uma consulta por repo. Recusa o lote incompleto em vez de inferir fechamento."""
    fetch = fetch or _graphql_pr_states
    report = {
        "mode": "apply" if apply else "report",
        "repos": [],
        "closed_pr_cards": [],
        "stale_verdicts": [],
        "open_prs_without_card": [],
        "errors": [],
    }
    remaining = None
    for repo, cards in sorted(_targets(conn, repos).items()):
        stats = {"repo": repo, "calls": 0}
        report["repos"].append(stats)
        if remaining is not None and remaining < rate_floor:
            report["errors"].append({
                "repo": repo,
                "error": "rate_floor",
                "detail": "Quota reserve reached",
            })
            continue
        # Done não cobre a pendência de um PR aberto. Se ainda tem parecer,
        # compare também o último head de PR fechado depois desse parecer.
        live = {n for n, c in cards if c["status"] != "done"}
        observed = live | {
            n
            for n, c in cards
            if c["accepted_sha"] and c["delivery_status"] != "invalidated"
        }
        try:
            if len(observed) > 100:
                raise ValueError("too many linked PRs for one bounded query")
            stats["calls"] = 1
            repository, rate = fetch(repo, sorted(observed), want_open=True)
            quota = rate["remaining"]
            if type(quota) is not int:
                remaining = 0
                raise ValueError("invalid quota")
            remaining = stats["rate_remaining"] = quota
            if remaining < rate_floor:
                raise ValueError("quota below reserve")
            states, nodes = _validated_states(repo, repository, observed)
        except Exception as exc:
            # Não publicar stderr do gh nem decidir parcialmente sobre o repo.
            report["errors"].append({
                "repo": repo,
                "error": type(exc).__name__,
                "detail": "GitHub state unavailable; nothing decided for this repo",
            })
            continue
        stats["open_total"] = len(nodes)
        for n, card in cards:
            if n in states:
                _reconcile_card(conn, card, states[n], report, apply)
        for node in nodes:
            if node["number"] not in live:
                report["open_prs_without_card"].append({
                    "repo": repo,
                    "number": node["number"],
                    "url": node["url"],
                    "head_sha": node["headRefOid"],
                })
    return report
