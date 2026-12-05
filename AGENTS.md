# Tet

Pyramid framework extensions. Code in `src/tet/`, tests in `tests/`, Sphinx docs in `docs/`.
`docs/AGENTS.md` and `.github/AGENTS.md` have their own rules.

- Set up with `uv sync --locked --extra dev --group docs`; test with
  `uv run --locked --extra dev pytest`.
- Dependencies come only from `uv.lock`. Change them with `uv add` or `uv lock` and commit
  the lock. `[tool.uv] exclude-newer` keeps resolution to releases at least two weeks old.
- Git hooks are in `.pre-commit-config.yaml` (ruff 0.4.4, rstcheck, docs example checks).
- CI tests every Python version in `requires-python`; don't use syntax the oldest lacks.
- Docstrings in `src/tet/` become the API docs; their examples follow `docs/AGENTS.md`.
- User-visible changes get a `CHANGES.md` entry.
