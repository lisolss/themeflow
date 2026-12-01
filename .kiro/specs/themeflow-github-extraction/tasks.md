# Implementation Plan: ThemeFlow GitHub Extraction

## Overview

Implement the Export_Tool as a single Python script, `export_github_repo.py`, in `c:\share\trade`. It copies the non-bot contents of `c:\share\trade\themeflow` into `themeflow/` and the Bot_File_Set into `telegram-bot/`, writes the bot README and requirements, checks launch scripts and bot imports, writes the license, root README, and `.kiro` copy, scans for secrets, verifies the export, and prints the git commands. The tool never runs git or pushes; the user does that by hand.

Tests use `pytest` and `hypothesis` (property tests). Each test task writes to its own file under `tests/` (`tests/test_export_*.py`) so test tasks can run in parallel. Implementation tasks all edit `export_github_repo.py`, so they are placed in separate waves.

## Tasks

- [ ] 1. Set up the script skeleton and test scaffolding
  - Create `export_github_repo.py` with the `ExportConfig` and `Finding` frozen dataclasses from the design, including `bot_file_set`, `shared_modules`, `excluded_names`, `excluded_prefixes`, `excluded_dir_names`, `excluded_files`, and `excluded_file_prefixes`
  - Fill `bot_file_set` and `shared_modules` with the literal lists from the requirements Introduction
  - Define `ExportConflictError`, `MissingSourceError`, and `IgnoredKiroError`
  - Implement `load_config()` with defaults and CLI overrides (source root, export dir, github user)
  - Add a stub `main()` and an `if __name__ == "__main__"` entry
  - Create `tests/export_helpers.py` with a tmp-tree builder and `hypothesis` strategies for file trees that include Excluded_Paths names and Bot_File_Set names
  - _Requirements: 1.2, 2.1, 2.3_

- [ ] 2. Implement destination check and the two app copies
  - [ ] 2.1 Implement `is_excluded`, `check_destination`, and `copy_themeflow_app`
    - `is_excluded` implements the Excluded_Paths predicate (directory-component names, `.venv-` prefix, exact local ini file, `.bak_` prefix)
    - `check_destination` raises `ExportConflictError` for a non-empty export dir before any write
    - `copy_themeflow_app` is a filtered walk that skips Bot_File_Set paths and Excluded_Paths, writes only under `export_dir/themeflow/`, and never writes to the source
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 2.4, 2.5_

  - [ ] 2.2 Implement `copy_bot_app`
    - Raise `MissingSourceError` naming the path if any Bot_File_Set file is missing, before copying any file in this step
    - Copy each Bot_File_Set file to `export_dir/telegram-bot/<relative path>`, applying `is_excluded`
    - _Requirements: 2.1, 2.2, 2.3, 2.5, 2.9_

  - [ ]* 2.3 Write property test for excluded paths
    - File: `tests/test_export_copy_props.py`
    - **Property 1: Excluded paths never appear in the export**
    - **Validates: Requirements 1.2, 2.3**

  - [ ]* 2.4 Write property test for source immutability
    - File: `tests/test_export_source_untouched.py`
    - **Property 2: Copy leaves the source untouched**
    - **Validates: Requirements 1.4**

  - [ ]* 2.5 Write property test for non-empty destination
    - File: `tests/test_export_destination.py`
    - **Property 3: Non-empty destination is always rejected before copying**
    - **Validates: Requirements 1.5**

  - [ ]* 2.6 Write property test for the app partition
    - File: `tests/test_export_partition.py`
    - **Property 4: Bot_File_Set and the rest of the source are fully partitioned between the two App_Folders**
    - **Validates: Requirements 2.1, 2.2, 2.4**

  - [ ]* 2.7 Write property test for shared modules
    - File: `tests/test_export_shared_modules.py`
    - **Property 5: Shared modules stay exclusively in the engine folder**
    - **Validates: Requirements 2.5**

  - [ ]* 2.8 Write property test for a missing Bot_File_Set source
    - File: `tests/test_export_missing_source.py`
    - **Property 6: Missing Bot_File_Set source is detected before copying**
    - **Validates: Requirements 2.9**

- [ ] 3. Implement bot app artifacts and checks
  - [ ] 3.1 Implement `write_bot_readme`, `write_bot_requirements`, and `check_bot_launch_scripts`
    - `write_bot_readme` writes `telegram-bot/README.md` listing `shared_modules`, stating the `../themeflow` dependency, and giving the `PYTHONPATH` commands
    - `write_bot_requirements` runs `pip freeze` against `.venv-telegram` (or reads a configurable pre-captured freeze file) and writes `telegram-bot/requirements.txt`
    - `check_bot_launch_scripts` returns the names of launch scripts whose `PYTHONPATH` lacks `telegram-bot/` or `themeflow/`
    - _Requirements: 2.6, 2.7, 2.8_

  - [ ] 3.2 Implement `check_unresolved_imports`
    - Parse each copied Bot_File_Set `.py` file for `import themeflow...` and `from themeflow... import ...`
    - Resolve each module against `telegram-bot/` and `themeflow/` in the export dir and return the unresolved module names
    - _Requirements: 2.10_

  - [ ]* 3.3 Write property test for unresolved imports
    - File: `tests/test_export_imports.py`
    - **Property 7: Unresolved bot imports are always caught**
    - **Validates: Requirements 2.10**

  - [ ]* 3.4 Write unit tests for the bot artifacts
    - File: `tests/test_export_bot_artifacts.py`
    - Bot README lists every shared module and mentions `../themeflow` and `PYTHONPATH`
    - `requirements.txt` is written from a fixture freeze file
    - A launch script missing one of the two `PYTHONPATH` entries is named; a correct one is not
    - _Requirements: 2.6, 2.7, 2.8_

- [ ] 4. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 5. Implement license, root README, and `.kiro` copy
  - [ ] 5.1 Implement `write_license` and `write_readme`
    - `write_license` writes the unmodified MIT text to `LICENSE`, substituting only the year and `github_user`
    - `write_readme` writes the root `README.md` naming `themeflow/` and `telegram-bot/`, stating the MIT license, and stating that `telegram-bot/` depends on `themeflow/`
    - _Requirements: 3.1, 3.2, 3.3, 4.2_

  - [ ]* 5.2 Write property test for the license file
    - File: `tests/test_export_license.py`
    - **Property 8: License file is exclusive and well-formed**
    - **Validates: Requirements 3.1, 3.2, 3.3**

  - [ ] 5.3 Implement `copy_kiro_directory` with the `.gitignore` scan
    - Copy the monorepo `c:\share\trade\.kiro` to `export_dir/.kiro`, including `specs/themeflow-github-extraction/`
    - Implement a reusable `find_kiro_ignores(export_dir)` that scans every `.gitignore` under the export dir for `.kiro`, `.kiro/`, `/.kiro`, and `**/.kiro/**` patterns
    - Raise `IgnoredKiroError` with file and line when a match is found
    - _Requirements: 5.1, 5.2, 5.3, 5.4_

  - [ ]* 5.4 Write property test for `.gitignore` handling
    - File: `tests/test_export_gitignore.py`
    - **Property 9: No .gitignore in the export ignores .kiro**
    - **Validates: Requirements 5.3**

  - [ ]* 5.5 Write unit tests for license, README, and `.kiro` copy
    - File: `tests/test_export_docs_kiro.py`
    - License year and user; no other `LICENSE*` or `COPYING*` at the root; root README content
    - `.gitignore` fixture with `.kiro/` raises; an unrelated pattern passes
    - _Requirements: 3.2, 3.3, 4.2, 5.2, 5.3_

- [ ] 6. Implement the secret scanner
  - [ ] 6.1 Implement `scan_for_secrets`
    - Flag files named `.env` or `.env.*` and files matching `*.local.ini`
    - Apply regexes for private key blocks, Telegram bot tokens, AWS-style keys, and generic api/secret key assignments to text files
    - Always write the full finding list (including an empty one) to `report_path` outside the export dir, one `path\tline\trule\tsnippet` line per finding
    - _Requirements: 6.1, 6.2, 6.5_

  - [ ]* 6.2 Write property test for planted secrets
    - File: `tests/test_export_secrets_planted.py`
    - **Property 10: Secret scan finds every planted secret and nothing is pushed when it does**
    - **Validates: Requirements 6.2, 6.3, 6.4**

  - [ ]* 6.3 Write property test for clean trees
    - File: `tests/test_export_secrets_clean.py`
    - **Property 11: Clean trees produce no false-positive secret findings**
    - **Validates: Requirements 6.1, 6.5**

  - [ ]* 6.4 Write unit tests for the scanner
    - File: `tests/test_export_secrets_units.py`
    - Known Telegram token, private key header, and `*.local.ini` fixtures are flagged with the correct file and line
    - The report file is written outside the export dir
    - _Requirements: 6.2, 6.3, 6.5_

- [ ] 7. Implement verification
  - [ ] 7.1 Implement `verify_export`
    - Return `missing:LICENSE`, `missing:.kiro`, `missing:README.md`, `missing:themeflow/`, and `missing:telegram-bot/` for absent items
    - Return `excluded_path_present:<path>` for any Excluded_Paths match, reusing `is_excluded`
    - Return `gitignore_ignores_kiro:<file>` using `find_kiro_ignores`
    - Return `bot_file_in_wrong_place:<path>` for each Bot_File_Set entry missing from `telegram-bot/` or present under `themeflow/`
    - Check that no extra `LICENSE*` or `COPYING*` file exists at the root and that `.kiro/specs/themeflow-github-extraction/requirements.md` is present
    - _Requirements: 3.3, 5.4, 7.1, 7.2, 7.3, 7.4, 7.5_

  - [ ]* 7.2 Write property test for verification
    - File: `tests/test_export_verify.py`
    - **Property 12: Verification accepts complete exports and rejects every incomplete one**
    - **Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5**

- [ ] 8. Wire the pipeline together
  - [ ] 8.1 Implement `print_git_instructions` and the full `main()` pipeline
    - Run in order: `load_config`, `check_destination`, `copy_themeflow_app`, `copy_bot_app`, `write_bot_readme`, `write_bot_requirements`, `check_bot_launch_scripts`, `check_unresolved_imports`, `write_license`, `write_readme`, `copy_kiro_directory`, `scan_for_secrets`, `verify_export`, `print_git_instructions`
    - Exit 1 and name the offender on a conflict, a missing Bot_File_Set path, a launch script with a bad `PYTHONPATH`, an unresolved import, or an ignored `.kiro`
    - On secret findings, print `path:line  rule  snippet`, exit 1, and skip the git instructions
    - On failed verification checks, print each check name, exit 1, and skip the git instructions
    - Print `git init`, `git add .`, `git commit`, `git branch -M main`, `git remote add origin https://github.com/<github_user>/themeflow.git`, and `git push -u origin main` only when the scan and verification both pass
    - _Requirements: 1.5, 2.8, 2.9, 2.10, 4.3, 5.3, 6.3, 6.4, 7.5_

  - [ ]* 8.2 Write property test for git instruction gating
    - File: `tests/test_export_gating.py`
    - **Property 13: Git push instructions are gated on success**
    - **Validates: Requirements 4.3, 6.4, 7.5**

  - [ ]* 8.3 Write integration tests for the end-to-end export
    - File: `tests/test_export_integration.py`
    - A clean fixture export exits 0, prints the git commands, and has both App_Folders, `LICENSE`, `README.md`, and `.kiro/`
    - A fixture with a planted secret exits non-zero and prints no git commands
    - A non-empty destination, a missing Bot_File_Set path, and an unresolved bot import each exit non-zero
    - _Requirements: 1.5, 2.9, 2.10, 4.3, 6.3, 6.4_

- [ ] 9. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- `<github-user>` is a configuration value, not hardcoded
- Requirements 3.4 and 4.1 (GitHub About license display, public visibility) happen on GitHub after the user pushes and are not coding tasks
- Requirement 5.4 is covered by the verification check for the spec file plus the `.gitignore` scan
- Property tests validate universal correctness properties; unit and integration tests validate examples and edge cases

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2.1"] },
    { "id": 2, "tasks": ["2.2", "2.3", "2.4", "2.5"] },
    { "id": 3, "tasks": ["3.1", "2.6", "2.7", "2.8"] },
    { "id": 4, "tasks": ["3.2", "3.4"] },
    { "id": 5, "tasks": ["3.3"] },
    { "id": 6, "tasks": ["4"] },
    { "id": 7, "tasks": ["5.1"] },
    { "id": 8, "tasks": ["5.3", "5.2"] },
    { "id": 9, "tasks": ["6.1", "5.4", "5.5"] },
    { "id": 10, "tasks": ["7.1", "6.2", "6.3", "6.4"] },
    { "id": 11, "tasks": ["8.1", "7.2"] },
    { "id": 12, "tasks": ["8.2", "8.3"] },
    { "id": 13, "tasks": ["9"] }
  ]
}
```
