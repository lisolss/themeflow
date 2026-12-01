# Design Document

## Overview

The Export_Tool is a standalone Python script, `export_github_repo.py`, run manually from `c:\share\trade`. It copies the non-bot contents of `c:\share\trade\themeflow` into `themeflow/` (ThemeFlow_App) and the Bot_File_Set into `telegram-bot/` (Bot_App), strips Excluded_Paths from both, writes a `LICENSE`, a root `README.md`, a `telegram-bot/README.md`, a `telegram-bot/requirements.txt`, and a `.kiro/specs/themeflow-github-extraction/` copy, scans the result for secrets, runs a verification pass (including that every Bot_File_Set file resolves its `themeflow` imports), and prints the git commands the user runs by hand to create and push the GitHub repository. The script does not call git or GitHub itself — pushing is a manual, user-initiated step per the Introduction.

The script is driven by a small config block (source paths, Bot_File_Set, github user, export directory) so the file list can be edited in one place.

## Architecture

```
export_github_repo.py
├── load_config()              -- reads the config block / CLI overrides
├── check_destination()        -- Req 1.5: refuse to run into a non-empty dir
├── copy_themeflow_app()       -- Req 1.1-1.4, 2.1, 2.3-2.5: copytree minus Bot_File_Set minus Excluded_Paths
├── copy_bot_app()              -- Req 2.1-2.3, 2.9: copy each Bot_File_Set file into telegram-bot/
├── write_bot_readme()          -- Req 2.6
├── write_bot_requirements()    -- Req 2.7
├── check_bot_launch_scripts()  -- Req 2.8
├── check_unresolved_imports()  -- Req 2.10
├── write_license()             -- Req 3
├── write_readme()               -- Req 4.2
├── copy_kiro_directory()        -- Req 5
├── scan_for_secrets()           -- Req 6
├── verify_export()              -- Req 7
└── print_git_instructions()     -- Req 4.3, 6.4
```

Execution is a single linear pipeline (`main()`), run once per export attempt:

```
load_config
  -> check_destination
  -> copy_themeflow_app()
  -> copy_bot_app()                 --(missing Bot_File_Set path)--> MissingSourceError, exit 1
  -> write_bot_readme
  -> write_bot_requirements
  -> check_bot_launch_scripts       --(PYTHONPATH not set to both folders)--> exit 1, name script
  -> check_unresolved_imports       --(unresolved themeflow import)--> exit 1, name import
  -> write_license
  -> write_readme
  -> copy_kiro_directory
  -> scan_for_secrets --(findings)--> write report, exit 1, skip git instructions
                      --(clean)-----> verify_export
  -> verify_export --(any check fails)--> exit 1, name failed checks
                    --(all pass)--------> print_git_instructions, exit 0
```

Because `check_destination` already rejects a non-empty Export_Directory, there is no partial-overwrite case to design around: every run either starts clean or stops before copying anything.

## Components and Interfaces

### Config

```python
@dataclass(frozen=True)
class ExportConfig:
    source_root: Path                  # c:\share\trade\themeflow
    export_dir: Path                    # destination root
    github_user: str
    bot_file_set: tuple[str, ...]        # relative paths from source_root, e.g. "themeflow/telegram_backfill_cli.py"
    shared_modules: tuple[str, ...]      # dotted module names the bot imports from the engine, e.g. "themeflow.core.archive"
    excluded_names: frozenset[str] = frozenset({
        ".git", ".pytest_cache", "__pycache__", ".review_v42",
    })
    excluded_prefixes: tuple[str, ...] = (".venv-",)
    excluded_dir_names: frozenset[str] = frozenset({
        "data", "logs", "backups", "recovery",
    })
    excluded_files: frozenset[str] = frozenset({
        "configs/telegram_fetch.local.ini",
    })
    excluded_file_prefixes: tuple[str, ...] = (
        "configs/telegram_fetch.local.ini.bak_",
    )
```

`excluded_names` / `excluded_dir_names` / `excluded_prefixes` / `excluded_files` / `excluded_file_prefixes` together implement Excluded_Paths (glossary) as an exact-match set, a dir-name set, a directory-name prefix match (for `.venv-*`), and exact/prefix matches for the local Telegram config and its backups. A path is excluded if any directory component matches `excluded_dir_names` or `excluded_names`, the path (relative to `source_root`) starts with an `excluded_prefixes` entry, or the relative path equals an `excluded_files` entry or starts with an `excluded_file_prefixes` entry.

`bot_file_set` is the literal list from the Introduction (package modules, `tools/telegram/fetch_tg.py`, the four `scripts/telegram_*.ps1` / `install_*telegram*.ps1` scripts, `configs/telegram_fetch.ini.example`, the nine `tests/test_*telegram*.py` files, and the two `docs/superpowers/...telegram...` docs). `shared_modules` is the literal list of engine modules the bot imports (`themeflow.core.archive`, `themeflow.opportunity.models`, `themeflow.opportunity.notification`, `themeflow.opportunity.stage_shadow`, `themeflow.opportunity.watch_registry`, `themeflow.opportunity.watermarks`, `themeflow.opportunity.verification_queue`, `themeflow.llm.config_loader`).

### `check_destination(export_dir: Path) -> None`

- If `export_dir` exists and contains any entry, raises `ExportConflictError` with the path. `main()` catches this, prints the conflict, and exits non-zero without touching `export_dir`. (Req 1.5)

### `copy_themeflow_app(source_root: Path, export_dir: Path, config: ExportConfig) -> None`

- Walks `source_root` and copies every file into `export_dir/themeflow/` at the matching relative path, **except** files whose relative path is in `config.bot_file_set` and files matching Excluded_Paths. (Req 1.1, 1.2, 2.4)
- Implemented as a filtered walk rather than `shutil.copytree`, because `copytree`'s `ignore` callback only sees directory-level names and cannot easily express "skip this exact relative file but keep its siblings" for the Bot_File_Set exclusion.
- Never writes to `source_root`; copying is read-only on the source side, satisfying Req 1.4.
- Req 1.3 (no git history) follows from `export_dir` being a plain file copy with no `.git` created or copied — `.git` is also in `excluded_names` as a defensive backstop.

### `copy_bot_app(source_root: Path, export_dir: Path, config: ExportConfig) -> None`

- For each relative path in `config.bot_file_set`: resolve `source_root / relpath`; if it does not exist, raise `MissingSourceError(relpath)` before copying anything else in this step (Req 2.9).
- Otherwise copy it to `export_dir / "telegram-bot" / relpath`, preserving the relative sub-path from `source_root` (e.g. `telegram-bot/themeflow/opportunity/telegram_tracker.py`, `telegram-bot/tools/telegram/fetch_tg.py`) (Req 2.2).
- Applies the same Excluded_Paths predicate used in `copy_themeflow_app` to each candidate path before copying, so a Bot_File_Set entry that happens to live under an excluded directory is still skipped consistently (Req 2.3).
- Because `copy_themeflow_app` skips `bot_file_set` paths and `copy_bot_app` is the only writer of `telegram-bot/`, no Bot_File_Set file ever appears under `themeflow/` (Req 2.4), and `shared_modules` — never listed in `bot_file_set` — are only ever written by `copy_themeflow_app`, so they stay exclusively in `themeflow/` (Req 2.5).

### `write_bot_readme(export_dir: Path, config: ExportConfig) -> None`

- Writes `export_dir/telegram-bot/README.md`, listing `config.shared_modules`, stating that the Bot_App requires the ThemeFlow_App at `../themeflow`, and giving the `PYTHONPATH` command to add `../themeflow` (e.g. `set PYTHONPATH=..\themeflow;%PYTHONPATH%` / `$env:PYTHONPATH = "..\themeflow;$env:PYTHONPATH"`). (Req 2.6)

### `write_bot_requirements(export_dir: Path) -> None`

- Runs `pip freeze` (or reads a pre-captured freeze file, configurable) against `.venv-telegram` and writes the result to `export_dir/telegram-bot/requirements.txt`. (Req 2.7)

### `check_bot_launch_scripts(export_dir: Path) -> list[str]`

- Inspects each copied launch script under `telegram-bot/scripts/` and `telegram-bot/tools/telegram/` that starts a Python process; returns the names of any script whose `PYTHONPATH` assignment does not include both the `telegram-bot/` folder and the `themeflow/` folder. (Req 2.8)
- `main()` exits non-zero and names the offending script if this list is non-empty.

### `check_unresolved_imports(export_dir: Path, config: ExportConfig) -> list[str]`

- Parses every Bot_File_Set `.py` file as copied under `telegram-bot/` for `import themeflow...` / `from themeflow... import ...` statements.
- For each imported `themeflow` module, checks whether a matching module file exists under `export_dir/telegram-bot/` or `export_dir/themeflow/`.
- Returns the list of import names that resolve to neither location. (Req 2.10)
- `main()`: if non-empty, exits with a non-zero status and names each unresolved import.

### `write_license(export_dir: Path, github_user: str, year: int) -> None`

- Writes the standard, unmodified MIT license text to `export_dir/LICENSE`, substituting `year` and `github_user` into the copyright line only. (Req 3.1, 3.2)
- Design note for Req 3.3: the tool only ever writes `LICENSE` and never writes any other `LICENSE*`/`COPYING*` file; verification (below) additionally checks none exist, since a stray file could have been copied in from a source tree before exclusion rules were tightened.

### `write_readme(export_dir: Path, app_names: list[str], license_name: str) -> None`

- Writes `export_dir/README.md` naming both App_Folders (`themeflow/`, `telegram-bot/`), stating the license, and stating that `telegram-bot/` depends on `themeflow/`. (Req 4.2)

### `copy_kiro_directory(source_root_repo: Path, export_dir: Path) -> None`

- Copies `c:\share\trade\.kiro` to `export_dir/.kiro` in full, including `specs/themeflow-github-extraction/` (Req 5.1, 5.2). Note this source is the monorepo root `.kiro`, not `source_root` (`themeflow/`), since the spec lives at the monorepo level.
- After copy, scans every `.gitignore` file found anywhere under `export_dir` (root and per-app) for a line that would match `.kiro` or a path under it (e.g. `.kiro`, `.kiro/`, `/.kiro`, `**/.kiro/**`). If any match is found, raises `IgnoredKiroError` naming the offending file and line (Req 5.3). This runs before the secret scan so a misconfigured `.gitignore` is caught early.
- Req 5.4 (`git status` shows the spec file) is a consequence of 5.1–5.3 holding together with no exclusion rule copying over `.kiro`; it is checked directly in `verify_export`, not re-implemented here.

### `scan_for_secrets(export_dir: Path, report_path: Path) -> list[Finding]`

```python
@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    rule: str       # "env_file" | "local_ini" | "private_key" | "api_token" | "telegram_token"
    snippet: str
```

- Walks every file under `export_dir`.
- Filename rules: flags any file named `.env` or matching `.env.*` (Req 6.2), and any file matching `*.local.ini` (Req 6.2) — this is a defensive backstop in case a `*.local.ini` file slips past Excluded_Paths (e.g. one not named `telegram_fetch.local.ini`).
- Content rules (compiled regexes), applied to text files:
  - Private key block: `-----BEGIN [A-Z ]*PRIVATE KEY-----`
  - Telegram bot token: `\d{6,10}:[A-Za-z0-9_-]{35}`
  - Generic high-entropy API token patterns (AWS-style `AKIA[0-9A-Z]{16}`, generic `(?i)(api|secret)[_-]?key\s*[=:]\s*['"][A-Za-z0-9_\-]{16,}['"]`)
- Returns a list of `Finding`s; always writes the full list (even if empty) to `report_path`, which lives outside `export_dir` (Req 6.5), e.g. `c:\share\trade\.kiro\specs\themeflow-github-extraction\secret_scan_report.txt` or a user-supplied path.
- `main()`: if findings is non-empty, print each as `path:line  rule  snippet`, exit 1, and skip `print_git_instructions` entirely (Req 6.3, 6.4).

### `verify_export(export_dir: Path, config: ExportConfig) -> list[str]`

Returns a list of failed-check names (empty = all passed):

- `"missing:LICENSE"`, `"missing:.kiro"`, `"missing:README.md"`, `"missing:themeflow/"`, `"missing:telegram-bot/"` — existence checks (Req 7.1).
- `"excluded_path_present:<path>"` for every path under `export_dir` that matches Excluded_Paths — re-walks the tree with the same predicate used during copy, asserting zero matches (Req 7.2).
- `"gitignore_ignores_kiro:<file>"` — reruns the `.gitignore` scan from `copy_kiro_directory` (Req 7.3).
- `"bot_file_in_wrong_place:<path>"` for every Bot_File_Set entry not found under `telegram-bot/`, and for every Bot_File_Set entry found under `themeflow/` (Req 7.4).
- `main()`: if the list is non-empty, print each failed check name, exit 1 (Req 7.5). If empty, proceed to `print_git_instructions`.

### `print_git_instructions(export_dir: Path, github_user: str) -> None`

Prints, verbatim and copy-pasteable:

```
cd <export_dir>
git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin https://github.com/<github_user>/themeflow.git
git push -u origin main
```

(Req 4.3). Only reached when both the secret scan and verification pass.

## Data Models

The only persistent data model is the `Finding` list serialized to the scan report (plain text, one finding per line: `path\tline\trule\tsnippet`). Everything else is filesystem state (copied files) rather than structured data, so no schema is needed beyond the `ExportConfig` and `Finding` dataclasses above.

## Error Handling

| Condition | Requirement | Behavior |
|---|---|---|
| Export_Directory exists and is non-empty | 1.5 | Raise `ExportConflictError` before any copy; exit non-zero; print the conflicting path; no files written |
| A Bot_File_Set path does not exist in the source folder | 2.9 | Raise `MissingSourceError`; exit non-zero; print the missing path |
| A launch script's `PYTHONPATH` omits `telegram-bot/` or `themeflow/` | 2.8 | List the offending script name(s); exit non-zero |
| A Bot_File_Set module imports an unresolved `themeflow` module | 2.10 | Exit non-zero; name the unresolved import |
| `.gitignore` ignores `.kiro` | 5.3 | Raise `IgnoredKiroError`; exit non-zero; name the file and line |
| Secret scanner finds ≥1 match | 6.3, 6.4 | List findings with path:line; write report; exit non-zero; do not print git instructions |
| Verification check fails | 7.5 | List every failed check by name; exit non-zero; do not print git instructions |
| Unexpected I/O error during copy (permissions, disk full) | — (defensive) | Let the exception propagate with the offending path in the message; do not leave `print_git_instructions` reachable |

All failure paths are mutually exclusive and checked in pipeline order, so only one class of error is ever reported per run, and the git push instructions are gated behind every other check passing.

## Testing Strategy

**Unit tests** cover specific examples and edge cases:
- `check_destination` against an existing non-empty directory and a missing/empty one.
- `write_license` content contains the right year and `github_user`, and no other root file matches `LICENSE*`/`COPYING*` after a full export run.
- `scan_for_secrets` against a fixture file containing a known Telegram token format, a known private-key header, and a `*.local.ini` filename, confirming all are flagged with correct file/line.
- `copy_kiro_directory` against a `.gitignore` fixture containing `.kiro/` and one with an unrelated pattern, confirming the first raises and the second doesn't.
- `copy_bot_app` against a missing Bot_File_Set path, confirming `MissingSourceError` names that exact path.
- `check_unresolved_imports` against a Bot_File_Set file importing a `themeflow` module absent from both App_Folders, confirming the import name is reported.

**Property tests** cover universal behavior across generated file trees (see Correctness Properties below), using an in-memory or temp-directory fixture of randomly generated file/folder names, including names that collide with Excluded_Paths entries and with Bot_File_Set entries.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — a formal statement about what the system should do.*

### Property 1: Excluded paths never appear in the export

For any source file tree containing a mix of normal files and paths matching Excluded_Paths (`.venv-*`, `configs/telegram_fetch.local.ini` and its `.bak_*` variants, `data/`, `logs/`, `backups/`, `recovery/`, `.pytest_cache`, `__pycache__`, `.review_v42`, `.git`), after `copy_themeflow_app` and `copy_bot_app` run, no path under either App_Folder matches Excluded_Paths.

**Validates: Requirements 1.2, 2.3**

### Property 2: Copy leaves the source untouched

For any source file tree, running the full export pipeline does not modify the mtime, content, or existence of any file under `c:\share\trade\themeflow`.

**Validates: Requirements 1.4**

### Property 3: Non-empty destination is always rejected before copying

For any pre-existing destination directory containing at least one entry, `check_destination` raises before any write occurs under that directory, and the directory's contents are unchanged afterward.

**Validates: Requirements 1.5**

### Property 4: Bot_File_Set and the rest of the source are fully partitioned between the two App_Folders

For any source file tree where a subset of files is designated as the Bot_File_Set, after export: every Bot_File_Set file (not matching Excluded_Paths) appears under `telegram-bot/` at its original relative sub-path and nowhere under `themeflow/`; every non-Bot_File_Set file (not matching Excluded_Paths) appears under `themeflow/` and nowhere under `telegram-bot/`; and the Export_Directory contains exactly two top-level App_Folders.

**Validates: Requirements 2.1, 2.2, 2.4**

### Property 5: Shared modules stay exclusively in the engine folder

For any set of Shared_Modules (engine modules not in the Bot_File_Set) imported by Bot_File_Set files, after export each Shared_Modules file exists under `themeflow/` and no copy of it exists under `telegram-bot/`.

**Validates: Requirements 2.5**

### Property 6: Missing Bot_File_Set source is detected before copying

For any Bot_File_Set entry whose path does not exist on disk under the source folder, running `copy_bot_app` raises `MissingSourceError` naming that path, and no `telegram-bot/` folder entry is written for it.

**Validates: Requirements 2.9**

### Property 7: Unresolved bot imports are always caught

For any Bot_File_Set `.py` file that imports a `themeflow` module not present under either `telegram-bot/` or `themeflow/` in the Export_Directory, `check_unresolved_imports` reports that exact module name and the pipeline exits non-zero; for any Bot_File_Set file whose `themeflow` imports all resolve to one of the two App_Folders, `check_unresolved_imports` reports no finding for that file.

**Validates: Requirements 2.10**

### Property 8: License file is exclusive and well-formed

For any export run with a given `github_user` and year, the Export_Directory root contains exactly one file whose name starts with `LICENSE` or `COPYING`, it is named exactly `LICENSE`, and its content contains both the given year and `github_user` in the copyright line.

**Validates: Requirements 3.1, 3.2, 3.3**

### Property 9: No .gitignore in the export ignores .kiro

For any set of `.gitignore` file contents distributed across the Export_Directory (root and per-app), if none of their patterns match `.kiro` or a path under it, `copy_kiro_directory` and `verify_export` both report no `.kiro`-ignoring file; if at least one pattern does match, both report that file and exit non-zero.

**Validates: Requirements 5.3**

### Property 10: Secret scan finds every planted secret and nothing is pushed when it does

For any randomly generated file tree where some files are planted with a `.env`-style name, a `*.local.ini`-style name, a private-key block, an API-token-shaped string, or a Telegram-bot-token-shaped string, `scan_for_secrets` returns a finding for every planted instance with the correct file path and line number, and when the finding list is non-empty the overall export pipeline exits non-zero without printing git push instructions.

**Validates: Requirements 6.2, 6.3, 6.4**

### Property 11: Clean trees produce no false-positive secret findings

For any randomly generated file tree containing only ordinary source-like text (no planted secret patterns and no excluded filenames), `scan_for_secrets` returns an empty finding list and the scan report file still exists outside the Export_Directory.

**Validates: Requirements 6.1, 6.5**

### Property 12: Verification accepts complete exports and rejects every incomplete one

For any export output that is missing at least one of `LICENSE`, `.kiro/`, `README.md`, or an App_Folder, or that contains at least one Excluded_Paths match, or that contains a `.gitignore` ignoring `.kiro`, or that places a Bot_File_Set file under the wrong App_Folder (missing from `telegram-bot/` or present under `themeflow/`), `verify_export` returns a non-empty list naming every such failed check; for any export output with none of these defects, `verify_export` returns an empty list.

**Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5**

### Property 13: Git push instructions are gated on success

For any export run, the git push instructions are printed if and only if both the secret scan found zero findings and verification returned zero failed checks.

**Validates: Requirements 4.3, 6.4, 7.5**
