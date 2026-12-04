=============
JSON Tutorial
=============

This tutorial covers Tet's advanced JSON handling capabilities, including safe serialization, custom adapters, and XSS prevention.

Enhanced JSON Renderer
======================

Tet provides an enhanced JSON renderer that automatically handles common Python types and provides security features.

Basic Setup
-----------

Enable Tet's JSON renderer in your application. The examples below keep
queries in services, so the ``services`` feature is included too:

.. code-block:: python

    from tet.config import application_factory


    @application_factory(included_features=["services", "renderers.json"])
    def main(config):
        config.scan_services("myapp.services")
        config.scan()

The enhanced renderer automatically handles:

- **datetime objects**: Converted to ISO format strings
- **date objects**: Converted to ISO format strings
- **UUIDs**: Converted to their canonical string form
- **SQLAlchemy result rows** (``Row``): Converted to dictionaries keyed by
  column label

ORM objects are not serialized automatically; register an adapter for each
model class (see `Model Adapters`_).

Built-in Type Support
---------------------

.. code-block:: python

    import uuid
    from datetime import date, datetime, timezone

    from tet.view import ServiceViews, view_config


    class DataViews(ServiceViews):
        @view_config(route_name="api_data", renderer="json")
        def api_data(self):
            return {
                "timestamp": datetime.now(timezone.utc),  # Automatically converted
                "birthday": date(1990, 5, 15),  # Automatically converted
                "request_id": uuid.UUID("01a24199-4bfd-7155-90c1-613770c5d4ae"),
                "message": "Hello, World!",
                "count": 42,
            }


    # Output:
    # {
    #     "timestamp": "2024-01-15T10:30:00+00:00",
    #     "birthday": "1990-05-15",
    #     "request_id": "01a24199-4bfd-7155-90c1-613770c5d4ae",
    #     "message": "Hello, World!",
    #     "count": 42
    # }

SQLAlchemy Integration
----------------------

The JSON renderer automatically handles SQLAlchemy result rows. The query
lives in a service; the view only calls it:

.. code-block:: python

    # myapp/services.py
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service


    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        def get(self, user_id):
            return self.db_session.get(UserAccount, user_id)

        def post_counts(self):
            return self.db_session.execute(
                select(
                    UserAccount.username,
                    UserAccount.email,
                    func.count(Post.id).label("post_count"),
                )
                .outerjoin(Post)
                .group_by(UserAccount.id)
            ).all()


    # myapp/views.py
    from tet.services import autowired
    from tet.view import ServiceViews, view_config


    class UserAccountStatsViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="user_stats", renderer="json")
        def user_stats(self):
            # Result rows are automatically converted to a list of dicts
            return {"user_stats": self.users.post_counts()}

Custom JSON Adapters
====================

Create custom adapters for your own types.

Simple Type Adapters
--------------------

``uuid.UUID`` is handled out of the box; ``Decimal`` is not:

.. code-block:: python

    from decimal import Decimal

    from tet.config import application_factory


    def decimal_adapter(obj, request):
        """Convert Decimal to string to avoid precision loss."""
        return str(obj)


    @application_factory(included_features=["services", "renderers.json"])
    def main(config):
        # Add custom adapters
        config.add_json_adapter(for_=Decimal, adapter=decimal_adapter)
        config.scan_services("myapp.services")
        config.scan()

Model Adapters
--------------

Create adapters for your SQLAlchemy models:

.. code-block:: python

    # myapp/models.py
    from datetime import datetime, timezone

    from sqlalchemy import DateTime, MetaData, String, Text
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


    class UserAccount(Base):
        __tablename__ = "user_account"

        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(50), unique=True)
        email: Mapped[str] = mapped_column(String(100))
        password_hash: Mapped[str] = mapped_column(String(128))  # Sensitive data
        bio: Mapped[str] = mapped_column(Text, default="")
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
        )
        is_active: Mapped[bool] = mapped_column(default=True)
        is_public: Mapped[bool] = mapped_column(default=False)

        posts: Mapped[list["Post"]] = relationship(back_populates="author")


    def user_account_adapter(user, request):
        """Safe user serialization - excludes sensitive data."""
        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "created_at": user.created_at,  # Automatically converted by Tet
            "is_active": user.is_active,
            # Note: password_hash is deliberately excluded
        }


    # Register the adapter
    config.add_json_adapter(for_=UserAccount, adapter=user_account_adapter)

Context-Aware Adapters
----------------------

Adapters receive the request object, allowing for context-aware serialization:

.. code-block:: python

    def user_account_context_adapter(user, request):
        """Context-aware user serialization."""
        base_data = {"id": user.id, "username": user.username, "is_active": user.is_active}

        # Include email only for authenticated users
        if request.authenticated_userid:
            base_data["email"] = user.email

        # Include admin data for admin users
        if "group:admin" in request.effective_principals:
            base_data.update(
                {
                    "created_at": user.created_at,
                    "last_login": user.last_login,
                    "login_count": user.login_count,
                }
            )

        return base_data

Multiple JSON Renderers
=======================

You can register multiple JSON renderers for different purposes.

Specialized Renderers
---------------------

``construct_default_renderer()`` creates a renderer with Tet's built-in
adapters (datetimes, UUIDs, result rows); a plain ``pyramid.renderers.JSON``
has none of them:

.. code-block:: python

    from tet.config import application_factory
    from tet.renderers.json import construct_default_renderer


    def user_account_public_adapter(user, request):
        """Only the fields that are safe to publish."""
        return {"id": user.id, "username": user.username}


    @application_factory(included_features=["services", "renderers.json"])
    def main(config):
        # Create specialized renderers

        # Pretty-printed JSON for debugging
        debug_renderer = construct_default_renderer(indent=2, sort_keys=True)
        config.add_json_renderer(renderer=debug_renderer, name="debug_json")

        # Compact JSON for APIs
        api_renderer = construct_default_renderer(separators=(",", ":"))
        api_renderer.add_adapter(UserAccount, user_account_adapter)
        config.add_json_renderer(renderer=api_renderer, name="api_json")

        # Public API renderer with limited data
        public_renderer = construct_default_renderer()
        public_renderer.add_adapter(UserAccount, user_account_public_adapter)
        config.add_json_renderer(renderer=public_renderer, name="public_json")

        config.scan_services("myapp.services")
        config.scan()

Using Different Renderers
-------------------------

Add the listing queries to ``UserAccountService``, and pick the renderer per
view:

.. code-block:: python

    # myapp/services.py
    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        # ... get() and post_counts() as above ...

        def list_all(self):
            return self.db_session.scalars(select(UserAccount)).all()

        def list_public(self):
            return self.db_session.scalars(
                select(UserAccount).where(UserAccount.is_public)
            ).all()


    # myapp/views.py
    class UserAccountApiViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="debug_data", renderer="debug_json")
        def debug_view(self):
            return {"complex_data": get_complex_debug_data()}

        @view_config(route_name="api_data", renderer="api_json")
        def api_view(self):
            return {"users": self.users.list_all()}

        @view_config(route_name="public_api", renderer="public_json")
        def public_api_view(self):
            return {"users": self.users.list_public()}

Safe JavaScript Serialization
=============================

Tet provides utilities to safely embed JSON in HTML pages, preventing XSS attacks.

The XSS Problem
---------------

Standard JSON serialization can be dangerous when embedded in HTML:

.. code-block:: python

    import json

    # Dangerous user input
    user_input = {"message": "</script><script>alert('XSS')</script>"}

    # Standard JSON - UNSAFE
    json_string = json.dumps(user_input)
    # {"message": "</script><script>alert('XSS')</script>"}

When embedded in HTML:

.. code-block:: text

    <!-- DANGEROUS - DON'T DO THIS -->
    <script>
        var data = {"message": "</script><script>alert('XSS')</script>"};
    </script>
    <!-- The XSS payload executes! -->

Safe Serialization Solution
---------------------------

Use Tet's ``js_safe_dumps`` function:

.. code-block:: python

    from tet.util.json import js_safe_dumps

    # Safe serialization
    safe_json = js_safe_dumps(user_input)
    # {"message": "\\u003c/script\\u003e\\u003cscript\\u003ealert('XSS')\\u003c/script\\u003e"}


    class UserPageViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="user_page", renderer="myapp:templates/user_page.tk")
        def user_page(self):
            user = self.users.get(int(self.request.matchdict["id"]))
            user_data = {
                "name": user.username,
                "bio": user.bio,  # Could contain dangerous content
            }

            # Safe for HTML embedding
            safe_user_json = js_safe_dumps(user_data)

            return {"user_json": safe_user_json}

Template Integration
--------------------

In your Tonnikala template:

.. code-block:: html

    <!DOCTYPE html>
    <html>
    <head>
        <title>User Profile</title>
    </head>
    <body>
        <div id="user-profile"></div>

        <script>
            // Safe JSON embedding - no XSS risk
            var userData = $literal(user_json);

            // Use the data safely
            document.getElementById('user-profile').innerHTML =
                '<h1>' + escapeHtml(userData.name) + '</h1>' +
                '<p>' + escapeHtml(userData.bio) + '</p>';

            function escapeHtml(text) {
                var div = document.createElement('div');
                div.textContent = text;
                return div.innerHTML;
            }
        </script>
    </body>
    </html>

Advanced JSON Handling
======================

Complex serialization scenarios and patterns.

Nested Object Serialization
---------------------------

Handle complex nested objects:

.. code-block:: python

    # myapp/models.py
    from sqlalchemy import ForeignKey


    class Post(Base):
        __tablename__ = "post"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(200))
        content: Mapped[str] = mapped_column(Text)
        author_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
        )

        # Relationships
        author: Mapped["UserAccount"] = relationship(back_populates="posts")
        comments: Mapped[list["Comment"]] = relationship(back_populates="post")


    class Comment(Base):
        __tablename__ = "comment"

        id: Mapped[int] = mapped_column(primary_key=True)
        content: Mapped[str] = mapped_column(Text)
        post_id: Mapped[int] = mapped_column(ForeignKey("post.id"))
        author_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
        )

        post: Mapped[Post] = relationship(back_populates="comments")
        author: Mapped["UserAccount"] = relationship()


    def post_adapter(post, request):
        """Serialize blog post with nested objects."""
        return {
            "id": post.id,
            "title": post.title,
            "content": post.content,
            "created_at": post.created_at,
            "author": {"id": post.author.id, "username": post.author.username},
            "comment_count": len(post.comments),
            "comments": [
                {
                    "id": comment.id,
                    "content": comment.content,
                    "author": comment.author.username,
                    "created_at": comment.created_at,
                }
                for comment in post.comments[:5]  # Limit to recent comments
            ],
        }

Pagination-Aware JSON
---------------------

Handle paginated results. The service runs the count and the page query;
the view only reads the page parameters:

.. code-block:: python

    # myapp/services.py
    @service()
    class PostService(RequestScopedBaseService):
        db_session = autowired(Session)

        def page(self, page, per_page):
            statement = select(Post).order_by(Post.created_at.desc())
            total = self.db_session.scalar(
                select(func.count()).select_from(statement.subquery())
            )
            items = self.db_session.scalars(
                statement.offset((page - 1) * per_page).limit(per_page)
            ).all()

            return {
                "items": items,  # Serialized by the Post adapter
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "pages": (total + per_page - 1) // per_page,
                    "has_next": page * per_page < total,
                    "has_prev": page > 1,
                },
            }


    # myapp/views.py
    class PostApiViews(ServiceViews):
        posts = autowired(PostService)

        @view_config(route_name="post_list", renderer="json")
        def list_posts(self):
            page = int(self.request.params.get("page", 1))
            per_page = int(self.request.params.get("per_page", 20))
            return self.posts.page(page, per_page)

Error Response JSON
-------------------

Standardize error responses. Services raise ``APIError``; one exception
view turns it into the same JSON shape everywhere:

.. code-block:: python

    from datetime import datetime, timezone

    from tet.view import ServiceViews, exception_view_config


    class APIError(Exception):
        def __init__(self, message, code=None, details=None, status=400):
            self.message = message
            self.code = code
            self.details = details or {}
            self.status = status


    class APIErrorViews(ServiceViews):
        @exception_view_config(APIError, renderer="json")
        def api_error(self):
            """Serialize API errors consistently."""
            error = self.request.exception
            self.request.response.status_int = error.status
            return {
                "error": {
                    "message": error.message,
                    "code": error.code,
                    "details": error.details,
                    "timestamp": datetime.now(timezone.utc),
                }
            }


    # myapp/services.py
    @service()
    class PostService(RequestScopedBaseService):
        db_session = autowired(Session)

        # ... page() as above ...

        def rename(self, post_id, title):
            post = self.db_session.get(Post, post_id)
            if post is None:
                raise APIError("Post not found", code="NOT_FOUND", status=404)
            if not title:
                raise APIError(
                    message="Validation failed",
                    code="VALIDATION_ERROR",
                    details={"field_errors": {"title": "required"}},
                )
            post.title = title
            return post

Performance Optimization
========================

Optimize JSON serialization for performance.

Lazy Loading with JSON
----------------------

.. code-block:: python

    from sqlalchemy.orm import load_only


    # myapp/services.py
    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        # ... other methods as above ...

        def list_light(self):
            """Optimized user listing - only load needed fields."""
            return self.db_session.scalars(
                select(UserAccount).options(
                    load_only(
                        UserAccount.id,
                        UserAccount.username,
                        UserAccount.email,
                        UserAccount.created_at,
                    )
                )
            ).all()


    # myapp/views.py
    class UserAccountListViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="users_api", renderer="json")
        def users_api_light(self):
            return {"users": self.users.list_light()}

Caching JSON Responses
----------------------

.. code-block:: python

    import json
    from functools import lru_cache

    from pyramid.response import Response
    from tet.view import ServiceViews, view_config


    @lru_cache(maxsize=100)
    def get_cached_stats():
        """Cache expensive statistics calculation."""
        # Expensive computation
        return calculate_complex_stats()


    class StatsViews(ServiceViews):
        @view_config(route_name="stats_api")
        def stats_api(self):
            """Cached JSON response."""
            stats = get_cached_stats()

            # Manual JSON response with caching headers
            response = Response(body=json.dumps(stats), content_type="application/json")
            response.cache_control.max_age = 300  # 5 minutes
            return response

JSON Schema Validation
======================

Validate JSON input using schemas.

Input Validation
----------------

.. code-block:: python

    import jsonschema
    from pyramid.httpexceptions import HTTPBadRequest

    USER_CREATE_SCHEMA = {
        "type": "object",
        "properties": {
            "username": {
                "type": "string",
                "minLength": 3,
                "maxLength": 50,
                "pattern": "^[a-zA-Z0-9_]+$",
            },
            "email": {"type": "string", "format": "email"},
        },
        "required": ["username", "email"],
        "additionalProperties": False,
    }


    def validate_json_input(data, schema):
        """Validate JSON data against schema."""
        try:
            jsonschema.validate(data, schema)
        except jsonschema.ValidationError as e:
            raise HTTPBadRequest(
                json_body={
                    "error": "Validation failed",
                    "details": e.message,
                    "path": list(e.absolute_path),
                }
            )


    # myapp/services.py
    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        # ... other methods as above ...

        def create(self, username, email):
            user = UserAccount(username=username, email=email)
            self.db_session.add(user)
            self.db_session.flush()  # Assigns user.id
            return user


    # myapp/views.py
    class UserAccountCreateViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="create_user", request_method="POST", renderer="json")
        def create_user(self):
            # Validate input
            validate_json_input(self.request.json_body, USER_CREATE_SCHEMA)

            # Create user with validated data
            user_data = self.request.json_body
            user = self.users.create(
                username=user_data["username"],
                email=user_data["email"],
            )

            return {"user": user}

Testing JSON APIs
=================

Test your JSON endpoints thoroughly.

Basic JSON Testing
------------------

.. code-block:: python

    def test_user_api(app):
        # Test successful response
        response = app.get("/api/users/1")
        assert response.status_code == 200
        assert response.content_type == "application/json"

        data = response.json
        assert "id" in data
        assert "username" in data
        assert "password_hash" not in data  # Sensitive data excluded


    def test_json_input_validation(app):
        # Test invalid JSON input
        invalid_data = {"username": "x"}  # Too short

        response = app.post_json("/api/users", invalid_data, expect_errors=True)
        assert response.status_code == 400

        error_data = response.json
        assert "error" in error_data

Custom JSON Assertions
----------------------

.. code-block:: python

    def assert_json_structure(data, expected_keys):
        """Assert JSON has expected structure."""
        assert isinstance(data, dict)
        for key in expected_keys:
            assert key in data, f"Missing key: {key}"


    def assert_iso_datetime(datetime_string):
        """Assert string is valid ISO datetime."""
        from datetime import datetime

        try:
            datetime.fromisoformat(datetime_string.replace("Z", "+00:00"))
        except ValueError:
            raise AssertionError(f"Invalid ISO datetime: {datetime_string}")


    def test_user_json_structure(app):
        response = app.get("/api/users/1")
        user_data = response.json

        assert_json_structure(user_data, ["id", "username", "email", "created_at"])
        assert_iso_datetime(user_data["created_at"])

Best Practices
==============

**Security First**

- Always use ``js_safe_dumps`` when embedding JSON in HTML
- Never include sensitive data in JSON responses
- Validate all JSON input with schemas

**Performance**

- Use lazy loading for database queries
- Cache expensive JSON responses
- Only load and serialize needed fields

**Consistency**

- Keep queries and writes in services; views only call them
- Use adapters for consistent object serialization
- Standardize error response formats
- Use ISO format for dates and times

**Testing**

- Test JSON structure and content
- Test both success and error responses
- Validate security aspects (no sensitive data leakage)

**Documentation**

- Document JSON API schemas
- Provide example requests and responses
- Document custom adapters and their behavior
