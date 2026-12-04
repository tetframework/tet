"""
Single source of truth for Pyramid security/authorization imports.

Pyramid 2.0 moved ``Allow``, ``Deny``, ``Everyone``, ``Authenticated``,
``ALL_PERMISSIONS``, ``DENY_ALL``, ``AllPermissionsList``, ``ACLAllowed``,
and ``ACLDenied`` from ``pyramid.security`` to ``pyramid.authorization``.

``NO_PERMISSION_REQUIRED``, ``Allowed``, and ``Denied`` remain in
``pyramid.security`` as of Pyramid 2.0.

``ACLHelper`` exists only in Pyramid 2.0 and newer, which the token
authentication needs (the ``security`` extra requires it). On older Pyramid it
is ``None``, so that :mod:`tet.security.authorization` and
:mod:`tet.security.csrf` still work there.

If ``pyramid.security`` is removed in a future Pyramid version, update
this file only.
"""

try:
    from pyramid.authorization import (
        Allow,
        Authenticated,
        Deny,
        Everyone,
        ALL_PERMISSIONS,
        DENY_ALL,
    )
except ImportError:  # Pyramid < 2.0
    from pyramid.security import (
        Allow,
        Authenticated,
        Deny,
        Everyone,
        ALL_PERMISSIONS,
        DENY_ALL,
    )

try:
    from pyramid.authorization import ACLHelper
except ImportError:  # Pyramid < 2.0 has no security policies
    ACLHelper = None

from pyramid.security import (
    Allowed,
    Denied,
    NO_PERMISSION_REQUIRED,
)

__all__ = [
    "ACLHelper",
    "ALL_PERMISSIONS",
    "Allow",
    "Allowed",
    "Authenticated",
    "DENY_ALL",
    "Denied",
    "Deny",
    "Everyone",
    "NO_PERMISSION_REQUIRED",
]
