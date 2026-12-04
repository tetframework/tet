Every example here and in `src/tet/` docstrings gets copied into applications.

- Views are `ServiceViews` classes from `tet.view`: read the request, call a service, return.
  No function views. Import from `tet.view` and `tet.services`, never `pyramid.view` or
  `pyramid_di`.
- Logic and data access live in `@service()` classes on `RequestScopedBaseService`,
  registered with `config.scan_services()` and injected with `autowired()`.
- The session: `autowired(Session)` in services and views, `request.find_service(Session)`
  elsewhere. Never `request.dbsession`.
- Models: `DeclarativeBase` with `DEFAULT_NAMING_CONVENTION`, `Mapped`, `mapped_column`,
  `select()`. Never `Column`, `declarative_base()` or `session.query()`.
- Table names are singular (`post`, `user_account`); a model is named for one row (`Post`),
  never `MyModel` or `PostModel`.
- PostgreSQL only, never SQLite. Database URLs and secrets come from environment variables.
- Datetimes are timezone-aware: `DateTime(timezone=True)`, `tet.util.clock.utc_now()`.
- UUID keys come from `uuid.uuid7()` (Python 3.14+), never `uuid4()`.
- Python 3.10+: annotate with `list[...]` and `X | None`, not `typing.List` / `Optional`.
- Commands use `uv add` and `uv run`, never `pip install`.
- Python code blocks must compile and be formatted: run `tools/format_doc_examples.py`.
  `tests/test_doc_examples.py` compile-checks them.
