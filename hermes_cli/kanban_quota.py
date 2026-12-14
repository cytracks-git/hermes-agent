"""Espera de cota com retorno à raia original e sem reescrever o pin do card."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from yaml import YAMLError

from hermes_cli import kanban_db as kb

_MAX_BACKOFF = 14400
Route = tuple[str, str]


class _Entry(BaseModel):
    model_config = ConfigDict(extra="ignore", cache_strings=False, hide_input_in_errors=True)
    last_status: str | None = None
    last_error_code: int | str | None = None
    last_error_reset_at: int | float | str | None = None


class _Pool(BaseModel):
    model_config = ConfigDict(extra="ignore", cache_strings=False, hide_input_in_errors=True)
    credential_pool: dict[str, list[_Entry]] = {}


def _pool_metadata(home: Path) -> dict[str, list[_Entry]]:
    # O parser recebe os bytes do JSON, mas só projeta os três campos de _Entry.
    # Não materializar o documento inteiro com json.load nem abrir o pool OAuth.
    try:
        return _Pool.model_validate_json((home / "auth.json").read_bytes()).credential_pool
    except FileNotFoundError:
        return {}


@dataclass(frozen=True)
class QuotaPlan:
    profile: str | None = None
    fallback: Route | None = None
    wait: dict | None = None
    skipped: tuple[str, ...] = ()


def _profile_config(home: Path) -> dict:
    from agent.secret_scope import (
        build_profile_secret_scope,
        reset_secret_scope,
        set_secret_scope,
    )
    from hermes_cli.config_effective import load_user_config_effective
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override

    scope = build_profile_secret_scope(home)
    token = set_hermes_home_override(str(home))
    secret_token = set_secret_scope(scope)
    try:
        return load_user_config_effective(home / "config.yaml", fail_closed=True, read_only=True)
    finally:
        reset_secret_scope(secret_token)
        reset_hermes_home_override(token)


def _routes(task, config: dict, pools: dict) -> tuple[list[Route], list[str]]:
    from hermes_cli.auth import PROVIDER_REGISTRY
    from hermes_cli.config_providers import find_provider_entry
    from hermes_cli.fallback_config import get_fallback_chain
    from hermes_cli.providers import normalize_provider

    model = config.get("model") or {}
    if not isinstance(model, dict):
        model = {"default": model}
    provider = (task.model_override and task.provider_override) or model.get("provider") or ""
    primary = (
        normalize_provider(provider),
        task.model_override or str(model.get("default") or ""),
    )
    routes, skipped = [primary], []
    if task.model_override:
        return routes, skipped
    for entry in get_fallback_chain(config):
        provider = normalize_provider(entry["provider"])
        native = PROVIDER_REGISTRY.get(provider)
        _, override = find_provider_entry(config.get("providers"), provider)
        # A CLI recebe só o par. Nunca converter uma rota privada em uma pública.
        if set(entry) - {"provider", "model"} or override:
            skipped.append("custom_endpoint_or_key")
        elif not native or not native.auth_type.startswith("oauth_"):
            skipped.append("not_native_oauth")
        elif not pools.get(provider):
            skipped.append("no_pool")
        elif all(e.last_status == "dead" for e in pools[provider]):
            skipped.append("dead_pool")
        else:
            route = (provider, entry["model"])
            if route not in routes:
                routes.append(route)
    return routes, skipped


def _reset(entries: list[_Entry]) -> tuple[bool, int | None]:
    from agent.credential_pool import _parse_absolute_timestamp

    deadlines = []
    exhausted = False
    for entry in entries:
        if entry.last_status in (None, "ok", "available"):
            return False, None
        if entry.last_status == "exhausted":
            exhausted = True
            value = _parse_absolute_timestamp(entry.last_error_reset_at)
            if value and math.isfinite(value) and value > 0:
                deadlines.append(math.ceil(value))
    # Sem pool ou só com erros terminais, preservar o tratamento normal do worker.
    return exhausted, min(deadlines, default=None)


def _history(conn, task_id: str, owner: str) -> tuple[int | None, int, dict]:
    rows = conn.execute(
        "SELECT r.id, r.profile, r.outcome, r.ended_at, e.payload FROM task_runs r "
        "LEFT JOIN task_events e ON e.run_id=r.id AND e.kind='quota_route' "
        "WHERE r.task_id=? AND r.ended_at IS NOT NULL ORDER BY r.id DESC LIMIT 64",
        (task_id,),
    )
    latest, count, failures = None, 0, {}
    for row in rows:
        if latest is None:
            latest = row["id"]
        if row["outcome"] != "rate_limited" or row["profile"] != owner:
            break
        count += 1
        # Só fallback precisa de evento por run; sem ele a tentativa era da primária.
        route = kb._json_dict(row["payload"]).get("route")
        failures.setdefault(route, int(row["ended_at"]))
    return latest, count, failures


def _key(value) -> str:
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def _last_wait(conn, task_id: str) -> dict:
    row = kb._latest_event(conn, task_id, "quota_wait")
    return kb._json_dict(row[0]) if row else {}


def quota_plan(conn: sqlite3.Connection, task_id: str, *, assignee: str | None = None) -> QuotaPlan:
    """Decisão sem escrita, também para reserva de vaga de revisão e dry-run."""
    from hermes_cli.profiles import resolve_profile_env

    task = kb.get_task(conn, task_id)
    if task is None:
        return QuotaPlan()
    owner = assignee or task.assignee or "default"
    now = int(time.time())
    latest, count, failures = _history(conn, task_id, owner)
    base = kb._resolve_rate_limit_cooldown_seconds()
    delay = min(_MAX_BACKOFF, base * 2 ** max(0, count - 1))
    reason = "quota"
    try:
        try:
            home = Path(resolve_profile_env(owner))
        except FileNotFoundError:
            home = None
        pools = _pool_metadata(home) if home else {}
        routes, skipped = _routes(task, _profile_config(home) if home else {}, pools)
        states = [_reset(pools.get(provider, [])) for provider, _ in routes]
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, YAMLError):
        # Erros dos parsers podem conter dados do arquivo. Registrar só a categoria.
        routes, skipped, states = [("", "")], [], [(True, None)]
        reason = "quota_state_unreadable"

    key = _key((owner, latest, routes, reason))
    previous = _last_wait(conn, task_id)
    anchor = max(failures.values(), default=now)
    if previous.get("key") == key:
        anchor = previous["since"]
    deadlines = []
    for index, (route, (blocked, reset)) in enumerate(zip(routes, states)):
        failed_at = failures.get(_key(route) if index else None)
        # Um reset posterior à falha substitui o recuo, mesmo se for mais curto.
        if reset and (failed_at is None or reset > failed_at):
            until, source = reset, "pool"
        elif blocked or failed_at is not None:
            until, source = anchor + delay, "backoff"
            if previous.get("key") == key and previous.get("renewing") == _key(route):
                # O pool pode apagar o marcador de esgotamento na renovação.
                until = previous["retry_at"]
        else:
            until, source = 0, "available"
        if until <= now:
            return QuotaPlan(profile=owner, fallback=route if index else None, skipped=tuple(skipped))
        deadlines.append((until, source, index))
    # Uma alternativa também esgotada, mas sem prazo, não antecipa a renovação conhecida.
    known = [deadline for deadline in deadlines if deadline[1] == "pool"]
    retry_at, source, first = min(known or deadlines)
    return QuotaPlan(
        wait={
            "key": key,
            "reason": reason,
            "retry_at": retry_at,
            "since": anchor,
            "renewing": _key(routes[first]) if source == "pool" else None,
            "profile": owner,
            "attempt": count,
            "source": source,
            "skipped": skipped,
        }
    )


def record_wait(conn, task_id: str, lane: str, wait: dict) -> None:
    # schedule_task sintetizaria um run e perderia a origem review. Aqui o
    # próprio CAS que retira o card da fila dá direito a gravar o único evento.
    with kb.write_txn(conn):
        changed = conn.execute(
            "UPDATE tasks SET status='scheduled' WHERE id=? AND status=? "
            "AND assignee=? AND claim_lock IS NULL AND current_run_id IS NULL",
            (task_id, lane, wait["profile"]),
        )
        if changed.rowcount == 1:
            kb._append_event(conn, task_id, "quota_wait", {**wait, "lane": lane})


def wake_due(conn: sqlite3.Connection) -> None:
    """Não acordar um agendamento manual posterior, nem zerar o disjuntor."""
    now = int(time.time())
    rows = conn.execute(
        "SELECT t.id, e.id AS event_id, e.payload FROM tasks t JOIN task_events e "
        "ON e.id=(SELECT MAX(id) FROM task_events WHERE task_id=t.id "
        "AND kind IN ('quota_wait','scheduled')) "
        "WHERE t.status='scheduled' AND e.kind='quota_wait'"
    ).fetchall()
    for row in rows:
        wait = kb._json_dict(row["payload"])
        lane, retry_at = wait.get("lane"), wait.get("retry_at")
        if lane not in ("ready", "review") or not isinstance(retry_at, int) or retry_at > now:
            continue
        with kb.write_txn(conn):
            conn.execute(
                "UPDATE tasks SET status=? WHERE id=? AND status='scheduled' "
                "AND NOT EXISTS (SELECT 1 FROM task_events WHERE task_id=? "
                "AND kind IN ('quota_wait','scheduled') AND id>?)",
                (lane, row["id"], row["id"], row["event_id"]),
            )


def routed_task(conn, task, plan: QuotaPlan):
    """Mudar só o argv da tentativa; um pin recebido no claim prevalece."""
    if not plan.fallback or task.model_override or task.assignee != plan.profile:
        return task
    provider, model = plan.fallback
    with kb.write_txn(conn):
        kb._append_event(
            conn,
            task.id,
            "quota_route",
            {
                "route": _key(plan.fallback),
                "skipped": plan.skipped,
            },
            run_id=task.current_run_id,
        )
    return replace(task, model_override=model, provider_override=provider)
