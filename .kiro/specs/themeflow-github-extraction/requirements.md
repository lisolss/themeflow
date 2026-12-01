# Requirements Document

## Introduction

This feature extracts the ThemeFlow code from the monorepo at `c:\share\trade` into a standalone, public, open-source GitHub repository. The repository contains two separate top-level app folders (the "Skeleton Crew" layout): `themeflow/` for the ThemeFlow engine and `telegram-bot/` for the Telegram bot, with the bot files separated out of the engine folder. The repository shows its open-source license in the GitHub About section and has a `.kiro` directory at the root that is not listed in `.gitignore`. The export is a fresh copy without git history. The user creates the GitHub repository and pushes it.

Open assumptions (easy to change):
- The second app is the Telegram bot that currently lives inside `c:\share\trade\themeflow` and runs under `.venv-telegram`.
- The license is MIT.
- The repository is `<github-user>/themeflow`.
- The source is `c:\share\trade\themeflow`, which has its own `.git`, `.gitignore`, `README.md`, `Start-ThemeFlow.ps1`, `configs/`, `scripts/`, `tests/`, `tools/`, `docs/`, and a nested Python package `themeflow/themeflow`.
- The bot is not a self-contained package. The bot modules import engine modules (`themeflow.core.archive`, `themeflow.opportunity.models`, `themeflow.opportunity.notification`, `themeflow.opportunity.stage_shadow`, `themeflow.opportunity.watch_registry`, `themeflow.opportunity.watermarks`, `themeflow.opportunity.verification_queue`, `themeflow.llm.config_loader`). These shared modules stay in the engine folder and are not copied. The bot's README documents the dependency, and the bot's launch scripts put the engine folder on `PYTHONPATH`.

Bot source files identified in `c:\share\trade\themeflow` (the Bot_File_Set):
- Package modules: `themeflow/telegram_backfill_cli.py`, `themeflow/telegram_watch_cli.py`, `themeflow/backfill/telegram.py`, `themeflow/notify/telegram_bot.py`, `themeflow/opportunity/telegram_backfill.py`, `themeflow/opportunity/telegram_fetch.py`, `themeflow/opportunity/telegram_tracker.py`.
- Fetcher: `tools/telegram/fetch_tg.py`.
- Scripts: `scripts/telegram_fetch.ps1`, `scripts/telegram_backfill_all.ps1`, `scripts/install_telegram_scheduler.ps1`, `scripts/install_telegram_backfill_once_scheduler.ps1`.
- Config template: `configs/telegram_fetch.ini.example`.
- Tests: `tests/test_backfill_telegram.py`, `tests/test_industry_telegram_cli.py`, `tests/test_telegram_analysis_budget.py`, `tests/test_telegram_backlog.py`, `tests/test_telegram_fetch_isolation.py`, `tests/test_telegram_history_backfill.py`, `tests/test_telegram_history_backfill_cli.py`, `tests/test_telegram_llm_response.py`, `tests/test_telegram_tracker.py`.
- Docs: `docs/superpowers/plans/2026-08-08-industry-opportunity-telegram.md`, `docs/superpowers/specs/2026-08-08-industry-opportunity-telegram-design.md`.
- Not exported: `configs/telegram_fetch.local.ini` and its `.bak_*` files (local credentials).

## Glossary

- **Export_Tool**: The script or procedure that copies source files from the monorepo into the Export_Directory.
- **Export_Directory**: The new local folder that becomes the root of the GitHub repository.
- **ThemeFlow_App**: The ThemeFlow engine source without the Bot_File_Set, placed in the folder `themeflow/` of the Export_Directory.
- **Bot_App**: The Telegram bot, placed in the folder `telegram-bot/` of the Export_Directory.
- **Bot_File_Set**: The list of Telegram bot source, script, config template, test, and doc files named in the Introduction.
- **Shared_Modules**: The engine modules imported by the Bot_File_Set, listed in the Introduction. They stay in ThemeFlow_App.
- **App_Folder**: One of the two top-level folders `themeflow/` and `telegram-bot/`.
- **Excluded_Paths**: `.venv-*` (including `.venv-telegram`), `configs/telegram_fetch.local.ini`, `configs/telegram_fetch.local.ini.bak_*`, `data/`, `logs/`, `backups/`, `recovery/`, `.pytest_cache`, `__pycache__`, `.review_v42`, and `.git`.
- **Secret_Scanner**: The check that searches Export_Directory files for credentials, tokens, and `.env` files.
- **License_File**: The file `LICENSE` at the Export_Directory root containing the MIT license text.
- **Kiro_Directory**: The `.kiro` directory at the Export_Directory root.
- **Repository**: The public GitHub repository `<github-user>/themeflow`.

## Requirements

### Requirement 1: Clean export of ThemeFlow

**User Story:** As a developer, I want the ThemeFlow code copied into a clean export folder, so that I can publish it without the rest of my monorepo.

#### Acceptance Criteria

1. WHEN the Export_Tool runs, THE Export_Tool SHALL copy the contents of `c:\share\trade\themeflow`, except the Bot_File_Set, into the `themeflow/` App_Folder of the Export_Directory.
2. THE Export_Tool SHALL omit every path matching Excluded_Paths from the Export_Directory.
3. THE Export_Tool SHALL create the Export_Directory without git history.
4. THE Export_Tool SHALL leave the source folder `c:\share\trade\themeflow` unmodified.
5. IF the Export_Directory already exists and is not empty, THEN THE Export_Tool SHALL stop and report the conflict without overwriting files.

### Requirement 2: Two separate app folders with the Telegram bot separated out

**User Story:** As a developer, I want the engine and the Telegram bot in two separate folders, so that the repository follows the Skeleton Crew layout.

#### Acceptance Criteria

1. THE Export_Directory SHALL contain exactly two App_Folders at its root: `themeflow/` and `telegram-bot/`.
2. WHEN the Export_Tool runs, THE Export_Tool SHALL copy each file of the Bot_File_Set into `telegram-bot/`, keeping the relative sub-path from the source folder (for example `telegram-bot/themeflow/opportunity/telegram_tracker.py` and `telegram-bot/tools/telegram/fetch_tg.py`).
3. THE Export_Tool SHALL apply the Excluded_Paths rules to the Bot_App in the same way as to the ThemeFlow_App.
4. THE Export_Directory SHALL contain no file of the Bot_File_Set inside `themeflow/`.
5. THE Export_Tool SHALL keep the Shared_Modules only in `themeflow/`, with no copy in `telegram-bot/`.
6. THE Bot_App SHALL contain a `README.md` that lists the Shared_Modules, states that the Bot_App requires the ThemeFlow_App at `../themeflow`, and describes how to put `../themeflow` on `PYTHONPATH`.
7. THE Bot_App SHALL contain a `requirements.txt` listing the Python packages installed in `.venv-telegram`.
8. WHEN a Bot_App launch script starts Python, THE Bot_App launch script SHALL set `PYTHONPATH` to include both the `telegram-bot/` folder and the `themeflow/` folder.
9. IF a file of the Bot_File_Set does not exist in the source folder, THEN THE Export_Tool SHALL stop and report the missing path.
10. IF a Bot_File_Set module imports a `themeflow` module that exists in neither `telegram-bot/` nor `themeflow/` of the Export_Directory, THEN THE Export_Tool SHALL exit with a non-zero status and name the unresolved import.

### Requirement 3: MIT license visible in About

**User Story:** As a maintainer, I want an MIT license that GitHub displays, so that visitors can see the open-source license in the About section.

#### Acceptance Criteria

1. THE Export_Directory SHALL contain the License_File at its root, named `LICENSE`.
2. THE License_File SHALL contain the unmodified MIT license text with the copyright year and the owner name `<github-user>`.
3. THE Export_Directory SHALL contain no other file at the root whose name starts with `LICENSE` or `COPYING`.
4. WHEN the Repository is pushed to GitHub, THE Repository SHALL show "MIT License" in the About section.

### Requirement 4: Public repository

**User Story:** As a maintainer, I want the repository to be public, so that anyone can view the code.

#### Acceptance Criteria

1. THE Repository SHALL have public visibility on GitHub.
2. THE Export_Directory SHALL contain a root `README.md` that names both App_Folders, states the license, and states that `telegram-bot/` depends on `themeflow/`.
3. WHEN the Export_Tool finishes, THE Export_Tool SHALL print the commands to initialize git, add the remote `https://github.com/<github-user>/themeflow.git`, and push the default branch.

### Requirement 5: Root .kiro directory not ignored

**User Story:** As a maintainer, I want a `.kiro` directory at the repository root that is committed, so that the specs are visible on GitHub.

#### Acceptance Criteria

1. THE Export_Directory SHALL contain the Kiro_Directory at its root.
2. THE Kiro_Directory SHALL contain a `specs/` subdirectory with the spec `themeflow-github-extraction`.
3. THE `.gitignore` files in the Export_Directory SHALL contain no pattern that matches `.kiro` or any path inside it.
4. WHEN `git status` is run in the initialized Export_Directory, THE Export_Directory SHALL list `.kiro/specs/themeflow-github-extraction/requirements.md` as an untracked or staged file.

### Requirement 6: Secret scan before publishing

**User Story:** As a maintainer, I want the export scanned for secrets, so that I do not publish credentials.

#### Acceptance Criteria

1. WHEN the Export_Tool finishes copying, THE Secret_Scanner SHALL scan every file in the Export_Directory.
2. THE Secret_Scanner SHALL flag files named `.env` or `.env.*`, files named `*.local.ini`, private key blocks, and strings matching common API token and Telegram bot token formats.
3. IF the Secret_Scanner flags at least one finding, THEN THE Export_Tool SHALL exit with a non-zero status and list each finding with its file path and line number.
4. IF the Secret_Scanner flags at least one finding, THEN THE Export_Tool SHALL withhold the push commands from its output.
5. THE Export_Tool SHALL write the scan report to a file outside the Export_Directory.

### Requirement 7: Pre-push verification

**User Story:** As a maintainer, I want a verification step, so that I can confirm the export meets the publication requirements before pushing.

#### Acceptance Criteria

1. WHEN verification runs, THE Export_Tool SHALL confirm the presence of `LICENSE`, `.kiro/`, `README.md`, and both App_Folders at the Export_Directory root.
2. WHEN verification runs, THE Export_Tool SHALL confirm that no path in the Export_Directory matches Excluded_Paths.
3. WHEN verification runs, THE Export_Tool SHALL confirm that no `.gitignore` pattern ignores `.kiro`.
4. WHEN verification runs, THE Export_Tool SHALL confirm that every Bot_File_Set file exists under `telegram-bot/` and none exists under `themeflow/`.
5. IF any verification check fails, THEN THE Export_Tool SHALL exit with a non-zero status and name each failed check.
