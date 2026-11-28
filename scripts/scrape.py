"""Run or queue a scrape from the command line.

Usage:
    python -m scripts.scrape --source archmil --limit 60
    python -m scripts.scrape --source archny --limit 60
    python -m scripts.scrape --source tucson --force
    python -m scripts.scrape --all-sources
    python -m scripts.scrape --all-sources --state MA
    python -m scripts.scrape --queue --source archny
    python -m scripts.scrape --run-queue
"""

import argparse
import json
import sys

from sqlalchemy import select

from app.config import REQUEST_DELAY_SECONDS
from app.db import SessionLocal, init_db
from app.models import Source
from app.scraping.registry import SOURCE_CONFIGS, load_source
from app.scraping.runner import (
    build_fetcher,
    enqueue_job,
    execute_job,
    run_pending_jobs,
    run_scrape,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrape one registered source")
    parser.add_argument("--source", default="archmil", choices=sorted(SOURCE_CONFIGS))
    parser.add_argument(
        "--all-sources",
        action="store_true",
        help="Scrape every enabled source (optionally --state) with its default limit",
    )
    parser.add_argument("--state", help="With --all-sources, restrict to a state code")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--cities", nargs="*", default=None)
    parser.add_argument("--force", action="store_true", help="Ignore cached pages")
    parser.add_argument("--delay", type=float, default=REQUEST_DELAY_SECONDS)
    parser.add_argument("--ignore-robots", action="store_true")
    parser.add_argument("--queue", action="store_true", help="Queue instead of scraping now")
    parser.add_argument("--job", type=int, help="Execute an existing queued job")
    parser.add_argument("--run-queue", action="store_true", help="Execute queued jobs")
    args = parser.parse_args()

    init_db()

    if args.run_queue:
        results = run_pending_jobs()
        print(json.dumps(results, indent=2, default=str))
        return 0 if all(item["status"] == "done" for item in results) else 1

    if args.job is not None:
        result = execute_job(args.job)
        print(json.dumps(result, indent=2, default=str))
        return 0 if result["status"] == "done" else 1

    if args.all_sources:
        with SessionLocal() as session:
            keys = [
                source.key
                for source in session.scalars(
                    select(Source).where(Source.enabled.is_(True)).order_by(Source.key)
                ).all()
                if source.key != "state_seed"
                and (not args.state or source.state == args.state.upper())
            ]
        if not keys:
            print(json.dumps({"error": "No sources matched"}, indent=2))
            return 1

        results: list[dict] = []
        with build_fetcher(
            force=args.force,
            delay=args.delay,
            respect_robots=not args.ignore_robots,
        ) as fetcher:
            for key in keys:
                result = run_scrape(
                    fetcher,
                    source_key=key,
                    limit=args.limit,
                    cities=set(args.cities) if args.cities else None,
                    force=args.force,
                )
                results.append(result)
                print(
                    f"{key}: {result['status']} "
                    f"({result['parishes_seen']} parishes, "
                    f"{result['entries_upserted']} entries)",
                    flush=True,
                )

        summary = {
            "sources": len(results),
            "ok": sum(item["status"] == "ok" for item in results),
            "partial": sum(item["status"] == "partial" for item in results),
            "failed": sum(item["status"] == "failed" for item in results),
            "parishes_seen": sum(item["parishes_seen"] for item in results),
            "entries_upserted": sum(item["entries_upserted"] for item in results),
            "results": results,
        }
        print(json.dumps(summary, indent=2, default=str, ensure_ascii=False))
        return 0 if summary["failed"] == 0 else 1

    if args.queue:
        with SessionLocal() as session:
            source = load_source(session, args.source)
            job = enqueue_job(
                session,
                source_key=args.source,
                max_parishes=args.limit or source.default_limit,
                cities=set(args.cities) if args.cities else None,
                force=args.force,
                requested_by="cli",
            )
            session.commit()
        print(json.dumps(job, indent=2, default=str))
        return 0

    with build_fetcher(
        force=args.force,
        delay=args.delay,
        respect_robots=not args.ignore_robots,
    ) as fetcher:
        result = run_scrape(
            fetcher,
            source_key=args.source,
            limit=args.limit,
            cities=set(args.cities) if args.cities else None,
            force=args.force,
        )

    print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
    return 0 if result["status"] in {"ok", "partial", "skipped"} else 1


if __name__ == "__main__":
    sys.exit(main())
