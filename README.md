# HowLongToBeat & Genre Enricher

Fills the empty **Year**, **Genre**, **Game Id**, **Time to Beat** and **Score** cells of `Games.xlsx`. The data comes from [HowLongToBeat](https://howlongtobeat.com) (time, year, score, id), from [IGDB](https://www.igdb.com) for games HLTB does not list (time, year, score), and from an OpenAI model (genre, from a fixed list of 22).

## Requirements

- Windows with Microsoft Excel installed. The workbook is written through Excel itself, so the table, the Platform dropdown and the `Data` sheet formulas stay intact.
- Python 3.10+ and: `pip install howlongtobeatpy openai python-dotenv openpyxl pywin32 pytest pytest-asyncio`
- Optional, in a `.env` file:
  - `OPENAI_API_KEY=...` for genres. Without it Genre stays blank (or use `/fill-games`, below).
  - `TWITCH_CLIENT_ID=...` and `TWITCH_CLIENT_SECRET=...` for the IGDB fallback. Create a free app at <https://dev.twitch.tv/console/apps> (any name, OAuth redirect `http://localhost`, category "Application Integration"). Without them games HLTB does not list stay blank.

## Usage

Close `Games.xlsx` in Excel first. The script refuses to run while the file is open.

```bash
python script.py --dry-run          # show what would be written; changes nothing
python script.py                    # fill up to 300 rows that have blank cells
python script.py --limit 0          # no limit
python script.py --file Other.xlsx  # another workbook with the same layout
python script.py --rounds 1         # do not wait and retry when HLTB rate limits
```

### From Claude Code

Type `/fill-games` in Claude Code, opened in this folder. Claude runs the script, waits out HLTB rate limits and runs it again, checks every match, fixes wrong ones with an alias, and fills the genres itself when there is no OpenAI key. The steps are in `.claude/commands/fill-games.md`.

## What gets written

| Situation | Cells |
|---|---|
| Found on HLTB | Year, Game Id, Time to Beat (main story, rounded to 0.25 h), Score |
| Not on HLTB, but on IGDB | Year, Time to Beat, Score from IGDB; Game Id stays blank |
| Not on HLTB yet | left **blank** and searched again on later days (at most once a day) |
| Not on HLTB after 3 searches over at least 30 days | the cells still blank become `Unknown` |
| Platform `Pico 8` (not on HLTB) | `Unknown` |
| Network error or HLTB rate limit | left **blank**, retried on the next run |
| Cell already has a value (including `Unknown`) | never overwritten |

Time to Beat is HLTB's Main Story time; when an entry has none, its Main + Extras time, then its all-styles average. IGDB's time is its "hastily" (main story) time.

To retry a game that ended up `Unknown`, clear its cells and run again.

## How it finds the right game

- **Name cleanup:** ™/® marks and curly quotes are removed. If the full name finds nothing, the name is retried without an "... Edition" suffix or a trailing `(...)`.
- **Similarity:** names are compared ignoring case, accents and punctuation (except `+`, so *Afterbirth* and *Afterbirth+* stay apart), with a threshold of 0.85. HLTB's trailing `(...)` (*Sparkster (SNES)*) and each of its alternative names count too.
- **Subtitles:** when nothing reaches the threshold, a row with the short title takes the HLTB entry that adds a subtitle (*Landstalker* → *Landstalker: The Treasures of King Nole*), but only if exactly one result does.
- **Same-name games:** when several results tie (e.g. *Resident Evil 4* 2005 vs. the 2023 remake), the one released on the row's platform wins, then the one closest to the row's Year. `Steam` rows count as PC.
- **Aliases:** for games HLTB lists under another name, add an entry to `aliases.json`:

  ```json
  { "Inherit the Earth|DOS": "Inherit the Earth: Quest for the Orb" }
  ```

  The key is the sheet's Game and Platform (case and extra spaces do not matter). Use HLTB's main game name. Its alternative names are a comma-separated list and do not match. After changing an alias, remove the game's entry from `hltb` in `game_data_cache.json` and clear its cells, or the old result is reused.

## Rate limits

HLTB blocks for a few minutes after too many searches; each search costs the library about 4 requests. The script searches 2 games at a time and retries with backoff. After 5 failed searches in a row it stops calling HLTB, writes what it has, waits 5 minutes and runs again for the blank cells, up to 3 runs in total (`--rounds`, `--wait`).

## Files

| File | Purpose |
|---|---|
| `script.py` | Command line entry point |
| `enricher/` | Name cleanup, HLTB matching and lookup, IGDB fallback, genres, cache, workbook I/O, pipeline |
| `game_data_cache.json` | Local cache: genres by name, HLTB data and not-found history by name + platform |
| `aliases.json` | Optional manual search names |
| `.claude/commands/fill-games.md` | The `/fill-games` Claude Code command |
| `tests/` | `pytest` suite. The Excel test runs on a copy of `Games.xlsx` and is skipped without Excel |
