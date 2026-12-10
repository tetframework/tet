# Changes


Unreleased

    * The default JSON renderer serializes SQLAlchemy ``Row`` objects (the old
      ``AbstractKeyedTuple`` adapter never loaded on SQLAlchemy 1.4 or later)
      and ``uuid.UUID``.
    * A request has one SQLAlchemy session. ``request.find_service(Session)``
      called where the request has a context (a view, a subscriber, a login
      callback) returned a second session, on a second connection, next to the
      one ``autowired(Session)`` gives services: two transactions that commit
      one after the other and can block each other on the same row.
    * Requires SQLAlchemy 2.0. ``UserPasswordMixin`` uses ``mapped_column()``.
      ``tet.sqlalchemy.simple.declarative_base()`` is deprecated: subclass
      ``sqlalchemy.orm.DeclarativeBase`` with ``DEFAULT_NAMING_CONVENTION``.
    * New ``sqlalchemy`` extra installs ``pyramid_tm`` and ``zope.sqlalchemy``,
      which ``tet.sqlalchemy.simple`` needs: ``uv add "tet[sqlalchemy]"``.
    * ``tet.util.crypt.crypt()`` uses passlib's ``hash()`` instead of the
      deprecated ``encrypt()``; requires passlib 1.7.
    * Docs and docstrings: thin ``ServiceViews`` classes calling services,
      imports from ``tet.view`` and ``tet.services``, SQLAlchemy 2.0 models with
      singular table names, PostgreSQL only, configuration from the environment.
    * Docs fixes: removed settings Tet never read (``session.*``, ``csrf.secret``,
      ``auth.*``) and the nonexistent ``pyramid_session`` include; apps using
      ``security.csrf`` now register a session factory; Tonnikala template names
      are ``package:path`` specs (a bare path is not resolved relative to the
      view's package); the tutorials install ``tonnikala`` and
      ``tet[sqlalchemy]`` where they need them.
    * Development: dependencies are locked in ``uv.lock`` with a two-week
      cooldown; CI, releases and Read the Docs install from it. GitHub Actions
      and pre-commit hooks are pinned to commit SHAs, and Renovate keeps the
      pins, the lock and the CI Python patch versions current, two weeks
      behind. CI also runs on Python 3.15, and on the oldest supported Pyramid,
      1.9.4. Each ``CLAUDE.md`` only includes its ``AGENTS.md``.
    * ``tet.security`` (not yet released): ``TokenMixin``'s default table is
      ``token``, not ``tokens``; set ``__tablename__`` to keep the old name.
      Queries use ``select()``. The ``security`` extra includes ``sqlalchemy``
      and requires Pyramid 2.0. ``tet.security`` imports its token
      authentication names on first access, so ``tet.security.csrf`` and
      ``tet.security.authorization`` work again without the extra and on
      Pyramid 1.9; ``compat.ACLHelper`` is ``None`` before Pyramid 2.0.
    * ``tet.security`` (not yet released): an auth request that fails commits
      what the application recorded about the failure and nothing else. The
      views do their own writes inside a savepoint and roll it back before they
      return the error, so a failed login leaves no refresh token and a failed
      password change leaves the old password; the error responses carry
      ``X-Tm: commit``, removed before sending, so that
      ``pyramid_tm.default_commit_veto`` keeps the audit rows too.
      ``POST /users/me/password`` no longer answers 403 after changing the
      password when the refresh cookie is missing or stale: it and
      ``TetTokenService.delete_other_tokens()`` then delete every refresh token
      of the user. ``/token/refresh`` deletes an invalid refresh cookie, and
      ``/logout`` deletes the cookie with the path and domain of
      ``cookie_attributes``. ``handle_totp_setup()`` raises instead of
      returning ``success: False`` after replacing the pending secret.
    * ``tet.security`` (not yet released): an access token alone can no longer
      replace or remove the second factor. ``POST /mfa/app/disable`` needs the
      user's password in the payload (403 without it). ``POST /mfa/app/setup``
      answers 409 while a TOTP method is active; it replaced the secret of the
      active method, because ``get_method(is_active=False, verified=False)``
      did not filter on ``False``. ``get_method()`` now filters on every value
      but ``None``. Add ``UniqueConstraint("user_id", "method_type")`` to the
      MFA method model, as the guide's example now does.
    * ``tet.security`` (not yet released): the login rate limit counts an
      attempt against ``request.remote_addr``, not ``request.client_addr``:
      the latter is the first ``X-Forwarded-For`` entry, which the client
      writes, so the limit could be reset with a header. Behind a reverse
      proxy, have the WSGI server take the client address from the proxy or
      pass the new ``client_address_callback`` to
      ``set_token_authentication()``; otherwise all clients share one bucket.
    * ``tet.security`` (not yet released): settings are honoured everywhere.
      Logout and revoking tokens use ``user_id_column`` (they read
      ``.user_id`` and failed for any other name). ``AuthLoginResult``
      ``success=False`` refuses the login even with a ``user_id``; ``success``
      defaults to ``None``, and the result is true when it has a ``user_id``
      and was not refused. An access token without ``exp`` is rejected.
      ``CookieAttributes`` without ``name`` uses
      ``long_term_token_cookie_name`` (login answered 500); a different name
      is a ``ConfigurationError``, as are ``jwt_algorithm="none"``, an
      algorithm PyJWT cannot use, and a ``pwned_passwords_api_url`` that is
      not ``https://`` or does not end in ``/``. The ``security`` extra
      requires ``pyjwt>=2.10.1`` (older releases ignore the ``sub`` check)
      and ``requests>=2.32.4``.
    * ``tet.security`` (not yet released): the user's primary key may be a
      UUID. Login answered 500, because the ``user_id`` claim could not be
      serialised; the claim now carries the UUID as a string and
      ``request.authenticated_userid`` returns a ``uuid.UUID`` again when the
      token model's user column is one.
    * ``tet.security`` (not yet released): the ``AuthnLoginSuccess`` event of a
      login with TOTP carries the ``named_identity`` the login callback
      returned. It was read from a ``user_identity`` field of the request
      body, which the client could set to another user's name whenever the
      application's callback reads the identity from a different field.
    * ``tet.security`` (not yet released): ``POST /logout`` ends the session
      of the refresh token it is given, in the cookie or as ``refresh_token``
      in the JSON body, and no longer needs the access token: a session could
      not be ended once its access token had expired, and a client without
      cookies could not log out at all. New
      ``TetTokenService.find_token()``; ``delete_token()`` takes the stored
      token as ``token=``.
    * ``tet.security`` (not yet released): the breached-password check no
      longer logs the URL, which contains the SHA-1 prefix of the new
      password, when the service is unavailable; a response that is not a
      range no longer makes every password change fail; a padding entry with
      count 0 is not a breach; and the current password and the length rules
      are checked before anything is sent.
    * ``tet.security`` (not yet released): a request body the auth views
      cannot read is answered with 400 and a JSON ``message``: a body that is
      empty, not JSON or not a JSON object, a required field that is missing,
      a field that is not a string. These were 500s (``/mfa/app/verify``,
      ``/mfa/app/setup``, a login callback reading ``request.json_body``) or
      the 403 of a wrong password. New ``tet.security.payload`` has the
      ``json_object()`` and ``string_field()`` the views use, for login
      callbacks: the login view answers the ``HTTPBadRequest`` a callback
      raises, and a JSON decoding error from it, with 400 and an
      ``AuthnLoginFail`` event.
    * ``tet.security`` (not yet released): the model mixins work on any
      declarative base. On a ``MappedAsDataclass`` base SQLAlchemy 2.1 refused
      to map them, and 2.0 made their columns constructor arguments. The
      columns are now declared without ``Mapped[...]`` annotations: on a
      dataclass model they are not fields, so not constructor arguments and
      not in ``repr()``. The generated tables are unchanged. The services no
      longer call the constructor of the token, MFA method and replay-state
      models, which may now be dataclasses or have an ``__init__()`` of their
      own: rows are created with ``INSERT ... RETURNING`` through the new
      ``tet.security.models.insert_row()``. ``@validates`` methods and the
      ``before_flush``, ``before_insert`` and ``after_insert`` events of
      these models no longer run for the rows Tet creates.
    * New ``tet.util.clock.utc_now()`` returns the current time as an aware
      UTC datetime; ``tet.security`` uses it for every timestamp.
    * Development: the test suite needs PostgreSQL at ``TET_TEST_DB_URL``;
      ruff and pytest settings moved into ``pyproject.toml``.


2026-06-17  Antti Haapala  <antti.haapala@anttipatterns.com>

    * 0.6a2: Add ``tet.security`` module with JWT-based authentication,
      refresh tokens, TOTP multi-factor authentication, login rate limiting,
      password management, and Pyramid security policy integration.
      Installable via the ``tet[security]`` extra.
    * New SQLAlchemy model mixins: ``TokenMixin``,
      ``MultiFactorAuthenticationMethodMixin``, ``TOTPReplayStateMixin``,
      ``RateLimitAttemptMixin``.
    * Pyramid 2.0 compatibility for security/authorization imports.
    * Auth views registered via ``config.include("tet.security.authentication")``.
    * Event system for login, logout, password change, MFA, and token
      revocation (``tet.security.events``).
    * TOTP replay protection via a single high-water-mark row per user
      (``totp_replay_state_model``, ``TOTPReplayStateMixin``); the application
      binds the primary key. Use an UNLOGGED table so the hot login path adds no
      WAL traffic. Replaces the earlier used-code history table -- no growth and
      no cleanup job.
    * Login rate limiting by client IP.
    * Optional breached-password checking via Have I Been Pwned API
      (k-anonymity); opt in by passing ``pwned_passwords_api_url``. No external
      service is contacted unless configured.
    * ``set_token_authentication`` validates its arguments at configuration
      time, raising ``pyramid.exceptions.ConfigurationError`` on bad input.
    * Drop Python 3.8, 3.9 support. Require Python >= 3.10.


2026-06-16  Antti Haapala  <antti.haapala@anttipatterns.com>

    * 0.6a1: first 0.6 alpha. Migrated to a ``src/`` layout and replaced
      ``setup.py``/``setup.cfg`` with ``pyproject.toml``. PyPI publishing now
      uses OIDC trusted publishing via ``release.yml`` (no API token). Fixed
      ``Base64``/``CrockfordBase32.generate_characters`` to use ``secrets``.


2026-05-28  Antti Haapala  <antti.haapala@anttipatterns.com>

    * 0.5.0: ``tet.services`` now re-exports ``service``,
      ``RequestScopedBaseService``, ``ApplicationScopedBaseService``,
      ``BaseService`` and ``autowired`` from ``pyramid_di``. Application
      code should import these from ``tet.services`` rather than reaching
      into ``pyramid_di`` directly.


2025-01-28  Antti Haapala  <antti.haapala@anttipatterns.com>

    * Add Python 3.12, 3.13, 3.14 support. Drop Python 3.6, 3.7 support.
    * Add Sphinx documentation and ReadTheDocs integration.

2021-03-19  Antti Haapala  <antti.haapala@anttipatterns.com>

    * The tet.di request scoped services are now truly instantiated per request!

2016-08-19  Antti Haapala  <antti.haapala@anttipatterns.com>

    * SQLAlchemy root factory now gives NotFound on DataError; made into a implicit-namespace package;
      fixed backports.typing to greater than or equal to 1.1.

2013-09-07  Antti Haapala  <antti.haapala@anttipatterns.com>

    * renamed the package to `tet`
