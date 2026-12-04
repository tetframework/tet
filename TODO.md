# TODO

## Upstream

- Pyramid imports `pkg_resources`, which setuptools 82 removed. Pyramid 2.1
  requires `setuptools<82` itself; older Pyramid releases don't, so an app on
  Pyramid < 2.1 must pin `setuptools<82`. Tet allows `pyramid>=1.9`.

## Security

### TOTP replay protection — DONE
- ~~Add an UNLOGGED PostgreSQL table to track used TOTP time steps per user~~
- Implemented as one high-water-mark row per user (`TOTPReplayStateMixin`,
  `totp_replay_state_model`): a code whose time step is not newer than the
  last accepted one is rejected. No growth, no cleanup job.

### Rate limiting — DONE
- ~~Login endpoint has no rate limiting~~
- Implemented via `RateLimitAttemptMixin` (UNLOGGED table) + `TetRateLimitService`
- Login endpoint rate-limited by client IP (configurable max attempts / window)
- Rate limit records use a separate DB connection to survive transaction rollback
- Extend to refresh, MFA, and password change endpoints as needed

### Token cleanup — DONE
- ~~No mechanism to purge expired long-term tokens~~
- `TetTokenService.cleanup_expired_tokens()` available — call from a cron job or admin endpoint

### Pyramid 2.0 compatibility — DONE
- ~~`NO_PERMISSION_REQUIRED` still imported from `pyramid.security`~~
- Now uses try/except compatibility import (pyramid.authorization → pyramid.security fallback)
- CI tests only the locked Pyramid (2.1); add a job for the oldest supported
  Pyramid

### TOTP secret encryption at rest
- TOTP secrets are stored as plaintext in the `data` JSONB column
- Consider encrypting with an application-level key before storing

### Future rate limiting
- Rate limit token refresh, MFA verify, and password change endpoints
- Per-account rate limiting (in addition to per-IP)

## Input validation
- `create_long_term_token()` — validate `user_id` is not None
- `retrieve_and_validate_token()` — validate token format before DB lookup
- `create_short_term_jwt()` — validate user_id is JSON-serializable

## Architecture

### TOTP verification in PL/pgSQL (future)
- Move TOTP verification into a PL/pgSQL function for fully atomic
  verify + replay check + insert (requires `pgcrypto` for HMAC-SHA1)
- Current approach (Python verify + FOR UPDATE + insert) is safe but
  requires a round trip per step

### Test infrastructure — DONE
- Tests use the PostgreSQL database at `TET_TEST_DB_URL`; CI runs a
  digest-pinned `postgres:18` service

## Documentation
- Document why `require_csrf=False` on all auth endpoints (stateless Bearer token auth)
- Document the security model: token lifecycle, MFA flow, cookie handling
- API endpoint documentation (beyond the existing `docs/authentication_apis.md`)
