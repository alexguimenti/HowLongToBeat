# HowLongToBeat & Genre Enricher

Fills the empty **Year**, **Genre**, **Game Id**, **Time to Beat** and **Score** cells of `Games.xlsx`. The data comes from [HowLongToBeat](https://howlongtobeat.com) (time, year, score, id) and an OpenAI model (genre, from a fixed list of 22).

## Requirements

- Windows with Microsoft Excel installed. The workbook is written through Excel itself, so the table, the Platform dropdown and the `Data` sheet formulas stay intact.
- Python 3.10+ and: `pip install howlongtobeatpy openai python-dotenv openpyxl pywin32 pytest pytest-asyncio`
- A `.env` file with `OPENAI_API_KEY=...` for genres. Without it the run still fills the HLTB columns and leaves Genre blank.

## Usage

Close `Games.xlsx` in Excel first. The script refuses to run while the file is open.

```bash
python script.py --dry-run          # show what would be written; changes nothing
python script.py                    # fill up to 300 rows that have blank cells
python script.py --limit 0          # no limit
python script.py --file Other.xlsx  # another workbook with the same layout
```

## What gets written

| Situation | Cells |
|---|---|
| Found on HLTB | Year, Game Id, Time to Beat (main story, rounded to 0.25 h), Score |
| Confirmed not on HLTB, or platform `Pico 8` | `Unknown` |
| Network error or HLTB rate limit | left **blank**, retried on the next run |
| Cell already has a value (including `Unknown`) | never overwritten |

To retry a game that ended up `Unknown`, clear its cells and run again.

## How it finds the right game

- **Name cleanup:** ™/® marks and curly quotes are removed. If the full name finds nothing, the name is retried without an "... Edition" suffix or a trailing `(...)`.
- **Similarity:** names are compared ignoring case and punctuation, with a threshold of 0.85.
- **Same-name games:** when several results tie (e.g. *Resident Evil 4* 2005 vs. the 2023 remake), the one released on the row's platform wins, then the one closest to the row's Year.
- **Aliases:** for games HLTB lists under another name, add an entry to `aliases.json`:

  ```json
  { "Inherit the Earth|DOS": "Inherit the Earth: Quest for the Orb" }
  ```

## Rate limits

HLTB blocks for a few minutes after too many searches; each search costs the library about 4 requests. The script searches 2 games at a time and retries with backoff. After 5 failed searches in a row it stops calling HLTB for the rest of the run. Run it again a few minutes later and only the blank cells are retried.

## Files

| File | Purpose |
|---|---|
| `script.py` | Command line entry point |
| `enricher/` | Name cleanup, HLTB matching and lookup, genres, cache, workbook I/O, pipeline |
| `game_data_cache.json` | Local cache: genres by name, HLTB data by name + platform |
| `aliases.json` | Optional manual search names |
| `tests/` | `pytest` suite. The Excel test runs on a copy of `Games.xlsx` and is skipped without Excel |
