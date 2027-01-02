# Python coding

Follow [coding.md](coding.md) first; this file adds what is specific to Python.

## Rules

- Add docstrings for all functions and classes, in the style set by `convention` under `[tool.ruff.lint.pydocstyle]` in `pyproject.toml`.

## Structure

- State each module's responsibility in its module docstring.
- Re-export names from an `__init__.py` only as the package's public API, explicitly with `__all__`. Do not re-export a name whose module loads a heavy dependency that some importers of the package do not need, unless the name is loaded lazily: importing the package would then load that dependency for all of them.

## Lint

- ruff checks the limits of coding.md (C901, PLR0912, PLR0915) with the values in `pyproject.toml`, and fails on a stale `noqa` (RUF100). Existing debt is marked `# noqa: <codes>` on the `def` line.
- ruff requires type hints on return types and on all function parameters except a method's implicit first one (`self`, `cls`) (ANN): ty does not report a missing one, and does not check calls against a parameter that has none.
- ty checks types with the rules not turned off in `pyproject.toml`: `[tool.ty.rules]` turns rules off everywhere, and `[[tool.ty.overrides]]` turns some off only for the files it includes (such as `tests/**`). Do not turn a rule off to pass new code. A line that must pass gets `# ty: ignore[<rule>]` with a comment above saying why; a stale one fails (`unused-ignore-comment`).
- ruff also flags unused arguments (ARG; not in tests, where pytest passes fixtures). An argument a caller's signature requires stays, with `# noqa: ARG001 - <why>`.

## Tests

- Before adding a helper or fixture, search the `conftest.py` files under `tests/` and the test file you are editing.
- Share setup through pytest fixtures scoped as narrowly as the tests that use them.
