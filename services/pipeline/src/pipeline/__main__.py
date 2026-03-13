# CLI entrypoint for the Prefect-based pipeline service.
#
# Usage:
#   python -m pipeline index-knowledge              # run the indexing flow
#   python -m pipeline index-knowledge --source medium --since 2026-03-01
#   python -m pipeline run                          # legacy: run old pipeline
#   python -m pipeline index                        # legacy: index_ready()
import argparse
import logging
import sys

from datetime import date


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(
        prog="pipeline",
        description="Newsletter pipeline — Prefect flows",
    )
    sub = parser.add_subparsers(dest="command")

    # ── index-knowledge flow ─────────────────────────────────────────────
    ik = sub.add_parser(
        "index-knowledge",
        help="Index raw_store content into ChromaDB knowledge store",
    )
    ik.add_argument(
        "--source",
        type=str,
        default=None,
        help="Filter by source_key (e.g. medium, the_batch)",
    )
    ik.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only index content from this date onward (YYYY-MM-DD)",
    )
    ik.add_argument(
        "--statuses",
        nargs="+",
        default=None,
        help="Vector statuses to process (default: pending ready)",
    )

    # ── legacy commands ──────────────────────────────────────────────────
    sub.add_parser("run", help="(legacy) Run the scraping pipeline once")
    sub.add_parser("index", help="(legacy) Index ready items into vector store")

    args = parser.parse_args()

    if args.command == "index-knowledge":
        from pipeline.flows.index_knowledge import index_knowledge

        result = index_knowledge(
            source_key=args.source,
            since=args.since,
            statuses=args.statuses,
        )
        print(f"Done: {result}")

    elif args.command == "run":
        from knowledge.pipeline import run

        run()

    elif args.command == "index":
        from knowledge.pipeline import index_ready

        index_ready()

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
