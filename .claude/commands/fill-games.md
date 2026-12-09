---
description: Fill the blank Year / Genre / Game Id / Time to Beat / Score cells of Games.xlsx, check the matches and fix the wrong ones
---

Fill the blank cells of `Games.xlsx` (first sheet, `Games`) and check the result. Work in `C:\Users\alexg\Documents\Projects\HowLongToBeat`. Report in English, briefly.

## 1. Preconditions

- If `~$Games.xlsx` exists, the workbook is open in Excel: ask the user to close it and stop.
- Back up the workbook to the session scratchpad before the first write.

## 2. Run the script

Run `python script.py` as a background command, redirecting the output to a log in the scratchpad, and read the summaries and the per-row lines (`[i/n] Game (Platform): found <HLTB name>`, `not_found on IGDB as <name>`).

The script waits out HLTB rate limits by itself (5 minutes, up to 3 runs). If the last run still says "HLTB started rate limiting", tell the user to run `/fill-games` again later.

## 3. Check the matches

For every `found` line whose HLTB name differs from the row name beyond case and punctuation, decide whether it is the same game. Wrong matches seen before: an arcade game with the same name, the base game vs. its "+" or DLC edition, a single episode instead of the season, a "DX" entry with no time. Also question a Time to Beat that is implausible for the game.

For each `not found` row, search HLTB directly to see if it is listed under another name:

```bash
python -c "import asyncio; from howlongtobeatpy import HowLongToBeat
async def m():
    for r in (await HowLongToBeat(0.0).async_search('NAME') or [])[:8]: print(r.game_id, r.game_name, '|', r.game_alias, r.release_world, r.main_story, r.profile_platforms)
asyncio.run(m())"
```

Games not on HLTB stay blank and are searched again on later days; after 3 misses over 30 days their blank cells become `Unknown`. Rows filled from IGDB have a blank Game Id on purpose. List both kinds in the report.

## 4. Fix a wrong or missing match

1. Add `"<Game>|<Platform>": "<HLTB game_name>"` to `aliases.json`. Use HLTB's main `game_name`, never the `game_alias` text (it is a comma-separated list and does not score).
2. Remove the key `"<game lowercase>|<platform lowercase>"` from `hltb` in `game_data_cache.json`, if present.
3. Clear the row's Year, Game Id, Time to Beat and Score (columns C, E, F, G) through Excel, never openpyxl (saving with openpyxl drops the Platform dropdown):

   ```powershell
   $xl = New-Object -ComObject Excel.Application; $xl.Visible = $false; $xl.DisplayAlerts = $false
   try {
     $wb = $xl.Workbooks.Open("C:\Users\alexg\Documents\Projects\HowLongToBeat\Games.xlsx")
     $body = $wb.Worksheets.Item("Games").ListObjects.Item("Table1").DataBodyRange
     for ($i = 1; $i -le $body.Rows.Count; $i++) {
       if ($body.Cells.Item($i,1).Value2 -eq "GAME" -and $body.Cells.Item($i,2).Value2 -eq "PLATFORM") {
         foreach ($c in 3,5,6,7) { [void]$body.Cells.Item($i,$c).ClearContents() } }
     }
     $wb.Save(); $wb.Close($false)
   } finally { $xl.Quit(); [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl) }
   ```

   Only clear the cells the script wrote (do not clear a Year the user typed). A game that already became `Unknown` is retried the same way: add the alias and clear its `Unknown` cells.
4. Run `python script.py` again and confirm the row now has the right data.

## 5. Genres

If `.env` has `OPENAI_API_KEY`, the script already filled them. Otherwise classify the rows with a blank Genre yourself, using only the 22 names in `ALLOWED_GENRES` (`enricher/genres.py`) or `Unknown`, and write them with the project's writer, which only fills blank cells:

```python
from enricher.workbook import RowUpdate, write_updates
write_updates("Games.xlsx", [RowUpdate(row, game, platform, {"Genre": genre}), ...])
```

Take `row`, `game` and `platform` from `enricher.workbook.read_games("Games.xlsx")`.

## 6. Finish

- If any code changed, run `python -m pytest -q`.
- Confirm no `EXCEL.EXE` was left running.
- Report: rows filled, matches fixed, games left `Unknown` and why.
- Do not commit or push unless the user asks.
