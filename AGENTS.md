# instructions

- A monorepo of agent skills (shared by Claude Code and Codex) and Claude Code hooks.
  - Each skill lives in `skills/<name>/` with a `SKILL.md` (YAML frontmatter + instructions) and optional `scripts/`, `references/`, `tests/`.
  - Skills are symlinked directly from `skills/<name>/` in the main checkout of this repository into both `~/.agents/skills/<name>` and `~/.claude/skills/<name>` (never chained through each other). Only edits in the main checkout take effect at once; edits in another worktree take effect after they are merged into `main` and the main checkout is updated. Skills referenced as `~/.agents/skills/...` resolve to the main checkout.
  - Where `~/.agents/skills/` does not have these skills (e.g. a Claude Code cloud session, which only clones the repository), run `uv run --no-project .agents/scripts/link_skills.py` once before using a skill. It links every skill of the clone there and changes nothing that exists.
- `agent-docs/` holds the originals of docs distributed to other repositories. They are not rules of this repository; do not follow them when working here.
- Always respond in Japanese.
- Backward compatibility is NOT required.
  - NEVER add or keep compatibility layers, deprecated aliases, old config keys, or fallbacks for old script options.
  - When a script option, config key, output format, or file path changes, replace it outright and update every caller (`SKILL.md`, `references/`, other skills, tests, CI) in the same change.

## Skills

- Write `SKILL.md`, references, and script messages in English; keep the frontmatter `name` equal to the directory name.
- Before adding a skill or changing a skill's instructions (`SKILL.md`, `references/`, or text its scripts output), read `.agents/docs/skill.md` and follow it.
- When a skill calls another skill's script, refer to it by its installed path (`~/.agents/skills/<name>/scripts/...`).
- Cross-skill contract: a skill's instructions only work while they are in the agent's context, so a caller may repeat the behavioral rules it needs at decision time. Remove a reference because it is an implementation detail, not because it is duplicated.
  - A caller may name: the skill, its installed script paths, arguments, exit codes, and output formats documented in the provider's `SKILL.md`, mode names, and behavioral rules.
  - A caller must not name: the provider's config file names or paths, internal step numbers, or internal values (retry intervals, storage paths). If the caller needs such a value, make the provider's script output it.
  - A provider must not know its callers: no caller skill names, caller frontmatter, or copies of caller-specific text. Never keep the same text in two places with an instruction to keep them consistent.

## Hooks

- Each hook (Claude Code, and Codex when it supports Codex) lives in `hooks/<name>/` with its script and, as needed, supporting files (e.g. `config.conf`) and `tests/`.
  - `hooks/_shared/shell_commands.py` is not a hook but the shell command parser the hooks share. Import it from the script's resolved path; do not create a junction for it. After changing it, run the tests of every hook that imports it.
- Install a hook for each agent separately, never sharing one agent's installed path with the other:
  - Claude Code: create a junction `~/.claude/hooks/<name>` → `hooks/<name>/` in this repository, then register it in `~/.claude/settings.json` by that installed path.
  - Codex: create a junction `~/.codex/hooks/<name>` → `hooks/<name>/` in this repository, then register it in `~/.codex/hooks.json` by that installed path.
  - Never register this repository's path.
- Append `|| exit 1` to the registered command so that a missing script (exit 2 from `uv run`) does not block every tool call; return decisions as JSON on stdout with exit 0.

## Python

- Always use `uv run`.
- NEVER use `python -m`, `Set-Location` or one-liners and here-string in powershell.
- When working python coding, read `.agents/docs/python.md` and follow it.
- When running an external command with `subprocess`, resolve it with `shutil.which` and pass the resolved path; a bare name finds only `.exe` on Windows and skips `.cmd` shims earlier on `PATH`.

### Verification commands

- Validate skill frontmatter: `uv run --no-project --with pyyaml .github/scripts/validate_skills.py`
- Check code rules (bare executable names, doc test slices): `uv run --no-project .github/scripts/check_code_rules.py`
- Run tests: `uv run --no-project --with pytest -m pytest <test-path>`
  - Full suite: `uv run --no-project --with pytest -m pytest skills/quota-guard/tests skills/refine-issue/tests skills/detoxer/tests skills/pr-cross-review/tests skills/run-reviewer/tests skills/local-cross-review/tests skills/orca-issue-coordinator/tests skills/implement-review-merge/tests skills/fast-forward-local-branch/tests skills/qiita-post/tests skills/lookback/tests skills/ci-trimmer/tests skills/review-reset/tests skills/read-x-post/tests skills/scout-x-practice/tests skills/ruminate/tests skills/sync-agent-docs/tests hooks/block-destructive-commands/tests hooks/block-fork-pr-checkout/tests hooks/worker-quota-guard/tests .agents/scripts/tests --tb=short -q`
  - When adding a `tests/` directory to a skill, add it to the pytest job in `.github/workflows/validate.yml`.
- Before running any pytest command, read `.agents/docs/pytest.md` and follow it.
- When a pull request changes `scripts/` or `config.conf` of `skills/run-reviewer/` or `skills/local-cross-review/`, read `.agents/docs/verify.md` and follow it (a run with the real Codex and Claude).
- CI (`.github/workflows/validate.yml`) also runs shellcheck (`--severity=warning`) on `*.sh` and PSScriptAnalyzer on `*.ps1`; run them locally when available, otherwise rely on CI.

## Github

- Before creating a commit, read `.agents/docs/commit.md` and follow it.
- When creating a pull request, read `.agents/docs/pull-request.md` and follow it.

## Temporary files

- Create all temporary scripts and investigation files under `tmp/` at the repository root (git-ignored).
- NEVER create temporary files elsewhere; delete them when the task is complete.
