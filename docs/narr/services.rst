=================================
Dependency Injection and Services
=================================

Tet ships with a lightweight, request-scoped dependency injection (DI)
container built on `pyramid_di
<https://github.com/RatbraDev/pyramid_di>`_. The DI primitives live in the
:mod:`tet.services` module, which re-exports the ``pyramid_di`` building
blocks from a single, stable location so application code never has to reach
into ``pyramid_di`` directly.

This page explains what services solve, how to declare and register them,
how dependencies are wired together with ``autowired``, how the
request-scoped lifecycle works, and finishes with a realistic end-to-end
example.


Why dependency injection?
-------------------------

A typical web request needs to talk to a database session, look up the
current user, send email, call third-party APIs, and so on. If every view
constructs those collaborators itself, you end up with:

- views that know how to build their dependencies (and their dependencies'
  dependencies),
- duplicated wiring scattered across the codebase,
- objects with unclear lifetimes (created too often, or accidentally
  shared across requests),
- code that is hard to test because collaborators cannot be swapped out.

Dependency injection inverts that: a *service* declares what it needs, and
the container supplies it. Views and other services ask the container for a
service by type and receive a fully wired instance. The container also owns
the *lifecycle* of each service -- in Tet the common case is a service that
is instantiated **once per request** and discarded when the request ends.


Service base classes
--------------------

:mod:`tet.services` re-exports three base classes. Pick the one that matches
the lifetime your service needs:

:class:`~tet.services.RequestScopedBaseService`
    The workhorse. A fresh instance is created the first time it is
    requested within a given request, and the same instance is reused for
    the remainder of that request. Instances receive the active
    ``request`` as ``self.request``. Use this for anything that depends on
    per-request state (the database session, the authenticated user, the
    current locale, and so on).

:class:`~tet.services.ApplicationScopedBaseService`
    A single instance shared for the lifetime of the application (the
    Pyramid registry). Use this for stateless helpers or expensive,
    immutable resources -- but never store per-request state on it.

:class:`~tet.services.BaseService`
    The common base of the two above. You normally subclass one of the
    scoped classes rather than this directly.

All of these are imported from ``tet.services``:

.. code-block:: python

    from tet.services import (
        service,
        autowired,
        RequestScopedBaseService,
        ApplicationScopedBaseService,
        BaseService,
    )


Declaring a service
-------------------

Decorate a class with :func:`~tet.services.service` and subclass the
appropriate base. A request-scoped service automatically gets
``self.request``. Business logic lives in services like this one; views only
call them. The SQLAlchemy ``Session`` is itself a request-scoped service, so
the service gets it with ``autowired`` (explained below):

.. code-block:: python

    from sqlalchemy.orm import Session
    from tet.services import service, autowired, RequestScopedBaseService
    from myapp.models import UserAccount


    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        def get(self, user_id):
            return self.db_session.get(UserAccount, user_id)

The ``@service()`` decorator marks the class for registration. The actual
registration happens when you scan the module that contains it (see
`Registering services`_ below).


Declaring dependencies with ``autowired``
-----------------------------------------

A service rarely lives alone. To depend on another service, declare it as a
class attribute using :func:`~tet.services.autowired`. The attribute becomes
a descriptor that resolves the dependency lazily from the container the
first time it is accessed:

.. code-block:: python

    from tet.services import service, autowired, RequestScopedBaseService


    @service()
    class OrderService(RequestScopedBaseService):
        users = autowired(UserAccountService)

        def get_user_orders(self, user_id):
            user = self.users.get(user_id)
            return user.orders

Here ``OrderService`` never constructs ``UserAccountService`` itself. When
``self.users`` is first read, the container looks up (or instantiates) the
request-scoped ``UserAccountService`` for the current request and hands it
back. Because both are request-scoped, every collaborator in a given request
sees the *same* ``UserAccountService`` instance.

``autowired`` works the same way on any class the container instantiates --
including view classes (see `Using services in views`_).


Registering services
--------------------

Services must be enabled and then discovered. Enabling DI means including
``pyramid_di``; in a Tet application this is done by activating the
``services`` feature, whose ``includeme`` simply calls
``config.include("pyramid_di")``:

.. code-block:: python

    from tet.config import application_factory


    @application_factory(included_features=["services"])
    def main(config):
        config.scan_services("myapp.services")
        config.scan()

``included_features=["services"]`` pulls in :mod:`tet.services`, which wires
up ``pyramid_di`` and adds the ``scan_services`` directive (among others) to
the configurator. ``scan_services`` walks the given package and registers
every class decorated with ``@service()``. The regular ``config.scan()`` call
handles your views and other Venusian decorators; it does not register
services.

If you are configuring Pyramid manually rather than through Tet's feature
list, the equivalent explicit include is:

.. code-block:: python

    config.include("pyramid_di")  # or: config.include("tet.services")
    config.scan_services("myapp.services")

You can also register services imperatively, without the ``@service()``
decorator. This is handy for binding a concrete object or factory to an
interface or third-party type:

.. code-block:: python

    # Register an already-constructed instance under a type/name.
    config.register_service(my_instance, SomeType)


    # Register a factory called with (context, request) to build the service.
    def make_session_service(context, request):
        return build_session(request)


    config.register_service_factory(make_session_service, Session)

Tet itself uses ``register_service_factory`` internally -- for example
:mod:`tet.sqlalchemy.simple` registers the SQLAlchemy ``Session`` as a
request-scoped service factory so services can simply declare
``db_session = autowired(Session)``.


Retrieving a service
--------------------

There are two ways to get a service instance, depending on where you are.

Inside another service, a view class or any class the container
instantiates, use ``autowired`` (shown above) -- it is declarative and
resolves lazily.

Where ``autowired`` is not available but you hold a ``request`` -- a
traversal root factory, an event subscriber, a script -- call
``request.find_service``:

.. code-block:: python

    from myapp.services import UserAccountService


    class UserAccountRoot:
        def __init__(self, request):
            self.request = request

        def __getitem__(self, key):
            try:
                user_id = int(key)
            except ValueError:
                raise KeyError(key) from None
            user = self.request.find_service(UserAccountService).get(user_id)
            if user is None:
                raise KeyError(key)
            return user

``find_service`` looks the service up by type (and optional ``name=`` for
named registrations). For a request-scoped service it returns the cached
instance for the current request, creating it on first use.


The request-scoped lifecycle
----------------------------

Request scoping is the heart of Tet's DI model, so it is worth being precise
about what "once per request" means:

- The **first** time a request-scoped service is needed during a request --
  whether via ``find_service`` or via an ``autowired`` attribute -- the
  container instantiates it and caches it on the request.
- Every **subsequent** lookup within the *same* request returns that cached
  instance. Two collaborators that both depend on ``UserAccountService``
  share one instance.
- When the request ends, the cache is discarded. The **next** request gets
  brand-new instances.

This makes request-scoped services the right place for per-request state
(the database session, the current user, request-specific caches) without
any risk of leaking that state across requests. Conversely, never stash
per-request data on an :class:`~tet.services.ApplicationScopedBaseService`,
which is shared by every request and every thread.


Using services in views
-----------------------

Views are classes based on :class:`tet.view.ServiceViews`, a
:class:`~tet.services.RequestScopedBaseService` subclass that gives you
``self.request`` and ``self.context``. Because the view class is instantiated
through the container, it declares its dependencies with ``autowired``. Keep
views thin: read the request, call a service, return:

.. code-block:: python

    from pyramid.httpexceptions import HTTPNotFound
    from tet.services import autowired
    from tet.view import ServiceViews, view_config
    from myapp.services import UserAccountService


    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="user_account", renderer="json")
        def show(self):
            user = self.users.get(int(self.request.matchdict["id"]))
            if user is None:
                raise HTTPNotFound()
            return {"id": user.id, "username": user.username}

The route pattern ``/users/{id:[0-9]+}`` guarantees that ``int()`` succeeds.


End-to-end example
------------------

Putting it all together: a ``UserAccountService`` and an ``OrderService``
that depends on it, both scanned at startup and consumed from a view. Assume
the SQLAlchemy ``Session`` is registered as a service (see
:doc:`sqlalchemy`).

``myapp/services.py``:

.. code-block:: python

    from sqlalchemy.orm import Session

    from tet.services import service, autowired, RequestScopedBaseService
    from myapp.models import UserAccount


    @service()
    class UserAccountService(RequestScopedBaseService):
        # The SQLAlchemy session is itself a request-scoped service.
        db_session = autowired(Session)

        def get(self, user_id):
            return self.db_session.get(UserAccount, user_id)


    @service()
    class OrderService(RequestScopedBaseService):
        users = autowired(UserAccountService)

        def get_user_orders(self, user_id):
            user = self.users.get(user_id)
            if user is None:
                return []
            return list(user.orders)

``myapp/views.py``:

.. code-block:: python

    from pyramid.httpexceptions import HTTPNotFound

    from tet.services import autowired
    from tet.view import ServiceViews, view_config
    from myapp.services import UserAccountService, OrderService


    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)
        orders = autowired(OrderService)

        @view_config(route_name="user_account", renderer="json")
        def show(self):
            user = self.users.get(int(self.request.matchdict["id"]))
            if user is None:
                raise HTTPNotFound()
            return {"id": user.id, "username": user.username}

        @view_config(route_name="user_account_orders", renderer="json")
        def orders_of(self):
            user_id = int(self.request.matchdict["id"])
            orders = self.orders.get_user_orders(user_id)
            return [{"id": o.id, "total": str(o.total)} for o in orders]

``myapp/__init__.py``:

.. code-block:: python

    import os

    from tet.config import application_factory


    @application_factory(included_features=["services"])
    def main(config):
        config.include("tet.sqlalchemy.simple")
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
        config.setup_sqlalchemy()

        config.add_route("user_account", "/users/{id:[0-9]+}")
        config.add_route("user_account_orders", "/users/{id:[0-9]+}/orders")

        config.scan_services("myapp.services")
        config.scan()

During a single request to ``/users/42/orders``, the container creates one
``OrderService``, one ``UserAccountService``, and one ``Session`` -- each reused
wherever it is needed -- and then discards them when the response is sent.


See also
--------

- :doc:`views` -- view classes, ``ServiceViews``, and rendering.
- :doc:`sqlalchemy` -- registering the SQLAlchemy ``Session`` as a
  request-scoped service.
- :doc:`configuration` -- ``application_factory``, ``create_configurator``,
  and the Tet feature list.
