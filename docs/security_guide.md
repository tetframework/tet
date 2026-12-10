# Security Guide

`tet.security` provides JWT-based authentication, refresh tokens, multi-factor
authentication (TOTP), rate limiting, and password management for Pyramid
applications.  It builds on Tet's request-scoped services (`tet.services`, on
top of `pyramid_di`) and ships ready-made views that you can mount under any
route prefix.

Install it with the `security` extra, which also brings the transaction
packages of `tet.sqlalchemy.simple`. Token authentication is a Pyramid 2.0
security policy, so the extra requires Pyramid 2.0 or newer; `tet.security.csrf`
and `tet.security.authorization` need neither the extra nor Pyramid 2.0:

```bash
uv add "tet[security]" "psycopg[binary]"
```

## Quick start

### 1. Define your models

Your application provides the concrete models; Tet provides a mixin for each of
the three required ones (user, token, MFA method) plus two optional ones
(replay-protection state and rate-limit attempts).  You add the foreign keys
(or, for `TOTPReplayState`, the FK target via `__user_id_fk__`) and any extra
columns.  The examples use SQLAlchemy 2.0 typed declarative
(`Mapped` / `mapped_column`).  Table names are singular; `user` is a reserved
word in PostgreSQL, hence `user_account`.

```python
from sqlalchemy import ForeignKey, MetaData, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tet.security.models import (
    MultiFactorAuthenticationMethodMixin,
    RateLimitAttemptMixin,
    TOTPReplayStateMixin,
    TokenMixin,
)
from tet.sqlalchemy.password import UserPasswordMixin
from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


class UserAccount(UserPasswordMixin, Base):
    __tablename__ = "user_account"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str] = mapped_column()


class Token(TokenMixin, Base):
    user_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))


class MultiFactorAuthMethod(MultiFactorAuthenticationMethodMixin, Base):
    user_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))

    # One method of each type per user: two setups racing each other must not
    # leave two rows, which every later lookup would trip over.
    __table_args__ = (UniqueConstraint("user_id", "method_type"),)


class TOTPReplayState(TOTPReplayStateMixin, Base):
    """One high-water-mark row per user for TOTP replay protection.

    UNLOGGED -- ephemeral, safe to lose on a crash, and kept out of the WAL so
    it adds no write amplification on every login.  The mixin owns the
    ``user_id`` primary key; you only point it at your user table.
    """
    __user_id_fk__ = "user_account.id"
    __table_args__ = {"prefixes": ["UNLOGGED"]}


class RateLimitAttempt(RateLimitAttemptMixin, Base):
    """UNLOGGED table for login rate-limiting."""
    __table_args__ = {"prefixes": ["UNLOGGED"]}
```

The user's primary key may be an integer or a UUID.  With a UUID key, declare
the foreign keys as `Mapped[uuid.UUID]`; the access token then carries the key
as a string and `request.authenticated_userid` is a `uuid.UUID` again, so it
compares equal to `user.id`:

```python
import uuid


class UserAccount(UserPasswordMixin, Base):
    __tablename__ = "user_account"
    # uuid.uuid7 is new in Python 3.14
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    email: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str] = mapped_column()


class Token(TokenMixin, Base):
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
```

The token's own `id` stays an integer: it is part of the refresh token's
format.

`TokenMixin` stores hashed refresh tokens.  `UserPasswordMixin` (from
`tet.sqlalchemy.password`) gives you `password` (a hashed column via passlib) and
`validate_password()`.

`TOTPReplayState` and `RateLimitAttempt` are optional.  `TOTPReplayStateMixin`
owns the **primary key** -- ``user_id`` is the FK declared ``primary_key=True``
(one row per user), so you only set ``__user_id_fk__`` to your user table's PK.
Mark both `UNLOGGED`: they hold ephemeral data that is safe to lose on a crash,
and keeping them out of the write-ahead log avoids WAL writes on the hot login
path.

#### Any declarative base, any constructor

The mixins do not depend on how you declare your models.

**Dataclass models.**  The mixins work unchanged on a base with
`MappedAsDataclass`:

```python
class Base(MappedAsDataclass, DeclarativeBase):
    metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


class Token(TokenMixin, Base):
    user_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
```

A mixin's columns are mapped, but they are not dataclass fields.  They are not
arguments of the generated `__init__()`, and they are not in `repr()`: a token
hash or a TOTP secret does not end up in a log line with the object.  `==`
does not compare them either, so two tokens of one user compare equal.  To
make a column a field, declare it again in your model, for example
`id: Mapped[int] = mapped_column(primary_key=True, init=False)`.

**Constructors.**  Tet does not call the constructor of your models.  It
creates the token, MFA method and replay-state rows with `INSERT ... RETURNING`
(`tet.security.models.insert_row()`), so a model may be a dataclass with
required fields or have an `__init__()` of its own.  Two things follow:

- A column you add to one of these models must be nullable or have a default
  (`default=` or `server_default=`): Tet does not know to fill it.
- The insert does not go through the unit of work.  For the rows Tet creates,
  the model's `@validates` methods and the `before_flush`, `before_insert` and
  `after_insert` events do not run.  To react to a login or a new MFA method,
  subscribe to the [events](#events).

### 2. Write a login callback

The login callback is where *your* authentication logic lives.  Tet calls it
with the current request; you verify credentials and return an
`AuthLoginResult`:

```python
from sqlalchemy import select
from sqlalchemy.orm import Session
from tet.security.config import AuthLoginResult
from tet.security.payload import json_object, string_field


def login_callback(request):
    body = json_object(request)
    email = string_field(body, "user_identity")
    password = string_field(body, "password")

    session = request.find_service(Session)
    user = session.scalars(
        select(UserAccount).where(UserAccount.email == email)
    ).one_or_none()

    if user is None or not user.validate_password(password):
        return AuthLoginResult(user_id=None, success=False)

    return AuthLoginResult(
        user_id=user.id,
        named_identity=email,
        totp_token=body.get("token"),  # forwarded if the client sent one
        success=True,
    )
```

> **`user_id` vs `named_identity`.**  These are deliberately different.  `user_id`
> is the internal primary key used to mint tokens and authorise requests.
> `named_identity` is the *named identity* the user typed to log in -- an email
> address or username -- and is used only for logging and auditing (it is the
> value carried by the `AuthnLogin*` events).  Never pass `named_identity` where
> a real `user_id` is expected.  (The request *body* key the client posts is a
> separate, app-defined wire contract -- in these examples `"user_identity"`.)

The login succeeds when the result has a `user_id` and `success` is not
`False`.  Return `success=False` together with the `user_id` for a user you
recognise but will not let in (locked, not yet confirmed): it is refused like
a wrong password, with `401` and an `AuthnLoginFail` event.

If MFA is enabled for the user, `tet.security` handles the challenge
automatically -- you just need to pass through the `token` field from the
request body.

**Read the body with `json_object()` and `string_field()`.**
`request.json_body` raises on a body that is not JSON, and otherwise returns
whatever the client sent: a list, `null`, an object whose `password` is a
number.  A callback that goes on to call `body.get(...)`, to compare the value
in a query or to hash it fails with an error of its own, and the client gets a
`500` for a request that was merely malformed.  The two functions raise
`HTTPBadRequest` instead: for a body that is not a JSON object, and for a
field that is missing or not a string (`required=False` allows a missing one).
The login view answers that `HTTPBadRequest` with `400`, fires `AuthnLoginFail`
without a named identity, and commits what the callback recorded, as it does
for a wrong password.  A JSON decoding error escaping from a callback that
still reads `request.json_body` is answered the same way; any other exception
from the callback is a `500` that rolls everything back.

### 3. Provide a JWK resolver

The JWK resolver returns the secret used to sign and verify JWTs.  Keep the
key out of your code and your `.ini` files.  The simplest case is a shared
secret read from the environment at startup:

```python
import os

JWT_SIGNING_KEY = os.environ["JWT_SIGNING_KEY"]


def jwk_resolver(request):
    return JWT_SIGNING_KEY
```

For asymmetric algorithms (RS256, ES256, ...) return the appropriate key
object.

### 4. Wire it up in your Pyramid configuration

`tet.security` gets the database session from Tet's request-scoped `Session`
service, so set up `tet.sqlalchemy.simple` first:

```python
import os

from tet.config import Configurator
from tet.security.compat import Allow, Authenticated
from tet.security.config import (
    CookieAttributes,
    JWTRegisteredClaims,
)


class RootFactory:
    # The tet.security routes require the "view" permission
    __acl__ = [(Allow, Authenticated, "view")]

    def __init__(self, request):
        self.request = request


def main(global_config, **settings):
    config = Configurator(settings=settings, root_factory=RootFactory)

    # Request-scoped Session, committed or rolled back by pyramid_tm
    config.include("tet.sqlalchemy.simple")
    config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
    config.setup_sqlalchemy()

    # Include tet.security -- registers routes, views, and services
    config.include("tet.security.authentication", route_prefix="api/auth")

    # Configure token authentication
    config.set_token_authentication(
        long_term_token_model=Token,
        multi_factor_auth_method_model=MultiFactorAuthMethod,
        user_model=UserAccount,
        project_prefix="MYAPP_",
        login_callback=login_callback,
        jwk_resolver=jwk_resolver,
        # Optional -- tune these to your needs:
        jwt_token_expiration_mins=15,
        long_term_token_expiration_mins=720,
        jwt_claims=JWTRegisteredClaims(
            iss="myapp",
            aud="myapp-api",
        ),
        cookie_attributes=CookieAttributes(
            name="refresh-token",
            path="/api/auth/",
            secure=True,
            httponly=True,
            samesite="Strict",
        ),
        # Optional -- pass models to enable, or omit to disable
        totp_replay_state_model=TOTPReplayState,
        rate_limit_model=RateLimitAttempt,
        # Optional -- omit to skip the breached-password check entirely
        pwned_passwords_api_url="https://api.pwnedpasswords.com/range/",
    )

    config.scan_services("myapp.services")
    config.scan("myapp.views")
    return config.make_wsgi_app()
```

That single `config.include` registers all the auth routes and view classes.
`set_token_authentication` stores your models and callbacks on the registry
so the built-in services can find them at request time.


## What you get

After the setup above, the following routes are available (under your chosen
`route_prefix`):

| Method | Route | Description |
|--------|-------|-------------|
| POST | `/login` | Authenticate, return access + refresh tokens |
| POST | `/logout` | Revoke current refresh token |
| POST | `/token/refresh` | Exchange refresh token for new access token |
| POST | `/users/me/password` | Change password (authenticated) |
| DELETE | `/users/me/tokens/others` | Revoke all other refresh tokens |
| POST | `/mfa/app/setup` | Begin TOTP setup (returns QR code) |
| POST | `/mfa/app/verify` | Verify TOTP code to complete setup |
| GET | `/mfa/methods` | List active MFA methods |
| POST | `/mfa/app/disable` | Disable a TOTP method |

`/login` and `/token/refresh` require no authentication.  Every other route
requires a valid access token in the `Authorization: Bearer` header (the default
permission is `"view"`, which the `RootFactory` above grants to authenticated
users).  `/logout` is a special case: the route itself carries
no Pyramid permission, but its handler still requires the access token (to
identify the user) **and** the refresh-token cookie (to find the token to
revoke) -- so in practice logging out needs both.


## How the token flow works

1. **Login** -- client sends credentials to `/login`.  The login callback
   verifies them.  On success, the server creates a long-term refresh token
   (stored hashed in the database) and a short-lived JWT access token.  The
   refresh token is set as an `HttpOnly` cookie **and** returned in the JSON
   body as `refresh_token`; the access token is returned in the body as
   `access_token`.

   > **Security note:** the refresh token is returned in the body as a
   > convenience for native/mobile clients that cannot use cookies.  For browser
   > clients this means the refresh token is *not* shielded by `HttpOnly` --
   > read it from the cookie and ignore the body copy.  If you only serve
   > browsers and want strict `HttpOnly` handling, strip `refresh_token` from
   > the response in a custom view or response callback.

2. **Authenticated requests** -- the client sends the access token in the
   `Authorization: Bearer <token>` header.  The `TokenAuthenticationPolicy`
   verifies it on every request that has a `permission` set.

3. **Token refresh** -- when the access token expires, the client calls
   `/token/refresh`.  The refresh token cookie is validated against the
   database and a new access token is issued.  A cookie that is not a valid
   token (expired, revoked, garbled) is answered with `401` and a `Set-Cookie`
   that deletes it.

4. **Logout** -- `/logout` takes the refresh token, from the cookie or as
   `refresh_token` in a JSON body, deletes it from the database and clears the
   cookie.  The refresh token is the credential here: it names the session,
   and it is enough.  The access token is not needed, so a session can still
   be ended after it has expired.  Without a valid refresh token the answer is
   `401`, or `403` when the request carries a valid access token: there is a
   user, but no session to end.

5. **Password change** -- `/users/me/password` sets the new password and
   deletes the user's other refresh tokens in one step, sparing the session
   whose refresh cookie came with the request.  Without a valid refresh cookie
   nothing says which session is the caller's, so *every* refresh token of the
   user is deleted and the caller logs in again when the access token expires.
   `DELETE /users/me/tokens/others` follows the same rule.


## What a failed request commits

A login with a wrong password is exactly what an audit trail must record, and
an application usually records it in the database: a subscriber adds an audit
row, the login callback increments a failed-attempt counter.  pyramid_tm
commits when a view *returns* a response and rolls back when it *raises* one,
so the auth views **return** their error responses.  Returning commits
everything that is in the transaction, so each view takes care that the record
of the failure is all there is:

- **The view's own writes are undone first.**  Login, logout, password change,
  token revocation and disabling MFA work inside a savepoint.  When one of them
  fails -- the current password is wrong, signing the JWT raises, a subscriber
  of the success event raises -- the savepoint is rolled back, the failure
  event is fired, and only then is the error returned.  The transaction commits
  what the login callback and the failure subscribers wrote, and nothing else:
  no refresh token row, no new password, no deleted token.  The error response
  is a new response, without the tokens or the `Set-Cookie` of the attempt.
- **Success events are part of the change.**  A subscriber of
  `AuthnLoginSuccess`, `AuthnPasswordChange` and the other success events runs
  inside the savepoint.  What it writes is undone with the change, and if it
  raises, the change is undone and the request fails: nothing changes without
  its audit record.  A subscriber of a failure event that raises aborts the
  whole request with a 500.
- **A commit veto does not discard the record.**  With
  `tm.commit_veto = pyramid_tm.default_commit_veto` pyramid_tm aborts on every
  4xx and 5xx response.  The auth views mark the error responses they return
  with `X-Tm: commit`, which that veto honours, and remove the header again
  before the response is sent.
- **Write through the request's session.**  The savepoint covers what goes
  through the request's SQLAlchemy session, `autowired(Session)` in a service
  or `request.find_service(Session)` in a callback or subscriber: both are the
  same session.  A record that must survive even a 500 belongs on a connection
  of its own, which is how the rate limiter counts attempts.

The views that raise instead roll everything back, and fire no events: the
`429` of the rate limiter, `/token/refresh` with an invalid token, and the MFA
setup, verify and list views.

A request whose body cannot be read -- not JSON, not an object, a field
missing or of the wrong type -- is answered with `400` in the same two ways:
returned and recorded with the view's failure event by the views above that
return their errors, raised by the others.


## Multi-factor authentication (TOTP)

TOTP support is built in.  The flow from the client's perspective:

1. **Setup** -- `POST /mfa/app/setup` with `{"method_type": "totp"}`.  Returns
   a `secret` and a `qr_code` (base64-encoded SVG).  The user scans the QR
   code with their authenticator app.

2. **Verify** -- `POST /mfa/app/verify` with `{"token": "<6-digit code>"}`.
   If correct, the method is marked active and verified.

3. **Login with MFA** -- when a user with an active TOTP method logs in, the
   first `/login` call returns `{"mfa_required": true}`.  The client then
   re-sends the login request with the `token` field included.

4. **Disable or replace** -- `POST /mfa/app/disable` with
   `{"method_type": "totp", "password": "<the user's password>"}`.  An access
   token alone cannot remove the second factor: a stolen token would otherwise
   be enough to lock the user out or to weaken the account.  For the same
   reason `/mfa/app/setup` answers `409 Conflict` while a method is active; to
   replace an authenticator, disable the method first, then set it up again.
   Until it is verified, a setup can be repeated: each call replaces the
   pending secret.

### Replay protection

If you pass a `totp_replay_state_model` to `set_token_authentication`, a code
cannot be reused: the service keeps a single high-water-mark row per user (the
most recent TOTP time-step accepted) and rejects any code whose time-step is
less than or equal to it.

Because it is one row per user, updated in place under the method-row lock,
there is **no history to grow and nothing to clean up** -- unlike the older
used-code table.  Make it an UNLOGGED table: the state is ephemeral (safe to
lose on a crash, which at worst re-opens a single 30-second replay window) and
staying out of the WAL means TOTP logins add no write-ahead-log traffic.


## Rate limiting

Pass a `rate_limit_model` to `set_token_authentication` to enable login
rate limiting.  The defaults are 10 attempts per client address in a 5-minute
window (configurable via `login_rate_limit_max_attempts` and
`login_rate_limit_window_seconds`).

When the limit is exceeded, the login endpoint returns `429 Too Many Requests`.

### Which address an attempt counts against

The address is `request.remote_addr`: the peer of the connection, as the WSGI
server reports it.  It is never `request.client_addr`, which is the first entry
of `X-Forwarded-For` -- a header the client writes, so a new value with every
attempt would be a new bucket with every attempt.

Behind a reverse proxy the peer is the proxy, and all clients would share one
bucket: ten failed logins from anyone would lock everyone out for the window.
So tell the application where the proxy puts the client's address, in one of
two ways:

- Have the WSGI server take it from the proxy.  With waitress, set
  `trusted_proxy`, `trusted_proxy_count` and `trusted_proxy_headers`; it then
  reports the client as `REMOTE_ADDR` and drops forwarding headers that did not
  come from the proxy.
- Or pass a `client_address_callback` that reads the header your proxy sets --
  and overwrites, whatever the client sent:

  ```python
  def client_address(request):
      return request.headers.get("X-Real-Ip")


  config.set_token_authentication(
      ...,
      client_address_callback=client_address,
  )
  ```

  The application must then be reachable only through that proxy: anyone who
  can connect to it directly can write the header themselves.

Rate limit records are written on a separate connection so they survive
transaction rollbacks.  Call `TetRateLimitService.cleanup()` periodically to
prune old entries.


## Events

Every authentication action fires a Pyramid event that you can subscribe to
for logging, auditing, or side effects:

```python
import logging

from tet.security.events import AuthnLoginFail, AuthnLoginSuccess

log = logging.getLogger(__name__)


def on_login_success(event):
    log.info("Login: user=%s ip=%s", event.named_identity, event.request.remote_addr)

def on_login_fail(event):
    log.warning("Failed login: user=%s ip=%s", event.named_identity, event.request.remote_addr)

config.add_subscriber(on_login_success, AuthnLoginSuccess)
config.add_subscriber(on_login_fail, AuthnLoginFail)
```

Available events and the user-identifier field each one carries:

| Event | Fired when | Identifier field |
|-------|-----------|------------------|
| `AuthnLoginSuccess` | Successful login | `named_identity` |
| `AuthnLoginFail` | Failed login attempt | `named_identity` |
| `AuthnLogoutSuccess` | Successful logout | `user_id` |
| `AuthnLogoutFail` | Failed logout | `user_id` |
| `AuthnPasswordChange` | Password changed | `authenticated_userid` |
| `AuthnPasswordChangeFail` | Password change failed | `authenticated_userid` |
| `AuthnMfaMethodCreated` | New MFA method set up | `authenticated_userid`, `method` |
| `AuthnMfaMethodDisabled` | MFA method disabled | `authenticated_userid`, `method` |
| `AuthnMfaMethodDisableFail` | MFA method disable failed | `authenticated_userid`, `method` |
| `AuthnRefreshTokensRevoked` | Other refresh tokens revoked | `authenticated_userid` |
| `AuthnRefreshTokenRevokeFail` | Revoking other tokens failed | `authenticated_userid` |
| `AuthnCurrentRefreshTokenRevoked` | Current refresh token revoked | `authenticated_userid` |
| `AuthnCurrentRefreshTokenRevokeFail` | Current token revoke failed | `authenticated_userid` |

Every event carries the originating `request`.  Note that the user-identifier
field is **not** uniformly named: login events use `named_identity`, logout
events use `user_id`, and the others use `authenticated_userid`.
`named_identity` is the named identity (email/username) used at login; `user_id`
and `authenticated_userid` are the internal primary key.  A generic subscriber
must account for these differing field names.

`AuthzFail` and `AuthnInputValidationFail` are also defined in
`tet.security.events` but are **not** emitted by the framework -- they are
provided for applications to fire from their own authorization code.


## Password validation

`TetAuthService.change_password()` enforces:

- Minimum length of 12 characters, maximum 128
- A strength score (currently a length-based heuristic only)
- *Optionally*, a check against the
  [Have I Been Pwned](https://haveibeenpwned.com/Passwords) breached passwords
  API (via k-anonymity -- only a 5-character SHA-1 prefix is sent)

The breach check is **opt-in** and never required.  Pass
`pwned_passwords_api_url` to `set_token_authentication()` to enable it; omit it
(the default is `None`) and password changes never contact an external service.
The URL must end in `/`:

```python
config.set_token_authentication(
    ...,
    pwned_passwords_api_url="https://api.pwnedpasswords.com/range/",
)
```

If the API is unreachable, or answers with something that is not a range (the
login page of a proxy, an error body), the check **fails open**: the password
is treated as not breached, so that an HIBP outage cannot block legitimate
password changes.  The failure is logged as a warning with the kind of error
only, never the URL: the URL contains the hash prefix of the new password.

The new password is checked, and its hash prefix sent, only after the current
password was verified and the length rules passed.


## Customising the security policy

The default `TokenAuthenticationPolicy` reads the JWT from the `Authorization`
header and resolves principals as `[Everyone]` (unauthenticated) or
`[Everyone, "user:<id>", Authenticated]`.

To add custom principals (roles, groups), subclass and override
`effective_principals`:

```python
from tet.security.policy import TokenAuthenticationPolicy

class MyPolicy(TokenAuthenticationPolicy):
    def effective_principals(self, request):
        principals = super().effective_principals(request)
        user_id = self.authenticated_userid(request)
        if user_id is not None:
            # Add roles from your database, cache, etc.
            principals.extend(get_user_roles(request, user_id))
        return principals
```

Pass your custom policy to `set_token_authentication`:

```python
config.set_token_authentication(
    ...,
    security_policy=MyPolicy(),
)
```


## Services

The following services are registered and available via `request.find_service()`:

- **`TetTokenService`** -- create/validate long-term tokens, create/verify JWTs,
  delete tokens, clean up expired tokens.
- **`TetAuthService`** -- cookie management, password change/validation, user
  lookup.
- **`TetMultiFactorAuthenticationService`** -- TOTP setup, verification,
  method management, replay protection.
- **`TetRateLimitService`** -- rate limit checking and cleanup.

All are request-scoped.  In your own services (registered with
`config.scan_services()`), inject them with `autowired()`:

```python
from tet.security.tokens import TetTokenService
from tet.services import RequestScopedBaseService, autowired, service


@service()
class MyService(RequestScopedBaseService):
    token_service: TetTokenService = autowired(TetTokenService)

    def do_something(self):
        jwt = self.token_service.create_short_term_jwt(user_id=42)
        ...
```


## Settings reference

All settings are passed to `set_token_authentication()`.  The only ones that
are required have no default:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `long_term_token_model` | *(required)* | SQLAlchemy model using `TokenMixin` |
| `multi_factor_auth_method_model` | *(required)* | Model using `MultiFactorAuthenticationMethodMixin` |
| `user_model` | *(required)* | Your user model (must have `id`, `validate_password()`, `display_name`) |
| `project_prefix` | *(required)* | Prefix for long-term token strings (e.g. `"MYAPP_"`) |
| `login_callback` | *(required)* | Callable `(request) -> AuthLoginResult` |
| `jwk_resolver` | *(required)* | Callable `(request) -> str | dict` returning the JWT signing key |
| `user_id_column` | `"user_id"` | Attribute on the token model holding the user id |
| `jwt_algorithm` | `"HS256"` | JWT signing algorithm; must be one PyJWT can use here (`RS256` and the other asymmetric ones need `cryptography` installed), never `none` |
| `jwt_token_expiration_mins` | `15` | Access token lifetime in minutes |
| `long_term_token_expiration_mins` | `720` | Refresh token lifetime in minutes (12 hours); applied to both the cookie and the stored token |
| `authorization_header` | `"Authorization"` | Header name for access tokens |
| `long_term_token_header` | `"X-Long-Token"` | Header name for the long-term token (reserved) |
| `long_term_token_cookie_name` | `"refresh-token"` | Cookie name for refresh tokens |
| `jwt_claims` | `JWTRegisteredClaims()` | Default registered claims for JWTs |
| `cookie_attributes` | `None` | `CookieAttributes` for refresh token cookies; leave `name` unset, the cookie is named `long_term_token_cookie_name` |
| `security_policy` | `TokenAuthenticationPolicy()` | The Pyramid security policy |
| `totp_replay_state_model` | `None` | Model for TOTP replay protection -- one high-water-mark row per user (enables if set) |
| `rate_limit_model` | `None` | Model for rate limiting (enables if set) |
| `login_rate_limit_max_attempts` | `10` | Max login attempts per client address in window |
| `login_rate_limit_window_seconds` | `300` | Rate limit window (seconds) |
| `pwned_passwords_api_url` | `None` | HIBP range API URL (`https://`, must end in `/`); `None` disables the breach check |
| `client_address_callback` | `None` | Callable `(request) -> str | None` naming the client for the rate limit; `None` uses `request.remote_addr` |

These are checked when `set_token_authentication()` is called, and raise
`pyramid.exceptions.ConfigurationError` immediately rather than failing on the
first request: a missing required model, an empty `project_prefix`, a
non-callable `login_callback`/`jwk_resolver`/`client_address_callback`, a
non-positive expiration/rate-limit value, a `jwt_algorithm` that is `none` or
that PyJWT cannot use in this environment, a `pwned_passwords_api_url` that is
not an `https://` URL ending in `/`, and a `cookie_attributes.name` that differs
from `long_term_token_cookie_name`.

Not checked at startup, because they are only known per request: the key the
`jwk_resolver` returns (use at least 256 random bits for the `HS*` algorithms),
and the attribute names on your models.
