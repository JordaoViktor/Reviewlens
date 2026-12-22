from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from sqlalchemy import select

from reviewlens.application.seed import seed_demo
from reviewlens.application.services import create_review_run, ensure_api_token
from reviewlens.config import Settings, get_settings
from reviewlens.demo_data import get_fixture
from reviewlens.infrastructure import models
from reviewlens.infrastructure.db import Database
from reviewlens.infrastructure.logging_conf import configure_logging
from reviewlens.infrastructure.security import generate_token
from reviewlens.infrastructure.telemetry import setup_telemetry
from reviewlens.jobs.queue import dispatch_outbox_batch
from reviewlens.jobs.reconciler import reconcile_once
from reviewlens.jobs.runner_loop import drain_queue, worker_main


async def _seed(settings: Settings) -> dict[str, Any]:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            result = await seed_demo(session, settings)
            return result
    finally:
        await db.dispose()


async def _demo_review(settings: Settings, fixture_id: str) -> dict[str, Any]:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            seeded = await seed_demo(session, settings)
            workspace_id = seeded["workspace_id"]
            fixture = get_fixture(fixture_id)
            repo = await session.scalar(
                select(models.Repository).where(
                    models.Repository.workspace_id == workspace_id,
                    models.Repository.slug == fixture.repository_slug,
                )
            )
            if repo is None:
                raise SystemExit("demo repository not found after seeding")
            pr = await session.scalar(
                select(models.PullRequest).where(
                    models.PullRequest.repository_id == repo.id,
                    models.PullRequest.number == fixture.pr_number,
                )
            )
            if pr is None:
                raise SystemExit("demo pull request not found after seeding")
            existing = await session.scalar(
                select(models.ReviewRun)
                .where(
                    models.ReviewRun.pull_request_id == pr.id,
                    models.ReviewRun.workspace_id == workspace_id,
                )
                .order_by(models.ReviewRun.created_at.desc())
                .limit(1)
            )
            run, created = await create_review_run(
                session,
                workspace_id=workspace_id,
                repository=repo,
                pull_request=pr,
                source="fixture",
                input_ref={"fixture_id": fixture.fixture_id},
                actor_id=seeded["user_id"],
                force_new=existing is not None,
            )
            await session.commit()
            run_id = run.id
            async with db.session_factory() as session2:
                await dispatch_outbox_batch(session2, settings)
                await session2.commit()
        processed = await drain_queue(settings, queue="review", max_jobs=10)
        async with db.session_factory() as session:
            final = await session.scalar(
                select(models.ReviewRun).where(models.ReviewRun.id == run_id)
            )
            findings = list(
                (
                    await session.execute(
                        select(models.Finding).where(models.Finding.run_id == run_id)
                    )
                ).scalars()
            )
            scanners = list(
                (
                    await session.execute(
                        select(models.ScannerRun).where(models.ScannerRun.run_id == run_id)
                    )
                ).scalars()
            )
            agents = list(
                (
                    await session.execute(
                        select(models.AgentRun).where(models.AgentRun.run_id == run_id)
                    )
                ).scalars()
            )
            return {
                "review_run_id": str(run_id),
                "created": created,
                "processed_jobs": processed,
                "status": final.status if final else "unknown",
                "gate_state": final.gate_state if final else None,
                "gate_reason": final.gate_reason if final else None,
                "summary": final.summary if final else None,
                "findings": len(findings),
                "findings_by_rule": sorted({f.rule_id for f in findings}),
                "scanners": {s.adapter: s.status for s in scanners},
                "agents": {a.agent: a.status for a in agents},
            }
    finally:
        await db.dispose()


async def _reconcile(settings: Settings, purge_days: int | None) -> dict[str, int]:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            return await reconcile_once(
                session, settings, purge_older_than_days=purge_days
            )
    finally:
        await db.dispose()


async def _create_token(settings: Settings, name: str, token: str | None) -> dict[str, Any]:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            workspace = await session.scalar(
                select(models.Workspace).where(models.Workspace.slug == "demo")
            )
            if workspace is None:
                raise SystemExit("Demo workspace not found; run `make seed` first.")
            raw = token or generate_token(32)
            if len(raw) < 24:
                raise SystemExit("Token must be at least 24 characters.")
            entity = await ensure_api_token(
                session,
                workspace_id=workspace.id,
                name=name,
                token=raw,
                scope="read",
            )
            await session.commit()
            return {
                "token_id": str(entity.id),
                "name": entity.name,
                "scope": entity.scope,
                "token": raw,
            }
    finally:
        await db.dispose()


async def _dispatch_once(settings: Settings) -> int:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            count = await dispatch_outbox_batch(session, settings)
            await session.commit()
            return count
    finally:
        await db.dispose()


def _print(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reviewlens", description="ReviewLens operator CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="Seed demo workspace, account and fixture PRs")
    demo = sub.add_parser("demo-review", help="Run and verify a fixture review end-to-end")
    demo.add_argument("--fixture", default="payments-retry-helper")
    worker = sub.add_parser("worker", help="Run queue worker loop")
    worker.add_argument("--queue", default="all", choices=["review", "publishing", "all", "dispatcher"])
    worker.add_argument("--once", action="store_true")
    disp = sub.add_parser("dispatch", help="Dispatch pending outbox events once")
    disp.add_argument("--once", action="store_true", default=True)
    rec = sub.add_parser("reconcile", help="Recover leases, stuck runs and purge expired artifacts")
    rec.add_argument("--purge-days", type=int, default=None)
    tok = sub.add_parser("create-read-token", help="Create a read-only API token for MCP")
    tok.add_argument("--name", default="mcp-read")
    tok.add_argument("--token", default=None)
    sub.add_parser("evaluate", help="Run the evaluation harness (see evals runner)")

    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, file_path=settings.log_file_path)
    setup_telemetry(settings)

    if args.command == "seed":
        result = asyncio.run(_seed(settings))
        payload = {
            "workspace_id": str(result["workspace_id"]),
            "email": result["email"],
            "credentials_file": result["credentials_path"],
            "repositories": len(result["repository_ids"]),
            "pull_requests": len(result["pull_request_ids"]),
            "demo_password": (
                result["password"]
                if settings.demo_mode and settings.app_env in {"local", "test", "development"}
                else "<hidden>"
            ),
        }
        _print(payload)
        return 0
    if args.command == "demo-review":
        result = asyncio.run(_demo_review(settings, args.fixture))
        _print(result)
        return 0 if result["status"] in {"completed", "partial"} else 1
    if args.command == "worker":
        if args.once:
            count = asyncio.run(_dispatch_once(settings))
            processed = asyncio.run(worker_main(settings, queue=args.queue, once=True))
            _print({"dispatched": count, "processed": processed})
            return 0
        asyncio.run(worker_main(settings, queue=args.queue, once=False))
        return 0
    if args.command == "dispatch":
        count = asyncio.run(_dispatch_once(settings))
        _print({"dispatched": count})
        return 0
    if args.command == "reconcile":
        result = asyncio.run(_reconcile(settings, args.purge_days))
        _print(result)
        return 0
    if args.command == "create-read-token":
        result = asyncio.run(_create_token(settings, args.name, args.token))
        _print(result)
        return 0
    if args.command == "evaluate":
        from reviewlens.evaluation.cli import run_eval_cli

        return run_eval_cli(settings)
    return 1


if __name__ == "__main__":
    sys.exit(main())
