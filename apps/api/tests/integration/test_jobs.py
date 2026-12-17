from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from reviewlens.application.services import create_review_run
from reviewlens.config import Settings
from reviewlens.errors import TerminalError, TransientError
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.jobs.queue import dispatch_outbox_batch
from reviewlens.jobs.reconciler import purge_expired, reconcile_once
from reviewlens.jobs.worker import process_next_job
from tests.conftest import seed_demo
from tests.helpers import run_jobs_once, session_scope


async def _make_demo_run(
    settings: Settings, *, force_new: bool = True, fixture_id: str = "payments-retry-helper"
) -> tuple[object, object]:
    seeded = await seed_demo(settings)
    async with session_scope(settings) as session:
        repo = await session.scalar(
            select(models.Repository).where(
                models.Repository.workspace_id == seeded["workspace_id"],
                models.Repository.slug == "acme/payments-api",
            )
        )
        pr = await session.scalar(
            select(models.PullRequest).where(
                models.PullRequest.repository_id == repo.id,
                models.PullRequest.number == 101,
            )
        )
        run, _created = await create_review_run(
            session,
            workspace_id=seeded["workspace_id"],
            repository=repo,
            pull_request=pr,
            source="fixture",
            input_ref={"fixture_id": fixture_id},
            actor_id=seeded["user_id"],
            force_new=force_new,
        )
        await session.commit()
        return run.id, pr.id


@pytest.mark.asyncio
async def test_outbox_dispatch_creates_exactly_one_job(settings: Settings) -> None:
    run_id, _ = await _make_demo_run(settings)
    async with session_scope(settings) as session:
        count = await dispatch_outbox_batch(session, settings)
        await session.commit()
        assert count == 1
        count_again = await dispatch_outbox_batch(session, settings)
        await session.commit()
        assert count_again == 0
        jobs = list((await session.execute(select(models.Job))).scalars())
        assert len(jobs) == 1
        assert jobs[0].kind == "review.requested"
        assert jobs[0].queue == "review"
        assert jobs[0].message_id.startswith("outbox:")
        assert jobs[0].payload["run_id"] == str(run_id)
        assert "content" not in str(jobs[0].payload).lower()
        events = list((await session.execute(select(models.OutboxEvent))).scalars())
        assert events[0].dispatched_at is not None
        assert events[0].attempts == 1


@pytest.mark.asyncio
async def test_outbox_retry_is_bounded_with_backoff(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _make_demo_run(settings)
    bounded = settings.model_copy(update={"outbox_max_attempts": 2})
    async with session_scope(settings) as session:
        now = datetime.now(UTC)
        await session.execute(
            update(models.OutboxEvent).values(next_attempt_at=now - timedelta(seconds=1))
        )
        await session.commit()
    calls = {"n": 0}

    async def boom(session: object, settings_arg: object, event: object) -> bool:
        calls["n"] += 1
        raise RuntimeError("broker down ghp_secret_should_not_leak")

    monkeypatch.setattr("reviewlens.jobs.queue.enqueue_event", boom)
    async with session_scope(bounded) as session:
        first = await dispatch_outbox_batch(session, bounded)
        await session.commit()
        assert first == 0
        event = await session.scalar(select(models.OutboxEvent))
        assert event.attempts == 1
        assert event.last_error == "RuntimeError"
        assert event.next_attempt_at > datetime.now(UTC)
        assert "ghp" not in (event.last_error or "")
    async with session_scope(bounded) as session:
        await session.execute(
            update(models.OutboxEvent).values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    async with session_scope(bounded) as session:
        second = await dispatch_outbox_batch(session, bounded)
        await session.commit()
        assert second == 0
        event = await session.scalar(select(models.OutboxEvent))
        assert event.attempts == 2
        assert event.last_error == "max_attempts_exceeded"
        assert calls["n"] == 2


@pytest.mark.asyncio
async def test_concurrent_workers_claim_job_only_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _make_demo_run(settings)
    async with session_scope(settings) as session:
        await dispatch_outbox_batch(session, settings)
        await session.commit()
    processed: list[str] = []

    async def slow_review(session: object, **kwargs: object) -> None:
        processed.append("started")
        await asyncio.sleep(0.2)
        processed.append("finished")

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", slow_review)

    async def worker(name: str) -> bool:
        async with session_scope(settings) as session:
            return await process_next_job(
                session, settings=settings, worker_id=name, queue="review"
            )

    results = await asyncio.gather(worker("worker-a"), worker("worker-b"))
    assert sum(1 for r in results if r) == 1
    assert processed == ["started", "finished"]
    async with session_scope(settings) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "succeeded"
        assert job.attempts == 1
        assert job.finished_at is not None


@pytest.mark.asyncio
async def test_transient_error_retries_then_fails_and_terminal_fails_immediately(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    retry_settings = settings.model_copy(update={"job_max_attempts": 2})
    run_id, _ = await _make_demo_run(retry_settings)
    async with session_scope(retry_settings) as session:
        await dispatch_outbox_batch(session, retry_settings)
        await session.commit()

    async def transient(session: object, **kwargs: object) -> None:
        raise TransientError("github_timeout")

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", transient)

    async with session_scope(retry_settings) as session:
        assert await process_next_job(
            session, settings=retry_settings, worker_id="w", queue="review"
        )
    async with session_scope(retry_settings) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "queued"
        assert job.attempts == 1
        assert job.available_at > datetime.now(UTC)
        await session.execute(update(models.Job).values(available_at=datetime.now(UTC) - timedelta(seconds=1)))
        await session.commit()
    async with session_scope(retry_settings) as session:
        assert await process_next_job(
            session, settings=retry_settings, worker_id="w", queue="review"
        )
    async with session_scope(retry_settings) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "failed"
        assert job.attempts == 2
        assert job.last_error == "github_timeout"
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "failed"
        assert run.error_code == "github_timeout"
        assert run.gate_state == "inconclusive"

    # Terminal error does not retry.
    run2_id, _ = await _make_demo_run(retry_settings)

    async def terminal(session: object, **kwargs: object) -> None:
        raise TerminalError("bad_policy")

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", terminal)
    async with session_scope(retry_settings) as session:
        count = await dispatch_outbox_batch(session, retry_settings)
        await session.commit()
        assert count == 1
    async with session_scope(retry_settings) as session:
        assert await process_next_job(
            session, settings=retry_settings, worker_id="w", queue="review"
        )
    async with session_scope(retry_settings) as session:
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run2_id))
        assert run.status == "failed"
        assert run.error_code == "bad_policy"
        jobs = list((await session.execute(select(models.Job).where(models.Job.state == "failed"))).scalars())
        assert len(jobs) == 2


@pytest.mark.asyncio
async def test_expired_job_lease_is_recovered_then_executes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _make_demo_run(settings)
    async with session_scope(settings) as session:
        await dispatch_outbox_batch(session, settings)
        await session.commit()
        job = await session.scalar(select(models.Job))
        job.state = "running"
        job.attempts = 1
        job.lease_owner = "dead-worker"
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=10)
        await session.commit()
    executed = {"count": 0}

    async def ok(session: object, **kwargs: object) -> None:
        executed["count"] += 1

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", ok)
    async with session_scope(settings) as session:
        assert await process_next_job(session, settings=settings, worker_id="new-worker", queue="review")
    assert executed["count"] == 1
    async with session_scope(settings) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "succeeded"
        assert job.attempts == 2
        assert job.lease_owner is None


@pytest.mark.asyncio
async def test_expired_job_lease_at_max_attempts_marks_run_failed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    bounded = settings.model_copy(update={"job_max_attempts": 1})
    run_id, _ = await _make_demo_run(bounded)
    async with session_scope(bounded) as session:
        await dispatch_outbox_batch(session, bounded)
        await session.commit()
        job = await session.scalar(select(models.Job))
        job.state = "running"
        job.attempts = 1
        job.lease_owner = "dead"
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=10)
        await session.commit()
    called = {"n": 0}

    async def ok(session: object, **kwargs: object) -> None:
        called["n"] += 1

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", ok)
    async with session_scope(bounded) as session:
        assert await process_next_job(session, settings=bounded, worker_id="w", queue="review")
    assert called["n"] == 0
    async with session_scope(bounded) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "failed"
        assert job.last_error == "lease_expired_retries_exhausted"
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "failed"
        assert run.error_code == "worker_lease_expired"


@pytest.mark.asyncio
async def test_reconciler_recovers_leases_stuck_runs_and_purges(
    settings: Settings, tmp_path: Path
) -> None:
    run_id, _ = await _make_demo_run(settings)
    async with session_scope(settings) as session:
        await dispatch_outbox_batch(session, settings)
        await session.commit()
        job = await session.scalar(select(models.Job))
        job.state = "running"
        job.attempts = 1
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        run.status = "scanning"
        run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()

    async with session_scope(settings) as session:
        # No active job is queued yet because job is 'running' so reconcile requeues then sees it.
        summary = await reconcile_once(session, settings)
        assert summary["requeued_jobs"] == 1

    async with session_scope(settings) as session:
        job = await session.scalar(select(models.Job))
        assert job.state == "queued"
        assert job.last_error == "lease_expired_requeued"
        # Remove the queued job to simulate an orphaned stuck run.
        await session.delete(job)
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()
    async with session_scope(settings) as session:
        summary = await reconcile_once(session, settings)
        assert summary["stuck_runs"] == 1
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "failed"
        assert run.error_code == "stuck_run"

    # Retention purge removes old terminal runs and their ephemeral artifacts.
    store = ArtifactStore(settings)
    async with session_scope(settings) as session:
        old_run = models.ReviewRun(
            workspace_id=run.workspace_id,
            repository_id=run.repository_id,
            pull_request_id=run.pull_request_id,
            head_sha="1" * 40,
            base_sha="2" * 40,
            policy_snapshot={},
            policy_digest="d" * 64,
            analyzer_config_version="1",
            status="completed",
            idempotency_key="old-run-key",
            source="fixture",
            input_ref={},
            completed_at=datetime.now(UTC) - timedelta(days=10),
        )
        session.add(old_run)
        await session.commit()
        store.save(
            old_run.workspace_id,
            old_run.id,
            {"version": 1, "files": {}, "base_files": {}, "diffs": []},
        )
        recent_run_id = run.id
    async with session_scope(settings) as session:
        purge = await purge_expired(session, settings, older_than_days=5)
        await session.commit()
        assert purge["purged_runs"] >= 1
        assert purge["purged_artifacts"] >= 1
        assert await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == old_run.id)) is None
        assert await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == recent_run_id)) is not None


@pytest.mark.asyncio
async def test_queue_isolation_review_worker_ignores_publishing_jobs(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = await seed_demo(settings)
    async with session_scope(settings) as session:
        session.add(
            models.Job(
                workspace_id=seeded["workspace_id"],
                queue="publishing",
                kind="publication.requested",
                message_id="outbox:publication-test",
                payload={"publication_id": "p", "workspace_id": str(seeded["workspace_id"]), "queue": "publishing"},
                state="queued",
                attempts=0,
                max_attempts=3,
                available_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        await session.commit()
    async with session_scope(settings) as session:
        assert not await process_next_job(session, settings=settings, worker_id="review-w", queue="review")
    calls = {"review": 0, "publish": 0}

    async def review_ok(session: object, **kwargs: object) -> None:
        calls["review"] += 1

    async def publish_ok(session: object, **kwargs: object) -> None:
        calls["publish"] += 1

    monkeypatch.setattr("reviewlens.jobs.worker.process_review_job", review_ok)
    monkeypatch.setattr("reviewlens.jobs.worker.process_publication_job", publish_ok)
    async with session_scope(settings) as session:
        assert await process_next_job(session, settings=settings, worker_id="pub-w", queue="publishing")
    assert calls == {"review": 0, "publish": 1}


@pytest.mark.asyncio
async def test_worker_supersedes_run_when_head_changed(settings: Settings) -> None:
    seeded = await seed_demo(settings)
    async with session_scope(settings) as session:
        repo = await session.scalar(
            select(models.Repository).where(
                models.Repository.workspace_id == seeded["workspace_id"],
                models.Repository.slug == "acme/payments-api",
            )
        )
        pr = await session.scalar(
            select(models.PullRequest).where(
                models.PullRequest.repository_id == repo.id,
                models.PullRequest.number == 101,
            )
        )
        run, _ = await create_review_run(
            session,
            workspace_id=seeded["workspace_id"],
            repository=repo,
            pull_request=pr,
            source="fixture",
            input_ref={"fixture_id": "payments-retry-helper"},
            actor_id=seeded["user_id"],
            force_new=True,
        )
        run_id = run.id
        await session.commit()
    async with session_scope(settings) as session:
        pr = await session.scalar(select(models.PullRequest).where(models.PullRequest.id == pr.id))
        pr.head_sha = "a" * 40
        await session.commit()
    result = await run_jobs_once(settings)
    assert result["processed"] >= 1
    async with session_scope(settings) as session:
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "superseded"
        assert run.gate_state == "inconclusive"
        findings = list(
            (await session.execute(select(models.Finding).where(models.Finding.run_id == run_id))).scalars()
        )
        assert findings == []
        assert all(job.state != "failed" for job in (await session.execute(select(models.Job))).scalars())


@pytest.mark.asyncio
async def test_real_worker_default_settings_processes_job(settings: Settings) -> None:
    run_id, _ = await _make_demo_run(settings)
    result = await run_jobs_once(settings)
    assert result["processed"] == 1
    async with session_scope(settings) as session:
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "completed"
        assert run.gate_state == "fail"
