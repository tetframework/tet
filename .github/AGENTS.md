- Pin every `uses:` to a full commit SHA with the version in a comment. Renovate updates them.
- Tools that actions install get an exact `version:` (uv); Python versions are exact.
- Install only from `uv.lock`: `uv sync --locked`, `uv run --locked`. Never `pip install`.
- Only the PyPI publish job in `release.yml` gets `id-token: write` (trusted publishing).
- Jobs that run the tests get the PostgreSQL service container (image pinned by digest) and
  `TET_TEST_DB_URL`.
