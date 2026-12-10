# Running the tests

Install the locked dependencies:

```bash
uv sync --locked --extra test
```

The tests need an empty PostgreSQL database. Create one and point
`TET_TEST_DB_URL` at it:

```bash
sudo -u postgres createuser --pwprompt test_tet
sudo -u postgres createdb test_tet -O test_tet
export TET_TEST_DB_URL=postgresql+psycopg2://test_tet:PASSWORD@localhost:5432/test_tet
```

Run all tests:

```bash
uv run --locked --extra test pytest
```

Verbose, with captured output shown:

```bash
uv run --locked --extra test pytest -rP -vv -s
```

Ignore DeprecationWarning:

```bash
uv run --locked --extra test pytest -rP -vv -s -W ignore::DeprecationWarning
```
