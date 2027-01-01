# Python coding

## Rules

- Make changes only where necessary, minimize impact.
- Use the Python standard library only in skill scripts (`skills/*/scripts/`) and hook scripts (`hooks/*/`); they run by path on machines without a project environment.
  - Third-party packages are allowed only in tests and CI tooling (`.github/scripts/`), installed via `uv run --with`.
- Keep each script a single self-contained file runnable by path. Do not create packages or shared modules across skills or hooks.
  - The only exception is `hooks/_shared/shell_commands.py`, the shell command parser the hooks share. Do not add other shared modules.
  - A hook may keep a large, separate part of its own script in a second module in its own directory (e.g. `hooks/block-destructive-commands/powershell_commands.py`). Import it from the script's resolved path; no other hook or skill may import it.
- Start every script with a module docstring stating its purpose.
- Add type hints for all new function parameters and return types.
- Match the existing docstring and formatting style of the file you edit.

## Tests

- Put tests in `skills/<name>/tests/test_*.py`, `hooks/<name>/tests/test_*.py`, or `.agents/scripts/tests/test_*.py`; load the script under test with `importlib.util.spec_from_file_location` as the existing tests do.
- Use only local fixtures (`tmp_path`, fake executables); NEVER touch real Claude/Codex settings, `gh`, or the network.
- Doc tests (tests that read `SKILL.md` or `references/`) check only mechanical promises: referenced paths exist, scripts are called in the required form (`uv run --no-project`), script options named in the docs exist in the script's argument definitions, and the cross-skill contract in `AGENTS.md` holds.
- Never pin instruction wording in a test, and never slice a doc by step number or heading. Check that wording was removed once, in that Issue's acceptance criteria (e.g. `git grep`), not in a permanent test.
