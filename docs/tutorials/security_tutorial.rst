=================
Security Tutorial
=================

This tutorial covers implementing security features in Tet applications, including CSRF protection, authorization policies, and safe data handling.

CSRF Protection Setup
=====================

Cross-Site Request Forgery (CSRF) protection is essential for web applications. Tet makes it easy to implement.

Basic CSRF Protection
---------------------

Enable CSRF protection in your application:

.. code-block:: python

    from tet.config import application_factory


    @application_factory(included_features=["services", "security.csrf"])
    def main(config):
        # CSRF is now required for all state-changing requests
        config.scan_services("myapp.services")
        config.scan()

This automatically sets ``require_csrf=True`` for all views that modify state.

Working with CSRF Tokens
------------------------

**In HTML Forms**

.. code-block:: html

    <form method="post" action="/submit">
        <input type="hidden" name="csrf_token"
               value="$request.session.get_csrf_token()">
        <input type="text" name="data" placeholder="Enter data">
        <input type="submit" value="Submit">
    </form>

**In AJAX Requests**

.. code-block:: javascript

    // Set CSRF token in meta tag (in your template)
    // <meta name="csrf-token" content="$request.session.get_csrf_token()">

    function setupCSRF() {
        var token = document.querySelector('meta[name="csrf-token"]').getAttribute('content');

        // jQuery setup
        $.ajaxSetup({
            beforeSend: function(xhr, settings) {
                if (!/^(GET|HEAD|OPTIONS|TRACE)$/i.test(settings.type) && !this.crossDomain) {
                    xhr.setRequestHeader("X-CSRF-Token", token);
                }
            }
        });

        // Or with fetch API
        fetch('/api/data', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRF-Token': token
            },
            body: JSON.stringify(data)
        });
    }

**Manual CSRF Validation**

To handle a failed check yourself, turn off the automatic check for that view
with ``require_csrf=False`` and call ``check_csrf_token``:

.. code-block:: python

    from pyramid.csrf import check_csrf_token
    from pyramid.httpexceptions import HTTPForbidden
    from tet.view import ServiceViews, view_config


    class SecureViews(ServiceViews):
        @view_config(
            route_name="secure", request_method="POST", renderer="json", require_csrf=False
        )
        def secure(self):
            try:
                check_csrf_token(self.request)
            except HTTPForbidden:
                return {"error": "CSRF token missing or invalid"}

            # Process the request
            return {"status": "success"}

Authorization System
====================

Tet provides an enhanced authorization system that gives policies access to the request object.

Creating an Authorization Policy
--------------------------------

.. code-block:: python

    from tet.security.authorization import INewAuthorizationPolicy
    from zope.interface import implementer


    @implementer(INewAuthorizationPolicy)
    class MyAuthorizationPolicy:
        def permits(self, request, context, principals, permission):
            """Check if any principal has the given permission."""

            # Access request data for authorization decisions
            if permission == "admin":
                return "group:admin" in principals

            if permission == "edit":
                # Context-specific authorization
                if hasattr(context, "owner_id"):
                    return (
                        f"user:{context.owner_id}" in principals
                        or "group:admin" in principals
                    )

            if permission == "view":
                # Public content
                if hasattr(context, "is_public") and context.is_public:
                    return True
                # Private content requires authentication
                return request.authenticated_userid is not None

            return False

        def principals_allowed_by_permission(self, request, context, permission):
            """Return principals allowed for a permission."""
            allowed = set()

            if permission == "admin":
                allowed.add("group:admin")
            elif permission == "edit":
                if hasattr(context, "owner_id"):
                    allowed.add(f"user:{context.owner_id}")
                allowed.add("group:admin")
            elif permission == "view":
                if hasattr(context, "is_public") and context.is_public:
                    allowed.add("system.Everyone")
                else:
                    allowed.add("system.Authenticated")

            return allowed

Registering the Authorization Policy
------------------------------------

.. code-block:: python

    from tet.config import application_factory


    @application_factory(
        included_features=["services", "security.csrf", "security.authorization"]
    )
    def main(config):
        # Register your policy
        config.set_authorization_policy(MyAuthorizationPolicy())

        # Also set up authentication
        # (using your preferred authentication policy)

        config.scan_services("myapp.services")
        config.scan()

Using Authorization in Views
----------------------------

The policy checks permissions against the view's *context*. For a
per-post permission such as ``edit``, the context must be the post itself,
so the route uses a ``SQLARootFactory`` that loads it (the pattern needs
``*traverse``). The ``Post`` model is defined in `Creating Protected
Resources`_; register a JSON adapter for it as in the JSON tutorial.

.. code-block:: python

    # myapp/resources.py
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.sqlalchemy.factory import SQLARootFactory


    class PostFactory(SQLARootFactory):
        def supplier(self, item):
            try:
                post_id = int(item)
            except ValueError:
                raise KeyError(item) from None
            session = self.request.find_service(Session)
            return session.scalars(select(Post).where(Post.id == post_id)).one()


    # in main(): a missing or malformed id is a 404
    config.add_route("post", "/post/*traverse", factory=PostFactory)


    # myapp/services.py
    from tet.services import RequestScopedBaseService, autowired, service


    @service()
    class PostService(RequestScopedBaseService):
        db_session = autowired(Session)

        def update(self, post, title):
            post.title = title
            return post


    # myapp/views.py
    from pyramid.httpexceptions import HTTPForbidden
    from tet.view import ServiceViews, view_config


    class PostViews(ServiceViews):
        posts = autowired(PostService)

        @view_config(
            route_name="post",
            context=Post,
            request_method="PUT",
            renderer="json",
            permission="edit",
        )
        def edit_post(self):
            """This view requires 'edit' permission on the post."""
            # Permission is already checked by the view decorator
            post = self.posts.update(
                self.context, self.request.json_body.get("title", self.context.title)
            )
            return {"status": "updated", "post": post}

        @view_config(route_name="post", context=Post, request_method="GET", renderer="json")
        def view_post(self):
            """Manual permission checking."""
            if not self.request.has_permission("view", self.context):
                raise HTTPForbidden("You don't have permission to view this post")

            return {"post": self.context}

Authentication Integration
==========================

Combine Tet's authorization with authentication systems.

Using pyramid_jwt
-----------------

The user lookup lives in a service over the ``UserAccount`` model (table
``user_account``, with ``is_active`` and ``is_admin`` columns). The callback
that ``pyramid_jwt`` requires stays a function and only delegates to the
service. The signing key comes from the environment, never from the code:

.. code-block:: python

    # myapp/services.py
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service


    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        def get(self, user_id):
            return self.db_session.get(UserAccount, user_id)

        def principals(self, user_id):
            user = self.get(user_id)
            if user is None or not user.is_active:
                return None
            principals = [f"user:{user.id}"]
            if user.is_admin:
                principals.append("group:admin")
            return principals


    # myapp/__init__.py
    import os

    from tet.config import application_factory


    @application_factory(included_features=["services", "security.authorization"])
    def main(config):
        # JWT Authentication
        config.include("pyramid_jwt")
        config.set_jwt_authentication_policy(
            os.environ["JWT_SECRET"], auth_type="Bearer", callback=get_user_from_jwt
        )

        # Tet Authorization
        config.set_authorization_policy(MyAuthorizationPolicy())

        config.scan_services("myapp.services")
        config.scan()


    def get_user_from_jwt(userid, request):
        """Get user principals from JWT payload."""
        return request.find_service(UserAccountService).principals(int(userid))

Creating Protected Resources
----------------------------

The ``Post`` model carries its own access control list:

.. code-block:: python

    # myapp/models.py
    from pyramid.authorization import ALL_PERMISSIONS, Allow, Deny, Everyone
    from sqlalchemy import ForeignKey, MetaData, String, Text
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


    class Post(Base):
        __tablename__ = "post"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(200))
        content: Mapped[str] = mapped_column(Text)
        owner_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
        is_public: Mapped[bool] = mapped_column(default=False)

        def __acl__(self):
            """Access Control List for this resource."""
            return [
                (Allow, f"user:{self.owner_id}", "edit"),
                (Allow, f"user:{self.owner_id}", "delete"),
                (Allow, "group:admin", ALL_PERMISSIONS),
                (Allow, Everyone, "view") if self.is_public else (Deny, Everyone, "view"),
            ]

Safe Data Handling
==================

Tet provides utilities for safely handling user data and preventing common security vulnerabilities.

Safe JSON Serialization
-----------------------

Prevent XSS attacks when embedding JSON in HTML:

.. code-block:: python

    from tet.services import autowired
    from tet.util.json import js_safe_dumps
    from tet.view import ServiceViews, view_config


    class UserProfileViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="user_profile", renderer="myapp:templates/user_profile.tk")
        def user_profile_page(self):
            user = self.users.get(int(self.request.authenticated_userid))
            user_data = {
                "name": user.username,
                "bio": user.bio,  # Could contain HTML
                "preferences": user.preferences,
            }

            # Safe for embedding in HTML/JavaScript
            safe_json = js_safe_dumps(user_data)

            return {"user_json": safe_json}

In your template:

.. code-block:: html

    <script>
        // This is safe from XSS attacks
        var userData = $literal(user_json);

        // Use the data safely
        document.getElementById('user-name').textContent = userData.name;
    </script>

Input Validation and Sanitization
---------------------------------

.. code-block:: python

    import re
    from html import escape

    from pyramid.httpexceptions import HTTPForbidden
    from tet.view import ServiceViews, view_config


    def sanitize_user_input(data):
        """Sanitize user input data."""
        sanitized = {}

        for key, value in data.items():
            if isinstance(value, str):
                # Remove potentially dangerous characters
                value = re.sub(r'[<>"\']', "", value)
                # Escape HTML entities
                value = escape(value)
                # Limit length
                value = value[:1000]

            sanitized[key] = value

        return sanitized


    # myapp/services.py
    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        # ... get() and principals() as above ...

        def update_profile(self, user_id, data):
            user = self.get(user_id)
            user.bio = data.get("bio", user.bio)
            user.website = data.get("website", user.website)
            return user


    # myapp/views.py
    class ProfileViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="update_profile", request_method="POST", renderer="json")
        def update_profile(self):
            # Users update only their own profile, so authentication is enough
            user_id = self.request.authenticated_userid
            if user_id is None:
                raise HTTPForbidden()

            # Sanitize input data
            clean_data = sanitize_user_input(self.request.json_body)

            # Update user profile with clean data
            self.users.update_profile(int(user_id), clean_data)

            return {"status": "updated"}

Session Security
================

Configure secure session settings for production.

Session Configuration
---------------------

The session secret comes from the environment, never from the code or an
``.ini`` file:

.. code-block:: python

    import os

    from pyramid.session import SignedCookieSessionFactory
    from tet.config import application_factory


    @application_factory(included_features=["services", "security.csrf"])
    def main(config):
        # Production session settings
        config.set_session_factory(
            SignedCookieSessionFactory(
                os.environ["SESSION_SECRET"],
                secure=True,  # HTTPS only
                httponly=True,  # No JavaScript access
                samesite="Strict",  # CSRF protection
                timeout=3600,  # 1 hour of inactivity
                max_age=86400,  # 24 hours
            )
        )

        config.scan_services("myapp.services")
        config.scan()

Rate Limiting
=============

Implement rate limiting for API endpoints.

Simple Rate Limiting
--------------------

.. code-block:: python

    from functools import wraps
    from time import time

    from pyramid.httpexceptions import HTTPTooManyRequests
    from tet.view import ServiceViews, view_config

    # Simple in-memory rate limiter (use Redis in production)
    request_counts = {}


    def rate_limit(max_requests=10, window=60):
        """Rate limiting decorator for view methods."""

        def decorator(method):
            @wraps(method)
            def wrapper(self):
                client_ip = self.request.environ.get("REMOTE_ADDR")
                current_time = time()

                # Clean old entries
                cutoff = current_time - window
                request_counts[client_ip] = [
                    timestamp
                    for timestamp in request_counts.get(client_ip, [])
                    if timestamp > cutoff
                ]

                # Check rate limit
                if len(request_counts[client_ip]) >= max_requests:
                    raise HTTPTooManyRequests("Rate limit exceeded")

                # Record this request
                request_counts[client_ip].append(current_time)

                return method(self)

            return wrapper

        return decorator


    class ApiViews(ServiceViews):
        @view_config(route_name="api_endpoint", renderer="json")
        @rate_limit(max_requests=5, window=60)  # 5 requests per minute
        def api_endpoint(self):
            return {"data": "sensitive_information"}

Security Headers
================

Add security headers to your responses.

Security Headers Middleware
---------------------------

.. code-block:: python

    from tet.config import application_factory


    def security_headers_tween_factory(handler, registry):
        """Add security headers to all responses."""

        def security_headers_tween(request):
            response = handler(request)

            # Security headers
            response.headers.update(
                {
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "X-XSS-Protection": "1; mode=block",
                    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
                    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'",
                    "Referrer-Policy": "strict-origin-when-cross-origin",
                }
            )

            return response

        return security_headers_tween


    @application_factory(included_features=["services"])
    def main(config):
        # Add security headers tween
        config.add_tween(
            "myapp.security_headers_tween_factory", under="pyramid_tm.tm_tween_factory"
        )
        config.scan_services("myapp.services")
        config.scan()

Testing Security Features
=========================

Test your security implementations.

Testing CSRF Protection
-----------------------

.. code-block:: python

    def test_csrf_protection(app):
        # GET request should work
        response = app.get("/form")
        assert response.status_code == 200

        # POST without CSRF token should fail
        response = app.post("/submit", {"data": "test"}, expect_errors=True)
        assert response.status_code == 403

        # POST with CSRF token should work
        # (Extract token from form or session)

Testing Authorization
---------------------

.. code-block:: python

    def test_authorization_policy():
        from unittest.mock import Mock

        from myapp.security import MyAuthorizationPolicy
        from pyramid.testing import DummyRequest

        policy = MyAuthorizationPolicy()
        request = DummyRequest()

        # Test admin permission
        assert policy.permits(request, None, ["group:admin"], "admin")
        assert not policy.permits(request, None, ["user:123"], "admin")

        # Test context-specific permission
        context = Mock(owner_id=123, is_public=False)
        assert policy.permits(request, context, ["user:123"], "edit")
        assert not policy.permits(request, context, ["user:456"], "edit")

Security Checklist
==================

Use this checklist to ensure your Tet application is secure:

**Authentication & Authorization**

- [ ] Implement proper authentication system
- [ ] Use Tet's enhanced authorization policies
- [ ] Validate permissions on all protected resources
- [ ] Use strong session configuration
- [ ] Read session secrets and signing keys from the environment

**CSRF Protection**

- [ ] Enable CSRF protection with ``tet.security.csrf``
- [ ] Include CSRF tokens in all forms
- [ ] Configure CSRF headers for AJAX requests
- [ ] Test CSRF protection thoroughly

**Data Security**

- [ ] Use ``js_safe_dumps`` for JSON embedding
- [ ] Sanitize and validate all user inputs
- [ ] Escape HTML output appropriately
- [ ] Use parameterized database queries

**Network Security**

- [ ] Use HTTPS in production
- [ ] Configure security headers
- [ ] Implement rate limiting for APIs
- [ ] Use secure session cookies

**Error Handling**

- [ ] Don't leak sensitive information in error messages
- [ ] Log security events appropriately
- [ ] Use proper HTTP status codes
- [ ] Handle edge cases securely

Remember: Security is an ongoing process, not a one-time setup. Regularly review and update your security measures!
