=================
Database Tutorial
=================

This tutorial covers using Tet's enhanced SQLAlchemy integration, including root factories, session management, and database best practices.

The examples build a small blog in a ``myapp`` package: ``models.py`` holds the
tables, ``services.py`` the business logic, ``views.py`` the thin views that call
the services, and ``root.py`` the traversal root factories.

Database Setup
==============

Setting up SQLAlchemy with Tet's enhancements.

Add Tet with its ``sqlalchemy`` extra (the transaction packages that
``tet.sqlalchemy.simple`` uses), the PostgreSQL driver and Tonnikala (the
``ALL_FEATURES`` set used below includes its renderer). Point ``DATABASE_URL`` at
an existing PostgreSQL database, and generate a key for signing the session
cookie, which holds the CSRF token::

    uv add "tet[sqlalchemy]" tonnikala "psycopg[binary]"
    export DATABASE_URL=postgresql+psycopg://localhost/tutorial
    export SESSION_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(32))')"

Basic Configuration
-------------------

Create your database models. Table names are singular, named for what one row
is; ``user`` is a reserved word in PostgreSQL, hence ``user_account``.
``UserPasswordMixin`` adds a ``password`` property that hashes on assignment.

.. code-block:: python

    # myapp/models.py
    from datetime import datetime, timezone
    from typing import List, Optional

    from sqlalchemy import Column, DateTime, ForeignKey, MetaData, String, Table, Text
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
    from tet.sqlalchemy.password import UserPasswordMixin
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


    def utc_now():
        return datetime.now(timezone.utc)


    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


    post_tag = Table(
        "post_tag",
        Base.metadata,
        Column("post_id", ForeignKey("post.id"), primary_key=True),
        Column("tag_id", ForeignKey("tag.id"), primary_key=True),
    )


    class UserAccount(UserPasswordMixin, Base):
        __tablename__ = "user_account"

        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(50), unique=True)
        email: Mapped[str] = mapped_column(String(100), unique=True)
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=utc_now
        )
        is_active: Mapped[bool] = mapped_column(default=True)

        # Relationships
        posts: Mapped[List["Post"]] = relationship(back_populates="author")

        def __json__(self, request):
            """JSON serialization for Tet's renderer."""
            return {
                "id": self.id,
                "username": self.username,
                "email": self.email,
                "created_at": self.created_at,
                "is_active": self.is_active,
            }


    class Post(Base):
        __tablename__ = "post"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(200))
        slug: Mapped[str] = mapped_column(String(200), unique=True)
        content: Mapped[Optional[str]] = mapped_column(Text)
        author_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=utc_now
        )
        is_published: Mapped[bool] = mapped_column(default=False)

        # Relationships
        author: Mapped[UserAccount] = relationship(back_populates="posts")
        comments: Mapped[List["Comment"]] = relationship(back_populates="post")
        tags: Mapped[List["Tag"]] = relationship(secondary=post_tag)

        def __json__(self, request):
            return {
                "id": self.id,
                "title": self.title,
                "slug": self.slug,
                "content": self.content,
                "author_id": self.author_id,
                "created_at": self.created_at,
                "is_published": self.is_published,
            }


    class Comment(Base):
        __tablename__ = "comment"

        id: Mapped[int] = mapped_column(primary_key=True)
        post_id: Mapped[int] = mapped_column(ForeignKey("post.id"))
        author_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
        body: Mapped[str] = mapped_column(Text)
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=utc_now
        )

        post: Mapped[Post] = relationship(back_populates="comments")


    class Tag(Base):
        __tablename__ = "tag"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50), unique=True)

``Column`` appears only in the ``post_tag`` association table, which is a plain
``Table`` rather than a mapped class. ``typing.List`` and ``Optional`` keep the
annotations valid on Python 3.8; on newer Pythons ``list["Post"]`` and
``str | None`` work as well.

Database Engine Setup
---------------------

You don't create the engine or a session factory yourself.
``config.setup_sqlalchemy()`` builds the engine with SQLAlchemy's
``engine_from_config()`` from the settings that start with ``sqlalchemy.``, so
engine and pool options go in the settings:

.. code-block:: ini

    [app:main]
    use = egg:myapp

    # SQLAlchemy engine options; the URL itself comes from DATABASE_URL
    sqlalchemy.echo = false
    sqlalchemy.pool_size = 10
    sqlalchemy.max_overflow = 20
    sqlalchemy.pool_timeout = 30
    sqlalchemy.pool_recycle = 3600

The tables are created by migrations; see `Database Migrations`_.

Request-Scoped Sessions with Tet
==================================

Tet provides automatic database session management through pyramid_di and pyramid_tm.

Tet's SQLAlchemy Integration
----------------------------

.. code-block:: python

    # myapp/__init__.py
    import os

    from pyramid.session import SignedCookieSessionFactory
    from tet.config import ALL_FEATURES, application_factory

    from . import models  # noqa: F401  (import every model before setup_sqlalchemy)


    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        """Tet application factory with database support."""

        # Include Tet's simple SQLAlchemy setup (this also includes pyramid_tm)
        config.include("tet.sqlalchemy.simple")

        # The database URL comes from the environment, never from an .ini file
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})

        # Setup SQLAlchemy - automatically configures:
        # - the Session as a request-scoped pyramid_di service
        # - pyramid_tm transaction management
        config.setup_sqlalchemy()

        # The CSRF check of security.csrf keeps its token in the session
        config.set_session_factory(
            SignedCookieSessionFactory(
                os.environ["SESSION_SECRET"], httponly=True, secure=True
            )
        )

        # Routes
        config.add_route("users", "/users")
        config.add_route("user", "/users/{id}")
        config.add_route("user_posts", "/users/{user_id}/posts")
        config.add_route("user_stats", "/stats/users")
        config.add_route("popular_posts", "/posts/popular")

        # Services need scan_services(); config.scan() registers only the views
        config.scan_services("myapp.services")
        config.scan("myapp.views")

Settings Configuration
----------------------

Configure the database connection through the environment, and the engine
options in your settings (e.g., `development.ini`, as in
`Database Engine Setup`_):

.. code-block:: bash

    export DATABASE_URL=postgresql+psycopg://localhost/tutorial

Automatic Features Included
---------------------------

When you use `config.setup_sqlalchemy()`, Tet automatically configures:

1. **pyramid_di**: The ``Session`` is a request-scoped service. Services get it
   with ``autowired(Session)``; root factories and scripts use
   ``request.find_service(Session)``
2. **pyramid_tm**: One transaction per request
3. **Request-scoped sessions**: Sessions tied to request lifecycle
4. **Automatic commit/rollback**: The transaction commits when the view returns
   and rolls back when the view raises
5. **Session cleanup**: Sessions closed automatically after request

Root Factories
==============

Use Tet's ``SQLARootFactory`` for traversal-based applications.

Basic Root Factory
------------------

``SQLARootFactory`` turns ``NoResultFound``, ``MultipleResultsFound`` and
``DataError`` from ``supplier()`` into ``KeyError``, which traversal reports as a
404. Turn a malformed key into ``KeyError`` yourself:

.. code-block:: python

    # myapp/root.py
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.sqlalchemy.factory import SQLARootFactory

    from .models import Post, UserAccount


    class UserAccountRootFactory(SQLARootFactory):
        """Root factory for user resources."""

        def supplier(self, item):
            """Look up user by ID."""
            try:
                user_id = int(item)
            except ValueError:
                raise KeyError(item) from None

            session = self.request.find_service(Session)
            return session.scalars(
                select(UserAccount).where(UserAccount.id == user_id)
            ).one()


    class PostRootFactory(SQLARootFactory):
        """Root factory for post resources."""

        def supplier(self, item):
            """Look up post by ID or slug."""
            session = self.request.find_service(Session)

            if item.isdigit():
                # Numeric ID
                return session.scalars(select(Post).where(Post.id == int(item))).one()

            # Otherwise a slug
            return session.scalars(select(Post).where(Post.slug == item)).one()

Multi-Model Root Factory
------------------------

.. code-block:: python

    class ApplicationRootFactory(SQLARootFactory):
        """Root factory that handles multiple resource types."""

        def supplier(self, item):
            """Route to appropriate model based on item format."""
            session = self.request.find_service(Session)

            # Handle different patterns
            if item.startswith("user-"):
                model, key = UserAccount, item[5:]  # Remove 'user-' prefix
            elif item.startswith("post-"):
                model, key = Post, item[5:]  # Remove 'post-' prefix
            else:
                # Plain numeric ID for backwards compatibility: a user
                model, key = UserAccount, item

            try:
                object_id = int(key)
            except ValueError:
                raise KeyError(item) from None

            return session.scalars(select(model).where(model.id == object_id)).one()

Using Root Factories
--------------------

Give each traversal route its root factory. The pattern must end in
``*traverse``: with a plain ``{id}`` placeholder, traversal never calls
``supplier()``. Instead of the ``user`` route above, which looks the user up in
the view, this route looks the user up before the view runs:

.. code-block:: python

    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        config.include("tet.sqlalchemy.simple")
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
        config.setup_sqlalchemy()

        # Add traversal routes
        config.add_route("user_detail", "/users/*traverse", factory=UserAccountRootFactory)
        config.add_route("post_detail", "/posts/*traverse", factory=PostRootFactory)

        config.scan_services("myapp.services")
        config.scan("myapp.views")

The view then receives the looked-up object as its context:

.. code-block:: python

    from tet.view import ServiceViews, view_config

    from .models import UserAccount


    class UserAccountDetailViews(ServiceViews):
        @view_config(route_name="user_detail", context=UserAccount, renderer="json")
        def show(self):
            return {"user": self.context}

Database Views
==============

Create views that work with Tet's database integration. The queries and the
rules about stored data live in services; the views read the request, call a
service and return.

User Management Services
------------------------

.. code-block:: python

    # myapp/services.py
    from sqlalchemy import desc, func, or_, select
    from sqlalchemy.orm import Session, joinedload, selectinload
    from tet.services import RequestScopedBaseService, autowired, service

    from .models import Post, UserAccount


    @service()
    class UserAccountService(RequestScopedBaseService):
        """Queries and changes to user accounts."""

        # The request's database session, injected by Tet
        db_session = autowired(Session)

        def list_active(self, page, per_page, search=None):
            """Return one page of active users and the total count."""
            query = select(UserAccount).where(UserAccount.is_active)

            # Apply filters
            if search:
                query = query.where(UserAccount.username.ilike(f"%{search}%"))

            total = self.db_session.scalar(
                select(func.count()).select_from(query.subquery())
            )
            users = self.db_session.scalars(
                query.order_by(UserAccount.id).offset((page - 1) * per_page).limit(per_page)
            ).all()
            return users, total

        def get(self, user_id):
            """Return the user, or None."""
            return self.db_session.get(UserAccount, user_id)

        def create(self, username, email, password):
            """Create a user; raise ValueError if the name or email is taken."""
            existing = self.db_session.scalars(
                select(UserAccount).where(
                    or_(UserAccount.username == username, UserAccount.email == email)
                )
            ).first()

            if existing:
                raise ValueError("Username or email already exists")

            user = UserAccount(username=username, email=email)
            user.password = password  # hashed by UserPasswordMixin
            self.db_session.add(user)
            self.db_session.flush()  # assigns user.id
            # No manual commit needed - pyramid_tm handles it automatically
            return user

User Management Views
---------------------

.. code-block:: python

    # myapp/views.py
    from pyramid.httpexceptions import HTTPBadRequest, HTTPNotFound
    from tet.services import autowired
    from tet.view import ServiceViews, view_config

    from .services import PostService, UserAccountService


    class UserAccountViews(ServiceViews):
        """User management views with autowired services."""

        users = autowired(UserAccountService)
        posts = autowired(PostService)

        @view_config(route_name="users", request_method="GET", renderer="json")
        def list_users(self):
            """List all users."""
            # Pagination
            page = int(self.request.params.get("page", 1))
            per_page = int(self.request.params.get("per_page", 20))
            search = self.request.params.get("search")

            users, total = self.users.list_active(page, per_page, search)

            return {
                "users": users,  # Automatically serialized by Tet
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "pages": (total + per_page - 1) // per_page,
                },
            }

        @view_config(route_name="user", request_method="GET", renderer="json")
        def get_user(self):
            """Get single user by ID."""
            user = self._get_user_or_404(self.request.matchdict["id"])
            return {"user": user}

        @view_config(route_name="users", request_method="POST", renderer="json")
        def create_user(self):
            """Create new user."""
            data = self.request.json_body

            # Validation of the request itself
            if not all(data.get(key) for key in ("username", "email", "password")):
                raise HTTPBadRequest("Username, email and password are required")

            try:
                user = self.users.create(
                    username=data["username"],
                    email=data["email"],
                    password=data["password"],
                )
            except ValueError as e:
                raise HTTPBadRequest(str(e)) from e

            return {"user": user, "message": "User created successfully"}

        def _get_user_or_404(self, raw_id):
            try:
                user = self.users.get(int(raw_id))
            except ValueError:
                user = None

            if user is None:
                raise HTTPNotFound("User not found")

            return user

Relationship Handling
---------------------

Add a ``PostService`` to ``services.py``, and a view method to
``UserAccountViews``:

.. code-block:: python

    @service()
    class PostService(RequestScopedBaseService):
        """Queries about posts."""

        db_session = autowired(Session)

        def published_by(self, user):
            """Published posts of a user, newest first."""
            return self.db_session.scalars(
                select(Post)
                .where(Post.author_id == user.id, Post.is_published)
                .order_by(Post.created_at.desc())
            ).all()


    # In UserAccountViews:
    @view_config(route_name="user_posts", renderer="json")
    def get_user_posts(self):
        """Get posts by user."""
        user = self._get_user_or_404(self.request.matchdict["user_id"])
        posts = self.posts.published_by(user)

        return {"user": user, "posts": posts, "post_count": len(posts)}

Complex Queries
---------------

Two more ``PostService`` methods (the class is shown with only the new
methods), and the views that call them:

.. code-block:: python

    @service()
    class PostService(RequestScopedBaseService):
        db_session = autowired(Session)

        def user_statistics(self):
            """Post count and latest post date per user."""
            # Complex query with aggregations
            return self.db_session.execute(
                select(
                    UserAccount.id,
                    UserAccount.username,
                    func.count(Post.id).label("post_count"),
                    func.max(Post.created_at).label("last_post_date"),
                )
                .outerjoin(Post, Post.author_id == UserAccount.id)
                .group_by(UserAccount.id)
            ).all()

        def popular(self, limit=10):
            """Latest published posts, with their authors loaded."""
            return self.db_session.scalars(
                select(Post)
                .options(joinedload(Post.author))
                .where(Post.is_published)
                .order_by(desc(Post.created_at))
                .limit(limit)
            ).all()


    class PostViews(ServiceViews):
        posts = autowired(PostService)

        @view_config(route_name="user_stats", renderer="json")
        def user_statistics(self):
            """Get user statistics."""
            # Result rows are serialized as objects by Tet's JSON renderer
            return {"user_stats": self.posts.user_statistics()}

        @view_config(route_name="popular_posts", renderer="json")
        def popular_posts(self):
            """Get popular posts with author info."""
            # Custom serialization including author info
            result = []
            for post in self.posts.popular():
                result.append(
                    {
                        "id": post.id,
                        "title": post.title,
                        "content": (post.content or "")[:200] + "...",  # Truncate
                        "created_at": post.created_at,
                        "author": {
                            "id": post.author.id,
                            "username": post.author.username,
                        },
                    }
                )

            return {"posts": result}

Transaction Management
======================

Tet automatically handles database transactions through pyramid_tm.

Automatic Transaction Management
--------------------------------

With Tet's SQLAlchemy setup, transactions are handled automatically:

.. code-block:: python

    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        """Tet automatically includes pyramid_tm."""
        config.include("tet.sqlalchemy.simple")
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
        config.setup_sqlalchemy()

        # pyramid_tm is automatically included and configured
        # Transactions are:
        # - Started for each request
        # - Committed when the view returns a response
        # - Rolled back when the view raises, even if an exception view
        #   then renders an error response

A view that *returns* an error response, rather than raising it, still
commits. To roll back on every 4xx and 5xx response as well, set
``tm.commit_veto = pyramid_tm.default_commit_veto`` in your settings.

Working with Automatic Transactions
-----------------------------------

Neither services nor views manage transactions manually:

.. code-block:: python

    @service()
    class OnboardingService(RequestScopedBaseService):
        db_session = autowired(Session)

        def register(self, username, email):
            """Create a user and a welcome post in one transaction."""
            user = UserAccount(username=username, email=email)
            self.db_session.add(user)
            self.db_session.flush()  # Get the ID without committing

            # Create initial post
            post = Post(
                title="Welcome Post",
                slug=f"welcome-{user.id}",
                content="Welcome to the platform!",
                author_id=user.id,
                is_published=True,
            )
            self.db_session.add(post)
            return user


    class OnboardingViews(ServiceViews):
        onboarding = autowired(OnboardingService)

        @view_config(route_name="complex_operation", renderer="json")
        def complex_database_operation(self):
            """Complex operation with automatic transaction management."""
            data = self.request.json_body
            user = self.onboarding.register(data["username"], data["email"])

            # If view returns successfully, transaction commits automatically
            # If any exception is raised, transaction rolls back automatically
            return {"message": "Operation completed successfully", "user": user}

Handling Transaction Rollbacks
------------------------------

To trigger a rollback, raise an exception. A service signals a broken rule with
an exception; the view turns it into an HTTP error, and raising that rolls the
transaction back:

.. code-block:: python

    from pyramid.httpexceptions import HTTPBadRequest


    class ConditionalViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="conditional_operation", renderer="json")
        def conditional_operation(self):
            data = self.request.json_body
            try:
                # Do some work; the service raises ValueError on a broken rule
                user = self.users.create(
                    username=data["username"],
                    email=data["email"],
                    password=data["password"],
                )
            except ValueError as e:
                # This will cause automatic transaction rollback
                raise HTTPBadRequest(str(e)) from e

            # If we reach here, transaction will commit automatically
            return {"user": user}

Bulk Operations
---------------

.. code-block:: python

    @service()
    class UserImportService(RequestScopedBaseService):
        db_session = autowired(Session)

        def import_users(self, users_data):
            """Add many users in one go."""
            user_objects = []
            for user_data in users_data:
                user = UserAccount(username=user_data["username"], email=user_data["email"])
                user.password = user_data["password"]
                user_objects.append(user)

            # SQLAlchemy batches the INSERTs when the session flushes
            self.db_session.add_all(user_objects)
            self.db_session.flush()
            return len(user_objects)


    class UserImportViews(ServiceViews):
        importer = autowired(UserImportService)

        @view_config(route_name="bulk_import", request_method="POST", renderer="json")
        def bulk_import_users(self):
            """Bulk import users efficiently."""
            try:
                count = self.importer.import_users(self.request.json_body.get("users", []))
            except KeyError as e:
                # Raising rolls back the whole import
                raise HTTPBadRequest(f"Bulk import failed: missing {e}") from e

            return {
                "message": f"Successfully imported {count} users",
                "count": count,
            }

Database Migrations
===================

Handle database schema changes with `Alembic <https://alembic.sqlalchemy.org/>`_.

Using Alembic
-------------

Add Alembic and create its environment:

.. code-block:: bash

    uv add alembic
    uv run alembic init alembic

Point ``alembic/env.py`` at your models and at ``DATABASE_URL``:

.. code-block:: python

    # alembic/env.py (the lines to change)
    import os

    from alembic import context

    from myapp.models import Base

    config = context.config
    config.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL"])
    target_metadata = Base.metadata

Generate each migration from the models rather than writing it by hand, read
the generated file in ``alembic/versions/``, then apply it:

.. code-block:: bash

    uv run alembic revision --autogenerate -m "create user_account, post, comment, tag"
    uv run alembic upgrade head

Because ``Base`` uses Tet's ``DEFAULT_NAMING_CONVENTION``, constraints get
predictable names (``pk_post``, ``uq_user_account_email``, ...), so later
migrations can alter and drop them reliably.

Testing Database Code
=====================

Test your database interactions thoroughly, against PostgreSQL.

Database Test Setup
-------------------

The tests use a separate, empty test database, named in ``TEST_DATABASE_URL``.
Each test runs in a transaction that is rolled back afterwards:

.. code-block:: python

    # conftest.py
    import os

    import pytest
    from pyramid.testing import DummyRequest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from myapp.models import Base, UserAccount


    @pytest.fixture(scope="session")
    def engine():
        """Create test database engine."""
        engine = create_engine(os.environ["TEST_DATABASE_URL"])
        yield engine
        engine.dispose()


    @pytest.fixture(scope="session")
    def tables(engine):
        """Create all tables for testing."""
        Base.metadata.create_all(engine)
        yield
        Base.metadata.drop_all(engine)


    @pytest.fixture(scope="function")
    def db_session(engine, tables):
        """Create database session for each test, rolled back afterwards."""
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(bind=connection)
            yield session
            session.close()
            transaction.rollback()


    @pytest.fixture
    def make_service(db_session):
        """Build a service that uses the test session."""

        def make(service_class):
            service = service_class(request=DummyRequest())
            service.db_session = db_session
            return service

        return make


    @pytest.fixture
    def sample_user(db_session):
        """Create sample user for testing."""
        user = UserAccount(username="testuser", email="test@example.com")
        user.password = "password123"
        db_session.add(user)
        db_session.flush()
        return user

Run them with ``uv run pytest``, after ``uv add --dev pytest`` and
``export TEST_DATABASE_URL=postgresql+psycopg://localhost/tutorial_test``.

Testing Views with Database
---------------------------

The logic is in the services, so most tests call a service directly. A view
test only checks the translation between HTTP and the service:

.. code-block:: python

    # test_services.py
    import pytest
    from pyramid.httpexceptions import HTTPBadRequest
    from pyramid.testing import DummyRequest
    from sqlalchemy import select

    from myapp.models import Post, UserAccount
    from myapp.services import PostService, UserAccountService
    from myapp.views import UserAccountViews


    def test_create_user(db_session, make_service):
        users = make_service(UserAccountService)

        user = users.create(
            username="newuser", email="new@example.com", password="password123"
        )

        assert user.username == "newuser"
        assert user.validate_password("password123")

        # Verify in database
        found = db_session.scalars(
            select(UserAccount).where(UserAccount.username == "newuser")
        ).first()
        assert found is not None
        assert found.email == "new@example.com"


    def test_create_user_view_rejects_duplicate(make_service, sample_user):
        request = DummyRequest(
            json_body={
                "username": sample_user.username,
                "email": "other@example.com",
                "password": "password123",
            }
        )
        views = UserAccountViews(request)
        views.users = make_service(UserAccountService)

        with pytest.raises(HTTPBadRequest):
            views.create_user()


    def test_user_posts(db_session, make_service, sample_user):
        # Create test posts
        post1 = Post(
            title="Post 1", slug="post-1", author_id=sample_user.id, is_published=True
        )
        post2 = Post(
            title="Post 2", slug="post-2", author_id=sample_user.id, is_published=False
        )
        db_session.add_all([post1, post2])
        db_session.flush()

        posts = make_service(PostService).published_by(sample_user)

        assert len(posts) == 1  # Only published posts
        assert posts[0].title == "Post 1"

Testing Root Factories
----------------------

.. code-block:: python

    def test_user_root_factory(db_session, sample_user):
        from pyramid.testing import DummyRequest

        from myapp.root import UserAccountRootFactory

        request = DummyRequest()
        request.find_service = lambda *args, **kwargs: db_session

        root = UserAccountRootFactory(request)

        # Test successful lookup
        found_user = root[str(sample_user.id)]
        assert found_user == sample_user

        # Test not found, and a malformed ID
        with pytest.raises(KeyError):
            root["999"]
        with pytest.raises(KeyError):
            root["not-a-number"]

Performance Optimization
========================

Optimize database performance.

Query Optimization
------------------

Load the relationships a page uses in the same query, in the service:

.. code-block:: python

    @service()
    class PostService(RequestScopedBaseService):
        db_session = autowired(Session)

        def published_with_details(self):
            """Optimized post loading with eager loading."""
            # Eager load relationships to avoid N+1 queries
            return self.db_session.scalars(
                select(Post)
                .options(
                    joinedload(Post.author),  # Join load for many-to-one
                    selectinload(Post.comments),  # Select load for one-to-many
                )
                .where(Post.is_published)
            ).all()

Connection Pooling
------------------

Pool options are ``sqlalchemy.``-prefixed settings, which
``config.setup_sqlalchemy()`` passes to the engine:

.. code-block:: ini

    [app:main]
    # Connection pool settings
    # Number of connections to maintain
    sqlalchemy.pool_size = 20
    # Additional connections beyond pool_size
    sqlalchemy.max_overflow = 50
    # Seconds to wait for connection
    sqlalchemy.pool_timeout = 30
    # Recycle connections after 1 hour
    sqlalchemy.pool_recycle = 3600
    # Don't log SQL or pool events in production
    sqlalchemy.echo = false
    sqlalchemy.echo_pool = false

Best Practices
==============

**Session Management**

- Always use request-scoped sessions
- Get the session with ``autowired(Session)`` in services
- Use transaction management (pyramid_tm)

**Structure**

- Keep queries and data rules in services; views read the request, call a service and return
- Name tables in the singular, for what one row is
- Generate migrations with Alembic's ``--autogenerate`` and read them before applying

**Query Optimization**

- Use eager loading to avoid N+1 queries
- Only select needed columns for large datasets
- Use proper indexing on frequently queried columns

**Error Handling**

- Use Tet's root factories for proper exception handling
- Handle database exceptions gracefully
- Provide meaningful error messages

**Security**

- Always use parameterized queries (SQLAlchemy ORM does this)
- Validate input data before database operations
- Don't expose sensitive data in JSON responses
- Keep the database URL and other secrets in the environment

**Testing**

- Test against PostgreSQL, in a separate test database
- Roll back each test's transaction
- Test both success and failure scenarios
- Use fixtures for consistent test data

**Performance**

- Configure appropriate connection pooling
- Use database migrations for schema changes
- Monitor query performance in production
