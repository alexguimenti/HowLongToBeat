# Excel Game Enricher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fill the empty Year / Genre / Game Id / Time to Beat / Score cells of `Games.xlsx` reliably. It must never turn a transient failure into a permanent "Unknown", and it must never damage the workbook.

**Architecture:** The plan splits `script.py` into a small `enricher/` package with one module per concern: names, HLTB matching, HLTB lookup, genres, cache, workbook I/O, and the pipeline that decides cell values. The workbook is read with openpyxl. It is written **only through Excel via COM** (pywin32), so the table `Table1`, the data validations and the formulas on the `Data` sheet stay intact. Every lookup returns an explicit outcome (`FOUND` / `NOT_FOUND` / `ERROR`). Only `FOUND` and `NOT_FOUND` write anything.

**Tech Stack:** Python 3.13, howlongtobeatpy 1.0.23, openai 3.41 (AsyncOpenAI), openpyxl 3.1.5 (read only), pywin32 (write), pytest 8.2. All of these are already installed, so no new dependencies are needed.

**Spec:** This plan has no separate spec. The agreed requirements are the review findings in the conversation of 2026-12-04, restated in "Requirements" below.

## Requirements (from the review)

- R1. Read from and write to `Games.xlsx` (sheet `Games`, table `Table1`, columns A–H: Game, Platform, Year, Genre, Game Id, Time to Beat, Score, Status). Drop CSV support.
- R2. A network or API error leaves the cell **blank**, so the next run retries it. Only a confirmed "not on HLTB" writes `Unknown`.
- R3. When HLTB returns several candidates, break the tie using the row's platform, then the year.
- R4. Send the platform to the LLM and key the reply by item number instead of by game name.
- R5. Clean names before searching (™ ® ©, curly quotes, edition suffixes). Support a manual alias for games the search keeps missing.
- R6. Never delete user rows. Duplicates are reported only.
- R7. Update the README.

## Global Constraints

- Never write the workbook with openpyxl. Saving through openpyxl drops the `x14:dataValidation` extension on column B. Writes go through `win32com.client` to Excel only.
- Only fill cells that are blank (`None` or whitespace). Never overwrite a non-blank cell, including `Unknown`.
- Numeric results are written as numbers: Year `int`, Game Id `int`, Score `int`, Time to Beat `float` rounded to 0.25. The word `Unknown` is written as a string.
- Allowed genres are exactly the 22 in the current `Config.GENRES_ALLOWED` list. The LLM may also answer `Unknown`.
- Platforms skipped for HLTB: `Pico 8`, because those games are not listed on HLTB. Their HLTB cells get `Unknown`.
- HLTB similarity threshold: `0.85`. HLTB concurrency: `5`. Retries per HLTB search: 3, with backoff of 1 s, 2 s and 4 s.
- The default per-run limit stays at `MAX_GAMES_TO_PROCESS = 300`.
- Commits require the user's explicit go-ahead (user rule). Every "Commit" step means: stage the files, show the message, and commit only once approved.

## Review Focus

1. Excel already has `Games.xlsx` open (the `~$Games.xlsx` lock file exists): the script stops **before** any network call and says to close the file. *(Task 6)*
2. The user sorts or edits the sheet while a run is in progress: before writing a row, the writer checks that A/B still hold the expected Game/Platform. If they don't, it skips that row and reports it. *(Task 6)*
3. HLTB starts returning errors or 403 partway through a run: those rows end with `ERROR`, their cells stay blank, and the final summary counts them. *(Tasks 3, 7)*
4. The LLM omits items, adds items or invents a genre outside the list: missing or invalid items stay blank, and extra items are ignored. *(Task 4)*
5. Ctrl+C during the network phase: the cache is saved and the workbook is left untouched. *(Task 7)*

## File Structure

| File | Responsibility |
|---|---|
| `enricher/__init__.py` | empty |
| `enricher/names.py` | Name cleaning and the variants used for search |
| `enricher/matching.py` | `Candidate`, platform map, `pick_best` |
| `enricher/hltb.py` | HLTB search with retries and aliases, returns `HltbOutcome` |
| `enricher/genres.py` | Prompt building, reply parsing and batching for the LLM |
| `enricher/cache.py` | JSON cache (v2) and migration of the old flat file |
| `enricher/workbook.py` | Read rows (openpyxl), lock check, write updates (COM) |
| `enricher/pipeline.py` | Row selection, turning outcomes into cell values, duplicate report, run orchestration |
| `script.py` | CLI only: `--file`, `--dry-run`, `--limit` |
| `aliases.json` | Optional: `{"Game|Platform": "HLTB search name"}` |
| `tests/test_*.py` | One test file per module |

---

### Task 1: Name cleaning

**Files:**
- Create: `enricher/__init__.py`, `enricher/names.py`, `tests/test_names.py`

**Interfaces:**
- Produces: `clean_name(name: str) -> str` and `search_variants(name: str) -> list[str]`. The first variant is always `clean_name(name)`. The list has no duplicates and keeps its order.

- [ ] **Step 1: Write the failing tests**

```python
from enricher.names import clean_name, search_variants

def test_clean_strips_marks_and_curly_quotes():
    assert clean_name("Yoshi’s Crafted World™ ") == "Yoshi's Crafted World"
    assert clean_name("CATAN® - Console Edition") == "CATAN - Console Edition"
    assert clean_name("Super  Mario   Odyssey") == "Super Mario Odyssey"

def test_variants_drop_edition_suffix_and_parentheses():
    assert search_variants("Cult of the Lamb: Cultist Edition") == ["Cult of the Lamb: Cultist Edition", "Cult of the Lamb"]
    assert search_variants("Sea of Stars - Sunset Edition") == ["Sea of Stars - Sunset Edition", "Sea of Stars"]
    assert search_variants("Tetris (Rev A)") == ["Tetris (Rev A)", "Tetris"]

def test_variants_keep_plain_names_single():
    assert search_variants("Hollow Knight") == ["Hollow Knight"]
    # "Definitive Edition" is part of HLTB's own title, so the full name must come first
    assert search_variants("Hyrule Warriors: Definitive Edition")[0] == "Hyrule Warriors: Definitive Edition"
```

- [ ] **Step 2: Run** `pytest tests/test_names.py -v`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement both functions in `enricher/names.py`.**
  - `clean_name` removes ™®©, maps ’‘ to `'` and “” to `"`, collapses whitespace and strips the ends.
  - `search_variants` adds two more names:
    - one without a trailing `[:-–] <words> Edition` suffix (regex, case-insensitive);
    - one without a trailing `(...)`.
- [ ] **Step 4: Run** `pytest tests/test_names.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** (with approval): `feat: add name cleaning for HLTB search`

### Task 2: Candidate ranking with platform and year

**Files:**
- Create: `enricher/matching.py`, `tests/test_matching.py`

**Interfaces:**
- Produces:
  - `@dataclass Candidate(name: str, game_id: int, year: int, main_story: float, review_score: int, platforms: list[str], similarity: float, main_count: int)`
  - `Candidate.from_entry(entry) -> Candidate`, built from a `howlongtobeatpy` entry: `game_name`, `game_id`, `release_world`, `main_story`, `review_score`, `profile_platforms`, `similarity` and `json_content["comp_main_count"]`.
  - `PLATFORM_MAP: dict[str, set[str]]`
  - `pick_best(cands: list[Candidate], platform: str, year: int | None, threshold: float = 0.85) -> Candidate | None`

`PLATFORM_MAP` maps sheet names to HLTB names. The names below were seen in live HLTB results on 2026-12-04 unless marked otherwise:

```python
PLATFORM_MAP = {
    "SNES": {"Super Nintendo"}, "NES": {"NES"}, "N64": {"Nintendo 64"},
    "Game Boy": {"Game Boy"}, "Game Boy Color": {"Game Boy Color", "Game Boy"},
    "Game Boy Advance": {"Game Boy Advance"}, "Nintendo DS": {"Nintendo DS"},
    "Game Cube": {"Nintendo GameCube"}, "Switch": {"Nintendo Switch", "Nintendo Switch 2"},
    "Mega Drive": {"Sega Mega Drive/Genesis"}, "Master System": {"Sega Master System"},
    "Game Gear": {"Sega Game Gear"}, "Sega Saturn": {"Sega Saturn"}, "Dreamcast": {"Dreamcast"},
    "PS1": {"PlayStation"}, "PlayStation": {"PlayStation"}, "PS2": {"PlayStation 2"},
    "PlayStation 2": {"PlayStation 2"}, "PS3": {"PlayStation 3"}, "PSP": {"PlayStation Portable"},
    "Xbox Series": {"Xbox Series X/S"}, "PC": {"PC"}, "DOS": {"PC"}, "MSX": {"MSX"},
    "Arcade": {"Arcade"}, "MAME": {"Arcade"}, "Neo Geo": {"Neo Geo", "Arcade"},
    "Neo Geo Pocket": {"Neo Geo Pocket", "Neo Geo Pocket Color"},
    "PC Engine": {"TurboGrafx-16"}, "TurboGrafx-CD": {"TurboGrafx-CD"}, "3DO": {"3DO"},
}
```

- [ ] **Step 1: Write the failing tests.** The fixture `c(**kw)` builds a `Candidate` with defaults.

```python
def test_tie_broken_by_platform():  # live case: "Resident Evil 4" returns 2023 remake and 2005 original, both sim 1.0
    remake = c(name="Resident Evil 4", year=2023, platforms=["PC", "Xbox Series X/S"], similarity=1.0)
    orig = c(name="Resident Evil 4", year=2005, platforms=["PlayStation 2", "Nintendo GameCube"], similarity=1.0)
    assert pick_best([remake, orig], "PS2", None) is orig
    assert pick_best([remake, orig], "Xbox Series", None) is remake

def test_below_threshold_is_none():
    assert pick_best([c(similarity=0.74)], "Switch", None) is None

def test_year_breaks_remaining_tie():
    a, b = c(year=1991, similarity=1.0), c(year=2019, similarity=1.0)
    assert pick_best([b, a], "Unknown", 1990) is a

def test_unmapped_platform_falls_back_to_similarity():
    a, b = c(similarity=0.9), c(similarity=0.95)
    assert pick_best([a, b], "Other", None) is b
```

- [ ] **Step 2: Run** `pytest tests/test_matching.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `pick_best`.** Drop candidates below the threshold, then take the max by this key: `(platform_match, round(similarity, 2), -abs(year - cand.year) if year else 0, main_count)`. `platform_match` is True when `PLATFORM_MAP.get(platform, set()) & set(cand.platforms)` is not empty.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Verify the `[UNVERIFIED]` map entries live.** Run one search per platform with the snippet below, confirm the platform name HLTB uses, and fix the map. Example games: Pokemon Gold → GBC, Sonic Adventure → Dreamcast, Metal Slug 1st Mission → NGP, Bonk's Adventure → PC Engine, Gex → 3DO.

```bash
python -c "from howlongtobeatpy import HowLongToBeat as H; print(H().search('Pokemon Gold')[0].profile_platforms)"
```

- [ ] **Step 6: Commit** (with approval): `feat: platform-aware HLTB candidate ranking`

### Task 3: HLTB lookup with explicit outcomes

**Files:**
- Create: `enricher/hltb.py`, `tests/test_hltb.py`, `aliases.json` (contents `{}`)

**Interfaces:**
- Consumes: `search_variants` (Task 1), `Candidate`, `pick_best` (Task 2)
- Produces:
  - `class Status(Enum): FOUND, NOT_FOUND, ERROR, SKIPPED`
  - `@dataclass HltbOutcome(status: Status, candidate: Candidate | None = None, error: str = "")`
  - `class HltbClient(search: Callable[[str], Awaitable[list]] | None = None, aliases: dict[str, str] | None = None, concurrency: int = 5, retries: int = 3, backoff: float = 1.0)`
  - `async HltbClient.lookup(name: str, platform: str, year: int | None) -> HltbOutcome`

`search` defaults to `HowLongToBeat().async_search`. It is injectable so the tests need no network.

- [ ] **Step 1: Write the failing tests**, with fake `search` functions and `backoff=0`.

```python
async def test_found_on_second_variant(): ...      # search("Cult of the Lamb: Cultist Edition") -> [] ; search("Cult of the Lamb") -> [entry sim 1.0] => FOUND
async def test_not_found_after_all_variants(): ... # every variant -> []  => NOT_FOUND
async def test_error_after_retries(): ...          # search raises 3 times => ERROR, call count == 3
async def test_recovers_on_retry(): ...            # raises once, then returns entry => FOUND
async def test_none_result_counts_as_error(): ...  # search returns None (library's silent-failure mode) every time => ERROR, not NOT_FOUND
async def test_alias_used_first(): ...             # aliases {"Skelost|Game Boy Color": "Skelost GBC"} => first search arg == "Skelost GBC"
async def test_pico8_skipped(): ...                # platform "Pico 8" => SKIPPED, search never called
```

Use `pytest-asyncio` if it is installed. If not, wrap each test body in `asyncio.run(...)`; do not install anything new.

- [ ] **Step 2: Run** `pytest tests/test_hltb.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `lookup`.**
  - Run each search under a semaphore, retrying on an exception or a `None` result.
  - The alias key is `f"{name}|{platform}"`. If an alias exists, search it first.
  - Stop at the first variant whose `pick_best` is not `None`.
  - If every variant came back as an empty list, return `NOT_FOUND`.
  - If any variant hit an error after all retries and nothing was found, return `ERROR`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** (with approval): `feat: HLTB lookup with retries, aliases and explicit outcomes`

### Task 4: Genre classification by item number

**Files:**
- Create: `enricher/genres.py`, `tests/test_genres.py`
- Modify: `script.py` (move `GENRES_ALLOWED` here as `ALLOWED_GENRES`)

**Interfaces:**
- Produces:
  - `ALLOWED_GENRES: list[str]` (the 22 genres)
  - `build_messages(items: list[tuple[str, str]]) -> list[dict]`, where each item is `(name, platform)`
  - `parse_reply(text: str, n: int) -> dict[int, str]`, which returns only valid indices `1..n` whose value is in `ALLOWED_GENRES + ["Unknown"]`
  - `class GenreClassifier(client, model: str = "gpt-4o-mini", batch_size: int = 20, concurrency: int = 4)`
  - `async GenreClassifier.classify(items: list[tuple[str, str]]) -> dict[int, str]`, where indices refer to positions in `items` (0-based) and anything missing means an error, so the cell is left blank
  - `.prompt_tokens: int` and `.completion_tokens: int`

- [ ] **Step 1: Write the failing tests**

```python
def test_prompt_numbers_items_with_platform():
    user = build_messages([("Zoop", "SNES"), ("Skelost", "Game Boy Color")])[-1]["content"]
    assert "1. Zoop (SNES)" in user and "2. Skelost (Game Boy Color)" in user

def test_parse_keeps_valid_only():
    assert parse_reply('{"1": "Puzzle", "2": "Dancing", "3": "RPG", "9": "RPG"}', 3) == {1: "Puzzle", 3: "RPG"}

def test_parse_accepts_unknown():
    assert parse_reply('{"1": "Unknown"}', 1) == {1: "Unknown"}

def test_parse_garbage_is_empty():
    assert parse_reply("not json", 2) == {}

async def test_classify_batch_error_leaves_batch_missing(): ...  # fake client raises for batch 2 of 2 => only batch-1 indices returned
```

- [ ] **Step 2: Run** `pytest tests/test_genres.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The system prompt lists the allowed genres and says: "If you do not know the game, answer Unknown". The reply format is `{"<number>": "<genre>"}`, requested with `response_format={"type": "json_object"}`. The fake client in the tests mirrors `client.chat.completions.create`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** (with approval): `feat: number-keyed genre classification with platform context`

### Task 5: Cache v2 with migration

**Files:**
- Create: `enricher/cache.py`, `tests/test_cache.py`

**Interfaces:**
- Produces: `class Cache(path: str)`, with these methods:
  - `.get_genre(name) -> str | None` and `.set_genre(name, genre)`, keyed by `clean_name(name).lower()`;
  - `.get_hltb(name, platform) -> dict | None` and `.set_hltb(name, platform, data: dict)`, keyed by `f"{clean_name(name).lower()}|{platform.lower()}"`;
  - `.save()`.

  The file format is `{"version": 2, "genre": {...}, "hltb": {...}}`.

- [ ] **Step 1: Write the failing tests**

```python
def test_migrates_v1_genres_and_drops_v1_hltb(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"zoop": {"Genre": "Puzzle", "Year": "1995", "Game Id": "11597"}}', encoding="utf-8")
    c = Cache(str(p))
    assert c.get_genre("Zoop") == "Puzzle"
    assert c.get_hltb("Zoop", "SNES") is None   # v1 was keyed by name only: unsafe across platforms (RE4 case)

def test_roundtrip(tmp_path): ...  # set_genre + set_hltb, save, reload => same values; file has "version": 2

def test_corrupt_file_starts_empty(tmp_path): ...  # "{oops" => empty cache, no exception
```

- [ ] **Step 2: Run** the tests. Expected: FAIL. **Step 3: Implement.** **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** (with approval): `feat: platform-keyed cache v2 with v1 genre migration`

### Task 6: Workbook read, lock check and safe COM write

**Files:**
- Create: `enricher/workbook.py`, `tests/test_workbook.py`

**Interfaces:**
- Produces:
  - `@dataclass GameRow(row: int, game: str, platform: str, year, genre, game_id, ttb, score, status)`, where `row` is the 1-based Excel row number
  - `COLUMNS = {"Year": 3, "Genre": 4, "Game Id": 5, "Time to Beat": 6, "Score": 7}`
  - `read_games(path: str, sheet: str = "Games") -> list[GameRow]`, using openpyxl with `read_only=True, data_only=True`
  - `class WorkbookLocked(Exception)` and `assert_not_locked(path: str) -> None`, which raises if `~$<filename>` exists in the same folder
  - `@dataclass RowUpdate(row: int, game: str, platform: str, values: dict[str, object])`
  - `write_updates(path: str, updates: list[RowUpdate], sheet: str = "Games") -> tuple[int, list[RowUpdate]]`, which returns the number of rows written and the rows skipped

- [ ] **Step 1: Write the failing tests**

```python
def test_read_games_from_fixture(tmp_path): ...    # build a tiny xlsx with openpyxl (header + 2 rows) => 2 GameRow, row numbers 2 and 3, blank cells read as None

def test_lock_file_detected(tmp_path):
    (tmp_path / "Games.xlsx").write_bytes(b"")
    (tmp_path / "~$Games.xlsx").write_bytes(b"")
    with pytest.raises(WorkbookLocked):
        assert_not_locked(str(tmp_path / "Games.xlsx"))

@pytest.mark.excel  # skipped automatically when Excel COM is unavailable
def test_write_preserves_validation_and_skips_moved_rows(tmp_path):
    # copy the real Games.xlsx to tmp; two updates: one for a real row, one whose game/platform does not match its row
    # => written == 1, skipped == [the mismatched one]
    # => openpyxl reads the new value back; sheet1.xml in the saved zip still contains "<x14:dataValidation"
    ...
```

- [ ] **Step 2: Run** `pytest tests/test_workbook.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `write_updates`.**
  - Open with `win32com.client.DispatchEx("Excel.Application")` with `Visible=False` and `DisplayAlerts=False`.
  - Raise `WorkbookLocked` if `wb.ReadOnly`.
  - For each update:
    - if cells A/B do not match `game`/`platform`, put the update on the skipped list;
    - otherwise set `.Value2` only on cells that are still blank.
  - Then `wb.Save()`. In a `finally`, close the workbook and call `Quit()`.
  - Register the `excel` marker in `pytest.ini` and skip those tests when `DispatchEx` fails.
- [ ] **Step 4: Run** `pytest tests/test_workbook.py -v`. Expected: PASS (the Excel test runs on this machine).
- [ ] **Step 5: Commit** (with approval): `feat: xlsx reader and COM writer that preserves table and validations`

### Task 7: Pipeline, CLI, README

**Files:**
- Create: `enricher/pipeline.py`, `tests/test_pipeline.py`, `pytest.ini` (if Task 6 did not already create it)
- Modify: `script.py` (replace its whole body with the CLI), `README.md`

**Interfaces:**
- Consumes: everything above
- Produces:
  - `needs_work(r: GameRow) -> bool`, true when any of the 5 target cells is blank
  - `cell_values(r: GameRow, hltb: HltbOutcome | None, genre: str | None) -> dict[str, object]`
  - `find_duplicates(rows: list[GameRow]) -> list[tuple[str, str, list[int]]]`
  - `async run(path: str, limit: int | None, dry_run: bool) -> RunSummary`
  - `RunSummary`, with counts `found`, `not_found`, `errors`, `skipped_rows`, `genre_errors`, plus the token cost

- [ ] **Step 1: Write the failing tests**

```python
def test_found_fills_only_blank_cells():
    r = row(year=1995, game_id=None, ttb=None, score=None, genre=None)
    v = cell_values(r, HltbOutcome(Status.FOUND, cand(year=2001, game_id=11597, main_story=0.8, review_score=42)), "Puzzle")
    assert v == {"Game Id": 11597, "Time to Beat": 0.75, "Score": 42, "Genre": "Puzzle"}   # Year kept: not blank

def test_error_writes_nothing():
    assert cell_values(row(), HltbOutcome(Status.ERROR), None) == {}

def test_not_found_and_skipped_write_unknown():
    for s in (Status.NOT_FOUND, Status.SKIPPED):
        assert cell_values(row(), HltbOutcome(s), None) == {k: "Unknown" for k in ["Year", "Game Id", "Time to Beat", "Score"]}

def test_found_zero_values_become_unknown():   # HLTB reports 0 when there is no data
    v = cell_values(row(), HltbOutcome(Status.FOUND, cand(year=0, main_story=0.0, review_score=0)), None)
    assert v["Year"] == v["Time to Beat"] == v["Score"] == "Unknown"

def test_duplicates_reported_not_removed():
    rows = [row(r=2, game="Zoop", platform="SNES"), row(r=3, game="zoop ", platform="SNES")]
    assert find_duplicates(rows) == [("zoop", "snes", [2, 3])]

async def test_interrupt_saves_cache_and_skips_write(monkeypatch, tmp_path): ...  # lookup raises KeyboardInterrupt => Cache.save called, write_updates not called
async def test_locked_file_aborts_before_network(tmp_path): ...                  # lock file present => WorkbookLocked raised, fake HLTB search never called
```

- [ ] **Step 2: Run** `pytest tests/test_pipeline.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `run`.**
  1. Check the lock, read the rows and print the duplicate report.
  2. Select the rows that `needs_work` and apply `limit`.
  3. Fill what the cache already has.
  4. Classify genres for the rows whose Genre is blank.
  5. Run the HLTB lookups for the rows whose HLTB cells are blank (`asyncio.gather`).
  6. Save the cache.
  7. Build the `RowUpdate`s, then either print them (`--dry-run`) or call `write_updates`.
  8. Print the summary.

  `script.py` handles the CLI: `--file` (default `Games.xlsx`), `--limit` (default 300; `0` means no limit) and `--dry-run`. It loads `.env` and calls `asyncio.run(run(...))`.
- [ ] **Step 4: Run** `pytest -v`. Expected: all PASS.
- [ ] **Step 5: Dry run on the real workbook.**
  - Run `python script.py --dry-run --limit 20`.
  - Expected: about 20 planned updates, mostly the Switch/Xbox rows added on 2026-12-04, with 0 errors. `Games.xlsx` is unchanged (same mtime).
- [ ] **Step 6: Real run, with user approval.**
  - Run `python script.py`.
  - Expected: the summary shows `errors` = 0 or a small number. Then reopen `Games.xlsx` in Excel and confirm:
    - the Platform dropdown still works;
    - the formulas on the `Data` sheet still update;
    - the new rows are filled.
- [ ] **Step 7: Update `README.md`.**
  - Usage: xlsx, flags, Excel must be closed, `aliases.json`.
  - The meaning of blank vs `Unknown`.
  - Remove the stale "5 workers" and "in-memory cache" claims.
- [ ] **Step 8: Commit** (with approval): `feat: xlsx enrichment pipeline with dry-run and safe retries`

---

## Out of scope (call it out, do not do)

- Deleting `games.csv`, `games_updated.csv` and `genre_cache.json`. Ask the user once the xlsx flow is proven.
- Whether `Games.xlsx` goes into git. It is currently untracked and not ignored. That is the user's call.
- Switching genre source to IGDB. Revisit only if the LLM genres turn out wrong in practice.
