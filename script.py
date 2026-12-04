"""Fills the empty Year / Genre / Game Id / Time to Beat / Score cells of Games.xlsx.

Usage:
    python script.py                 # process up to 300 rows that have blank cells
    python script.py --dry-run       # show what would be written, change nothing
    python script.py --limit 0       # no limit
    python script.py --file Other.xlsx
"""
import argparse
import asyncio
import sys

from dotenv import load_dotenv

from enricher.pipeline import run
from enricher.workbook import WorkbookLocked

DEFAULT_LIMIT = 300


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich Games.xlsx with HowLongToBeat data and genres.")
    parser.add_argument("--file", default="Games.xlsx", help="workbook to update (default: Games.xlsx)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="max rows per run; 0 = no limit")
    parser.add_argument("--dry-run", action="store_true", help="print planned changes without writing")
    args = parser.parse_args()
    load_dotenv()

    try:
        s = asyncio.run(run(args.file, limit=args.limit or None, dry_run=args.dry_run))
    except WorkbookLocked as e:
        print(f"Stopped: {e}")
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. Cache saved; the workbook was not changed.")
        return 130

    print("\n--- Summary ---")
    print(f"HLTB: {s.found} found, {s.not_found} not found (Unknown), {s.skipped_platform} skipped platform, "
          f"{s.from_cache} from cache, {s.errors} errors (left blank, retried next run)")
    print(f"Genre: {s.genre_filled} filled, {s.genre_errors} left blank")
    print(f"OpenAI tokens: {s.prompt_tokens} prompt + {s.completion_tokens} completion = ${s.cost:.6f}")
    if args.dry_run:
        print(f"Dry run: {len(s.updates)} rows would be updated. Nothing was written.")
    else:
        print(f"Workbook: {s.rows_written} rows updated.")
        for u in s.moved_rows:
            print(f"  Skipped row {u.row} ({u.game} | {u.platform}): the sheet changed during the run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
