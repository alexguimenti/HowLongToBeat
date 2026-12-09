"""Fills the empty Year / Genre / Game Id / Time to Beat / Score cells of Games.xlsx.

Usage:
    python script.py                 # process up to 300 rows that have blank cells
    python script.py --dry-run       # show what would be written, change nothing
    python script.py --limit 0       # no limit
    python script.py --file Other.xlsx
    python script.py --rounds 1      # do not wait and retry when HLTB rate limits
"""
import argparse
import asyncio
import sys

from dotenv import load_dotenv

from enricher.pipeline import RunSummary, run, run_rounds
from enricher.workbook import WorkbookLocked

DEFAULT_LIMIT = 300
DEFAULT_ROUNDS, DEFAULT_WAIT_MIN = 3, 5


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich Games.xlsx with HowLongToBeat data and genres.")
    parser.add_argument("--file", default="Games.xlsx", help="workbook to update (default: Games.xlsx)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="max rows per run; 0 = no limit")
    parser.add_argument("--dry-run", action="store_true", help="print planned changes without writing")
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS,
                        help=f"runs in total while HLTB rate limits (default {DEFAULT_ROUNDS}); 1 = never wait")
    parser.add_argument("--wait", type=float, default=DEFAULT_WAIT_MIN,
                        help=f"minutes to wait between those runs (default {DEFAULT_WAIT_MIN})")
    args = parser.parse_args()
    load_dotenv()

    async def once() -> RunSummary:
        s = await run(args.file, limit=args.limit or None, dry_run=args.dry_run)
        print_summary(s, args.dry_run)
        return s

    try:
        asyncio.run(run_rounds(once, rounds=1 if args.dry_run else args.rounds, wait=args.wait * 60))
    except WorkbookLocked as e:
        print(f"Stopped: {e}")
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. Cache saved; this run's changes were not written to the workbook.")
        return 130
    return 0


def print_summary(s: RunSummary, dry_run: bool) -> None:
    print("\n--- Summary ---")
    print(f"HLTB: {s.found} found, {s.not_found} not found, {s.skipped_platform} skipped platform, "
          f"{s.from_cache} from cache, {s.errors} errors (left blank, retried next run)")
    if s.not_found or s.deferred or s.igdb_found:
        print(f"Not on HLTB: {s.igdb_found} filled from IGDB, {s.deferred} already searched today. "
              "Blank cells are retried on later days; they become Unknown after 3 misses over 30 days.")
    print(f"Genre: {s.genre_filled} filled, {s.genre_errors} left blank")
    print(f"OpenAI tokens: {s.prompt_tokens} prompt + {s.completion_tokens} completion = ${s.cost:.6f}")
    if dry_run:
        print(f"Dry run: {len(s.updates)} rows would be updated. Nothing was written.")
    else:
        print(f"Workbook: {s.rows_written} rows updated.")
        for u in s.moved_rows:
            print(f"  Skipped row {u.row} ({u.game} | {u.platform}): the sheet changed during the run.")


if __name__ == "__main__":
    sys.exit(main())
