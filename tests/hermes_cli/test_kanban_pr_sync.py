"""Contrato do card t_433daefb: identidade, SHA julgado e reconciliacao.

SQLite real; fixtures de GitHub somente neste modulo de teste.
"""

import argparse
import json

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_review_ci as ci
from hermes_cli.kanban_db_connect import connect, write_txn
from tests.hermes_cli.test_kanban_pr_acceptance import github  # noqa: F401

PR = "https://github.com/acme/repo/pull/7"
A, B = "a" * 40, "b" * 40


def get_task(conn, tid) -> kb.Task:
    task = kb.get_task(conn, tid)
    assert task is not None
    return task


def review(conn, title, pr=PR, head=A, reviewer="revisor"):
    task = kb.create_task(conn, title=title, assignee="executor")
    claimed = kb.claim_task(conn, task)
    assert claimed is not None
    run = claimed.current_run_id
    assert kb.request_review(
        conn,
        task,
        reviewer=reviewer,
        expected_run_id=run,
        metadata={"published_pr": pr, "head_sha": head},
    )
    child = conn.execute(
        "SELECT child_id FROM task_links WHERE parent_id=?", (task,)
    ).fetchone()[0]
    return task, child


def claim_opinion(conn, tid):
    claim = (
        kb.claim_review_task
        if get_task(conn, tid).status == "review"
        else kb.claim_task
    )
    claimed = claim(conn, tid)
    assert claimed is not None and claimed.current_run_id is not None
    return claimed.current_run_id


def approve(conn, tid, sha):
    run = get_task(conn, tid).current_run_id or claim_opinion(conn, tid)
    assert kb.complete_task(
        conn,
        tid,
        expected_run_id=run,
        metadata={"accepted_sha": sha, "review_outcome": "approved"},
    )


def test_manual_and_automatic_requests_share_one_coordinator(github):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    title = "[ci] PASSA final do PR #7"
    barrier = Barrier(4)

    def manual(i):
        with connect() as conn:
            barrier.wait(timeout=10)
            return kb.create_task(
                conn,
                title=title,
                completion_contract=PR,
                assignee="default",
                idempotency_key=f"request-{i}",
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(manual, range(4)))
    assert len(ids) == 1
    with connect() as conn:
        coord = ids.pop()
        with pytest.raises(ValueError, match="completion_contract"):
            kb.create_task(conn, title=title, assignee="guardiao")
        with pytest.raises(ValueError, match="number"):
            kb.create_task(
                conn, title=title, completion_contract=PR.replace("/7", "/8")
            )
        assert (
            kb.create_task(
                conn, title=title, completion_contract=PR.replace("acme", "Acme")
            )
            == coord
        )
        opinions = {}
        for role in ("revisor", "guardiao"):
            opinions[role] = kb.create_task(
                conn,
                title=f"{title} no head {A}",
                completion_contract=PR,
                assignee=role,
            )
            assert get_task(conn, opinions[role]).assignee == role
        assert len({coord, *opinions.values()}) == 3
        assert set(opinions.values()) == {
            row[0]
            for row in conn.execute(
                "SELECT parent_id FROM task_links WHERE child_id=?", (coord,)
            )
        }
        assert get_task(conn, coord).assignee == "default"
        assert not kb.complete_task(conn, coord)
        for role, tid in opinions.items():
            run = claim_opinion(conn, tid)
            assert not kb.complete_task(
                conn,
                tid,
                expected_run_id=run,
                metadata={"head_sha": B, "review_outcome": "approved"},
            )
            approve(conn, tid, A)
            assert get_task(conn, tid).accepted_sha == A
        assert kb.complete_task(conn, coord)
        parent, again = review(conn, "new request", head=B)
        assert again == coord
        for role, tid in opinions.items():
            opinion = get_task(conn, tid)
            assert opinion.assignee == role and opinion.delivery_status == "invalidated"
            assert opinion.accepted_sha == A
        assert get_task(conn, coord).status == "todo"
        github.update(head=B)
        approve(conn, parent, B)
        assert get_task(conn, coord).status == "todo"
        assert not kb.complete_task(conn, coord)
        for role, tid in opinions.items():
            assert (
                kb.create_task(conn, title=title, completion_contract=PR, assignee=role)
                == tid
            )
            run = claim_opinion(conn, tid)
            assert not kb.complete_task(
                conn, tid, expected_run_id=run, metadata={"review_outcome": "approved"}
            )
            approve(conn, tid, B)
            assert get_task(conn, tid).accepted_sha == B
            assert [
                json.loads(r[0])["head_sha"]
                for r in conn.execute(
                    "SELECT payload FROM task_events WHERE task_id=? AND kind='pr_acceptance' "
                    "AND json_extract(payload,'$.ok')=1 ORDER BY id",
                    (tid,),
                )
            ] == [A, B]
        assert kb.complete_task(conn, coord)
        assert get_task(conn, coord).accepted_sha == B


def test_manual_opinion_cannot_follow_live_head_without_review(github):  # noqa: F811
    with connect() as conn:
        title = "[ci] PASSA final do PR #7"
        parent = kb.create_task(
            conn, title=title, completion_contract=PR, assignee="revisor"
        )
        coord = kb.create_task(conn, title=title, completion_contract=PR)
        approve(conn, parent, A)
        github.update(head=B)
        assert not kb.complete_task(conn, coord, metadata={"accepted_sha": B})
        assert "Current-head opinions" in (
            get_task(conn, coord).last_failure_error or ""
        )
        assert (
            kb.create_task(conn, title=f"{title} no head {B}", completion_contract=PR)
            == coord
        )
        approve(conn, parent, B)
        assert kb.complete_task(conn, coord)


@pytest.mark.parametrize("requester", ["default", "revisor"])
def test_manual_head_reopens_same_cards_without_approving(github, requester):  # noqa: F811
    with connect() as conn:

        def request(role, head):
            return kb.create_task(
                conn,
                title=f"[ci] PASSA final do PR #7 no head {head}",
                completion_contract=PR,
                assignee=role,
            )

        parent = request("revisor", A)
        (coord,) = conn.execute(
            "SELECT child_id FROM task_links WHERE parent_id=?", (parent,)
        ).fetchone()
        cards = {"revisor": parent, "default": coord}
        for tid in cards.values():
            assert any(A in note.body for note in kb.list_comments(conn, tid))
        approve(conn, parent, A)
        assert kb.complete_task(conn, coord)
        assert request(requester, A) == cards[requester]
        assert all(get_task(conn, tid).status == "done" for tid in cards.values())
        github.update(head=B)
        assert request(requester, B) == cards[requester]
        assert get_task(conn, coord).status == "todo"
        assert get_task(conn, parent).status == "ready"
        for tid in cards.values():
            task = get_task(conn, tid)
            assert task.accepted_sha == A and task.delivery_status == "invalidated"
            assert B[:8] in task.title and B in kb.list_comments(conn, tid)[-1].body
        run = claim_opinion(conn, parent)
        for meta in ({}, {"accepted_sha": A}):
            assert not kb.complete_task(
                conn,
                parent,
                expected_run_id=run,
                metadata=dict(meta, review_outcome="approved"),
            )
        approve(conn, parent, B)
        assert kb.complete_task(conn, coord)
        assert get_task(conn, coord).accepted_sha == B
        with pytest.raises(ValueError, match="head"):
            request(requester, f"{A} or {B}")
        assert get_task(conn, coord).status == "done"


def test_direct_publication_is_bound_once_and_cannot_switch_pr(github):  # noqa: F811
    with connect() as conn:
        tid = kb.create_task(conn, title="publish")
        assert not kb.complete_task(
            conn, tid, metadata={"published_pr": PR, "accepted_sha": A[:8]}
        )
        assert get_task(conn, tid).completion_contract == PR
        assert not kb.complete_task(
            conn, tid, metadata={"published_pr": PR.replace("/7", "/8")}
        )
        assert get_task(conn, tid).accepted_sha is None
        assert kb.complete_task(conn, tid, metadata={"published_pr": PR})
        assert get_task(conn, tid).accepted_sha == A


def test_review_contract_guard_and_archived_reuse(github):  # noqa: F811
    with connect() as conn:
        title = "[ci] PASSA final do PR #7"
        cid = kb.create_task(conn, title=title, completion_contract=PR)
        assert kb.archive_task(conn, cid)
        with pytest.raises(ValueError, match="tenant"):
            kb.create_task(conn, title=title, completion_contract=PR, tenant="other")
        assert kb.create_task(conn, title=title, completion_contract=PR) == cid
        assert get_task(conn, cid).status == "ready"
        with pytest.raises(ValueError, match="cycle"):
            kb.create_task(conn, title=title, completion_contract=PR, parents=[cid])
        tid = kb.create_task(
            conn, title="impl", assignee="executor", completion_contract=PR
        )
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        for pr, head in [(PR.replace("/7", "/8"), A), (PR, A[:8])]:
            with pytest.raises(ValueError):
                kb.request_review(
                    conn,
                    tid,
                    reviewer="revisor",
                    expected_run_id=run,
                    metadata={"published_pr": pr, "head_sha": head},
                )
            assert get_task(conn, tid).status == "running"
        assert kb.request_review(
            conn,
            tid,
            reviewer="revisor",
            expected_run_id=run,
            metadata={"published_pr": PR, "head_sha": A},
        )
        run = claim_opinion(conn, tid)
        github.update(conclusion="failure")
        assert not kb.complete_task(
            conn,
            tid,
            expected_run_id=run,
            metadata={"accepted_sha": A, "review_outcome": "approved"},
        )
        github.update(conclusion="success")
        assert not kb.complete_task(
            conn, tid, expected_run_id=run, metadata={"review_outcome": "approved"}
        )
        approve(conn, tid, A)


def test_quota_stops_next_repo_and_done_is_not_open(github):  # noqa: F811
    with connect() as conn:
        done = kb.create_task(conn, title="published", completion_contract=PR)
        assert kb.complete_task(conn, done)
        calls = []

        def fetch(repo, numbers, *, want_open):
            calls.append(repo)
            assert numbers == [7]
            node = {"number": 7, "url": PR, "headRefOid": B}
            return {
                "pr7": dict(node, state="OPEN"),
                "open": {"totalCount": 1, "nodes": [node]},
            }, {"remaining": 0}

        repos = ["acme/repo", "Acme/Repo", "other/repo"]
        report = ci.reconcile_prs(conn, apply=True, repos=repos, fetch=fetch)
        assert calls == ["acme/repo"]
        assert report["errors"][-1]["error"] == "rate_floor"
        assert get_task(conn, done).delivery_status != "invalidated"

        def available(*args, **kwargs):
            return fetch(*args, **kwargs)[0], {"remaining": 4900}

        report = ci.reconcile_prs(conn, apply=True, fetch=available)
        assert [p["url"] for p in report["open_prs_without_card"]] == [PR]
        assert get_task(conn, done).delivery_status == "invalidated"
        assert get_task(conn, done).status == "done"


def test_closed_pr_invalidates_done_verdict_without_rewriting_history(github):  # noqa: F811
    with connect() as conn:
        done = kb.create_task(conn, title="published", completion_contract=PR)
        assert kb.complete_task(conn, done)

        def fetch(repo, numbers, *, want_open):
            return {
                "pr7": {"number": 7, "url": PR, "state": "MERGED", "headRefOid": B},
                "open": {"nodes": [], "totalCount": 0},
            }, {"remaining": 4800}

        report = ci.reconcile_prs(conn, apply=True, fetch=fetch)
        assert not report["errors"] and not report["closed_pr_cards"]
        assert [r["task_id"] for r in report["stale_verdicts"]] == [done]
        task = get_task(conn, done)
        assert (task.status, task.accepted_sha, task.delivery_status) == (
            "done",
            A,
            "invalidated",
        )


@pytest.mark.parametrize("contract", [PR, "acme/repo", "local-only"])
def test_review_needs_judged_sha_not_live_or_requested_head(github, contract):  # noqa: F811
    with connect() as conn:
        tid = kb.create_task(
            conn, title="impl", assignee="executor", completion_contract=contract
        )
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        run = claimed.current_run_id
        assert kb.request_review(
            conn,
            tid,
            reviewer="revisor" if contract == PR else "qa",
            expected_run_id=run,
            metadata={"published_pr": PR},
        )
        (coord,) = conn.execute(
            "SELECT child_id FROM task_links WHERE parent_id=?", (tid,)
        ).fetchone()
        claimed = kb.claim_review_task(conn, tid)
        assert claimed is not None
        review_run = claimed.current_run_id
        github.update(head=B)
        for evidence in (
            None,
            {"head": A},
            {"head": B},
            {"accepted_sha": A},
            {"head_sha": A},
            {"accepted_sha": B, "head": A},
            {"accepted_sha": B, "head_sha": A},
        ):
            assert not kb.complete_task(
                conn,
                tid,
                expected_run_id=review_run,
                summary="VEREDITO: PASSA no head " + A,
                metadata=evidence,
            ), evidence
            task = get_task(conn, tid)
            assert task.current_run_id == review_run and task.accepted_sha is None
            assert "exact current PR head" in (task.last_failure_error or "")
            assert not kb.complete_task(conn, coord, metadata={"accepted_sha": B})
        approve(conn, tid, B)
        assert kb.complete_task(conn, coord, metadata={"accepted_sha": B})
        assert all(get_task(conn, t).accepted_sha == B for t in (tid, coord))


@pytest.mark.parametrize(
    ("profile", "metadata"),
    [
        ("revisor", {}),
        ("guardiao", {}),
        ("qa", {}),
        ("default", {"independent_review_on_accepted_sha": True}),
        ("default", {"review_outcome": "approved"}),
    ],
)
def test_direct_verdict_needs_judged_sha(github, profile, metadata):  # noqa: F811
    with connect() as conn:
        if profile == "qa":
            tid = kb.create_task(
                conn,
                title="[ci] PASSA do PR #7",
                assignee="revisor",
                completion_contract=PR,
            )
            assert kb.assign_task(conn, tid, profile)
        else:
            tid = kb.create_task(
                conn, title="parecer", assignee=profile, completion_contract=PR
            )
        assert not kb.complete_task(conn, tid, metadata=metadata)
        assert get_task(conn, tid).accepted_sha is None
        assert "exact current PR head" in (get_task(conn, tid).last_failure_error or "")
        assert not kb.complete_task(
            conn, tid, metadata={"accepted_sha": A, "review_outcome": "rejected"}
        )
        if profile == "qa":
            assert not kb.complete_task(
                conn, tid, metadata={"accepted_sha": A, "review_outcome": "approved"}
            )
            assert kb.assign_task(conn, tid, "revisor")
            approve(conn, tid, A)
        else:
            assert kb.complete_task(conn, tid, metadata=dict(metadata, accepted_sha=A))
        assert get_task(conn, tid).accepted_sha == A


@pytest.mark.parametrize("target", [A, B])
def test_opinion_after_changes_requires_new_review(github, target):  # noqa: F811
    with connect() as conn:
        tid, coord = review(conn, "impl", head=A if target == A else None)
        reviewer = kb.claim_review_task(conn, tid)
        assert reviewer is not None
        assert kb.request_changes(
            conn, tid, reason="fix", expected_run_id=reviewer.current_run_id
        ) == (True, "executor")
        github.update(head=target)
        author = kb.claim_task(conn, tid)
        assert author is not None
        for extra in ({}, {"review_outcome": "approved"}):
            assert not kb.complete_task(
                conn,
                tid,
                expected_run_id=author.current_run_id,
                metadata={"published_pr": PR, "accepted_sha": target, **extra},
            )
            assert get_task(conn, tid).current_run_id == author.current_run_id
            assert get_task(conn, tid).accepted_sha is None
            assert not kb.complete_task(conn, coord, metadata={"accepted_sha": target})
        github.update(head=B)
        assert kb.request_review(
            conn, tid, expected_run_id=author.current_run_id, metadata={"head_sha": B}
        )
        assert [
            r[0]
            for r in conn.execute(
                "SELECT child_id FROM task_links WHERE parent_id=?", (tid,)
            )
        ] == [coord]
        reviewer = kb.claim_review_task(conn, tid)
        assert reviewer is not None
        assert kb.complete_task(
            conn,
            tid,
            expected_run_id=reviewer.current_run_id,
            metadata={"review_outcome": "approved", "accepted_sha": B},
        )
        assert kb.complete_task(conn, coord)
        assert get_task(conn, coord).accepted_sha == B
        assert [
            tuple(r)
            for r in conn.execute(
                "SELECT profile, outcome FROM task_runs WHERE task_id=? ORDER BY id",
                (tid,),
            )
        ] == [
            ("executor", "review_requested"),
            ("revisor", "changes_requested"),
            ("executor", "review_requested"),
            ("revisor", "completed"),
        ]


@pytest.mark.parametrize("manual", [False, True])
def test_opinion_requires_claimed_profile_and_approval(github, manual):  # noqa: F811
    with connect() as conn:
        if manual:
            title = "[ci] PASSA final do PR #7"
            tid = kb.create_task(
                conn, title=title, completion_contract=PR, assignee="revisor"
            )
            coord = kb.create_task(conn, title=title, completion_contract=PR)
            claim = kb.claim_task
        else:
            tid, coord = review(conn, "impl")
            claim = kb.claim_review_task
        sha = {"accepted_sha": A}
        approved = dict(sha, review_outcome="approved")
        assert not kb.complete_task(conn, tid, metadata=approved)
        reviewer = claim(conn, tid)
        assert reviewer is not None
        run = reviewer.current_run_id
        assert not kb.complete_task(conn, tid, metadata=approved)
        for verdict in (
            dict(sha, review_outcome="rejected"),
            sha,
            dict(sha, review_outcome=None),
        ):
            assert not kb.complete_task(
                conn,
                tid,
                expected_run_id=run,
                summary="VEREDITO: PASSA",
                metadata=verdict,
            )
            assert get_task(conn, tid).current_run_id == run
            assert not kb.complete_task(conn, coord, metadata=sha)
        assert kb.complete_task(conn, tid, expected_run_id=run, metadata=approved)
        # Um done histórico sem parecer aplicável não libera a coleta de CI.
        for profile, outcome, evidence in (
            ("executor", "completed", approved),
            ("revisor", "changes_requested", approved),
            ("revisor", "completed", dict(sha, review_outcome="rejected")),
            ("revisor", "completed", dict(approved, accepted_sha=B)),
            ("revisor", "completed", dict(approved, head_sha=B)),
            ("revisor", "completed", {"review_outcome": "approved"}),
        ):
            with write_txn(conn):
                conn.execute(
                    "UPDATE task_runs SET profile=?, outcome=?, metadata=? WHERE id=?",
                    (profile, outcome, json.dumps(evidence), run),
                )
            assert not kb.complete_task(conn, coord, metadata=sha)
            assert "Current-head opinions" in (
                get_task(conn, coord).last_failure_error or ""
            )
        with write_txn(conn):
            conn.execute(
                "UPDATE task_runs SET metadata=? WHERE id=?",
                (json.dumps(approved), run),
            )
        with write_txn(conn):
            conn.execute(
                "UPDATE task_events SET kind='missing' WHERE run_id=? AND kind='claimed'",
                (run,),
            )
        assert not kb.complete_task(conn, coord, metadata=sha)
        with write_txn(conn):
            conn.execute(
                "UPDATE task_events SET kind='claimed' WHERE run_id=? AND kind='missing'",
                (run,),
            )
        if not manual:
            claim_id = conn.execute(
                "SELECT id FROM task_events WHERE run_id=? AND kind='claimed'", (run,)
            ).fetchone()[0]
            with write_txn(conn):
                conn.execute("UPDATE task_events SET id=-1 WHERE id=?", (claim_id,))
            assert not kb.complete_task(conn, coord, metadata=sha)
            with write_txn(conn):
                conn.execute("UPDATE task_events SET id=? WHERE id=-1", (claim_id,))
            for kind, field, value in (
                ("claimed", "source_status", "ready"),
                ("review_requested", "implementer", None),
                ("review_requested", "implementer", "revisor"),
                ("review_requested", "reviewer", "qa"),
            ):
                event, payload = conn.execute(
                    "SELECT id,payload FROM task_events WHERE task_id=? AND kind=? ORDER BY id DESC LIMIT 1",
                    (tid, kind),
                ).fetchone()
                with write_txn(conn):
                    conn.execute(
                        "UPDATE task_events SET payload=? WHERE id=?",
                        (json.dumps({**json.loads(payload), field: value}), event),
                    )
                assert not kb.complete_task(conn, coord, metadata=sha)
                with write_txn(conn):
                    conn.execute(
                        "UPDATE task_events SET payload=? WHERE id=?", (payload, event)
                    )
            event = conn.execute(
                "SELECT id FROM task_events WHERE task_id=? AND kind='review_requested'",
                (tid,),
            ).fetchone()[0]
            with write_txn(conn):
                conn.execute(
                    "UPDATE task_events SET kind='missing' WHERE id=?", (event,)
                )
            assert not kb.complete_task(conn, coord, metadata=sha)
            with write_txn(conn):
                conn.execute(
                    "UPDATE task_events SET kind='review_requested' WHERE id=?",
                    (event,),
                )
        assert kb.complete_task(conn, coord)
        assert get_task(conn, coord).accepted_sha == A


def test_automatic_opinion_must_cover_current_head_per_reviewer(github):  # noqa: F811
    with connect() as conn:
        first, coord = review(conn, "first", head=None)
        approve(conn, first, A)
        github.update(head=B)
        verdict = {"published_pr": PR, "accepted_sha": B}
        assert not kb.complete_task(conn, coord, metadata=verdict)
        assert "Current-head opinions" in (
            get_task(conn, coord).last_failure_error or ""
        )
        assert get_task(conn, coord).accepted_sha is None

        guard, again = review(conn, "guard", head=None, reviewer="guardiao")
        assert again == coord
        approve(conn, guard, B)
        assert not kb.complete_task(conn, coord, metadata=verdict)
        second, again = review(conn, "second", head=None)
        assert again == coord
        approve(conn, second, B)
        assert kb.complete_task(conn, coord, metadata=verdict)
        assert get_task(conn, first).accepted_sha == A
        assert get_task(conn, coord).accepted_sha == B


def test_identity_and_judged_sha_survive_new_requests(github):  # noqa: F811
    with connect() as conn:
        first, child = review(conn, "first")
        second, again = review(conn, "second", head=B)
        assert child == again
        task = get_task(conn, child)
        assert task.completion_contract == PR and task.accepted_sha is None
        assert B[:8] in task.title
        assert B in kb.list_comments(conn, child)[-1].body
        approve(conn, first, A)
        assert get_task(conn, child).status == "todo"
        github.update(head=B)
        approve(conn, second, B)
        assert get_task(conn, child).status == "ready"
        _, sibling = review(
            conn, "other repo", pr=PR.replace("acme/repo", "acme/other")
        )
        assert sibling != child
        _, other_number = review(conn, "other number", pr=PR.replace("/7", "/8"))
        assert other_number != child

        github.update(head=B, conclusion="failure")
        assert not kb.complete_task(conn, child, metadata={"published_pr": PR})
        assert get_task(conn, child).accepted_sha is None
        github.update(conclusion="success")
        assert not kb.complete_task(
            conn, child, metadata={"published_pr": PR, "accepted_sha": A}
        )
        assert get_task(conn, child).status != "done"
        assert kb.complete_task(conn, child, metadata={"published_pr": PR})
        assert get_task(conn, child).accepted_sha == B
        third, reused = review(conn, "third", head=A)
        assert reused == child
        assert get_task(conn, child).status == "todo"
        assert get_task(conn, child).delivery_status == "invalidated"
        assert get_task(conn, child).accepted_sha == B
        github.update(head=A)
        approve(conn, third, A)
        assert kb.complete_task(conn, child)
        assert get_task(conn, child).accepted_sha == A
        assert get_task(conn, child).delivery_status != "invalidated"


def test_archive_preserves_managed_files_and_skips_races(github, tmp_path, monkeypatch):  # noqa: F811
    root = tmp_path / "workspaces"
    monkeypatch.setenv("HERMES_KANBAN_WORKSPACES_ROOT", str(root))
    folder = root / "evidence"
    folder.mkdir(parents=True)
    proof = folder / "proof"
    proof.write_text(A)
    with connect() as conn:
        closed = kb.create_task(
            conn, title="closed", completion_contract=PR, workspace_path=str(folder)
        )
        moved = kb.create_task(conn, title="moved", completion_contract=PR)
        active = kb.create_task(conn, title="active", completion_contract=PR)
        waiting = kb.create_task(
            conn, title="child", completion_contract=PR, parents=[closed]
        )

        def fetch(repo, numbers, *, want_open):
            with connect() as rival:
                with write_txn(rival):
                    rival.execute(
                        "UPDATE tasks SET completion_contract='local-only' WHERE id=?",
                        (moved,),
                    )
                assert kb.claim_task(rival, active)
            return {
                "pr7": {"number": 7, "url": PR, "state": "CLOSED", "headRefOid": A},
                "open": {"nodes": [], "totalCount": 0},
            }, {"remaining": 4900}

        report = ci.reconcile_prs(conn, apply=True, fetch=fetch)
        assert not report["errors"]
        assert get_task(conn, closed).status == "archived"
        assert get_task(conn, waiting).status == "archived"
        assert proof.read_text() == A
        assert get_task(conn, moved).status == "ready"
        assert get_task(conn, active).status == "running"


def test_reconcile_readonly_apply_and_races(github, monkeypatch, capsys):  # noqa: F811
    from hermes_cli import kanban
    from agent import delegation_context

    with connect() as conn:
        merged = kb.create_task(conn, title="merge", completion_contract=PR)
        closed = kb.create_task(
            conn, title="close", completion_contract=PR.replace("/7", "/8")
        )
        stale = kb.create_task(
            conn, title="stale", completion_contract=PR.replace("/7", "/9")
        )
        same = kb.create_task(
            conn, title="same", completion_contract=PR.replace("/7", "/10")
        )
        unbound = kb.create_task(conn, title=PR, body=PR)
        with write_txn(conn):
            conn.execute(
                "UPDATE tasks SET accepted_sha=? WHERE id IN (?, ?)", (A, stale, same)
            )
        calls = []

        def fetch(repo, numbers, *, want_open):
            calls.append((repo, numbers, want_open))
            states = {7: "MERGED", 8: "CLOSED", 9: "OPEN", 10: "OPEN"}
            result = {
                f"pr{n}": {
                    "number": n,
                    "url": PR.rsplit("/", 1)[0] + f"/{n}",
                    "state": states[n],
                    "headRefOid": B if n == 9 else A,
                }
                for n in numbers
            }
            result["open"] = {
                "totalCount": 3,
                "nodes": [
                    {
                        "number": n,
                        "url": PR.rsplit("/", 1)[0] + f"/{n}",
                        "headRefOid": B if n == 9 else A,
                    }
                    for n in (9, 10, 11)
                ],
            }
            return result, {"remaining": 4999, "cost": 1}

        before = list(conn.iterdump())
        report = ci.reconcile_prs(conn, fetch=fetch)
        assert list(conn.iterdump()) == before
        assert len(calls) == 1
        assert {r["task_id"] for r in report["closed_pr_cards"]} == {merged, closed}
        assert [r["task_id"] for r in report["stale_verdicts"]] == [stale]
        assert [r["number"] for r in report["open_prs_without_card"]] == [11]
        # A superficie do operador tambem abre mode=ro e nao chama init_db.
        monkeypatch.setattr(ci, "_graphql_pr_states", fetch)
        monkeypatch.setattr(
            kb, "init_db", lambda: pytest.fail("read-only called init_db")
        )
        parser = argparse.ArgumentParser()
        kanban.build_parser(parser.add_subparsers())
        argv = ["kanban", "reconcile-prs", "--json"]
        with monkeypatch.context() as m:
            m.setattr(delegation_context, "kanban_path_is_fenced", lambda path: True)
            assert kanban.kanban_command(parser.parse_args([*argv, "--apply"])) != 0
            assert kanban.kanban_command(parser.parse_args(argv)) == 0
        assert json.loads(capsys.readouterr().out)["mode"] == "report"
        with monkeypatch.context() as m:
            m.setattr(
                ci, "_graphql_pr_states", lambda *a, **kw: ({}, {"remaining": 4000})
            )
            assert kanban.kanban_command(parser.parse_args(argv)) == 2
            assert json.loads(capsys.readouterr().out)["errors"]
        assert list(conn.iterdump()) == before

        report = ci.reconcile_prs(conn, fetch=fetch, apply=True)
        assert not report["errors"]
        assert (
            get_task(conn, merged).status == get_task(conn, closed).status == "archived"
        )
        assert get_task(conn, stale).delivery_status == "invalidated"
        assert get_task(conn, stale).accepted_sha == A
        assert get_task(conn, same).delivery_status != "invalidated"
        assert get_task(conn, unbound).status != "archived"
        for task in (merged, closed):
            assert kb.list_comments(conn, task)
            assert json.loads(
                conn.execute(
                    "SELECT payload FROM task_events WHERE task_id=? AND kind='archived'",
                    (task,),
                ).fetchone()[0]
            )["reason"]
        # Repetir nao acrescenta eventos nem comentarios.
        after = list(conn.iterdump())
        ci.reconcile_prs(conn, fetch=fetch, apply=True)
        assert list(conn.iterdump()) == after

        raced = kb.create_task(
            conn, title="race", completion_contract=PR.replace("/7", "/9")
        )
        with write_txn(conn):
            conn.execute("UPDATE tasks SET accepted_sha=? WHERE id=?", (A, raced))

        def race(repo, numbers, *, want_open):
            with write_txn(conn):
                conn.execute("UPDATE tasks SET accepted_sha=? WHERE id=?", (B, raced))
            return fetch(repo, numbers, want_open=want_open)

        ci.reconcile_prs(conn, fetch=race, apply=True)
        assert get_task(conn, raced).delivery_status != "invalidated"


@pytest.mark.parametrize(
    "fault",
    [
        "network",
        "missing_head",
        "wrong_pr",
        "missing_pr",
        "low_rate",
        "partial",
        "conflict",
    ],
)
def test_reconcile_bad_evidence_never_changes_board(github, fault):  # noqa: F811
    with connect() as conn:
        task = kb.create_task(conn, title="bound", completion_contract=PR)
        with write_txn(conn):
            conn.execute("UPDATE tasks SET accepted_sha=? WHERE id=?", (A, task))
        calls = []

        def fetch(repo, numbers, *, want_open):
            calls.append(repo)
            if fault == "network":
                raise OSError("unavailable")
            node = {"number": 7, "url": PR, "state": "OPEN", "headRefOid": B}
            if fault == "missing_head":
                node["headRefOid"] = None
            if fault == "wrong_pr":
                node["url"] = PR.replace("/7", "/8")
            listed = {
                "number": 7,
                "url": PR,
                "headRefOid": A if fault == "conflict" else B,
            }
            return {
                "pr7": None if fault == "missing_pr" else node,
                "open": {
                    "nodes": [listed],
                    "totalCount": 2 if fault == "partial" else 1,
                },
            }, {"remaining": 0 if fault == "low_rate" else 4999}

        before = list(conn.iterdump())
        report = ci.reconcile_prs(conn, fetch=fetch, apply=True)
        assert list(conn.iterdump()) == before
        assert report["errors"]
        assert len(calls) == 1
