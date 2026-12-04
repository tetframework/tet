=============
JSON Handling
=============

Tet provides enhanced JSON handling capabilities that go beyond Python's standard JSON module, with built-in security features and custom type adapters.

Safe JavaScript Serialization
=============================

One of Tet's key security features is safe JSON serialization that prevents XSS attacks when embedding JSON data in HTML pages.

The Problem
-----------

Standard JSON serialization can be unsafe when embedded in HTML:

.. code-block:: python

    import json

    # This data contains potentially dangerous characters
    user_data = {"message": "</script><script>alert('XSS')</script>"}

    # Standard JSON - UNSAFE for HTML embedding
    unsafe_json = json.dumps(user_data)
    # Result: {"message": "</script><script>alert('XSS')</script>"}

When embedded in HTML, this could execute malicious JavaScript:

.. code-block:: text

    <!-- DANGEROUS - DON'T DO THIS -->
    <script>
        var userData = {"message": "</script><script>alert('XSS')</script>"};
    </script>

The Solution: js_safe_dumps
---------------------------

Tet's ``js_safe_dumps`` function escapes dangerous characters:

.. code-block:: python

    from tet.util.json import js_safe_dumps

    user_data = {"message": "</script><script>alert('XSS')</script>"}

    # Safe for embedding in HTML/JavaScript
    safe_json = js_safe_dumps(user_data)
    # Result: {"message": "\\u003c/script\\u003e\\u003cscript\\u003ealert('XSS')\\u003c/script\\u003e"}

Escaped Characters
------------------

``js_safe_dumps`` escapes these dangerous characters:

* ``<`` → ``\\u003c`` (Prevents tag injection)
* ``>`` → ``\\u003e`` (Prevents tag injection)
* ``/`` → ``\\u002f`` (Prevents script tag closing)
* ``&`` → ``\\u0026`` (Prevents HTML entity issues)
* ``\u2028`` → ``\\u2028`` (Line separator - can break JavaScript)
* ``\u2029`` → ``\\u2029`` (Paragraph separator - can break JavaScript)

Usage in Templates
------------------

Use the safe JSON in your templates:

.. code-block:: html

    <script>
        var userData = $literal(safe_json);
    </script>

``$literal(...)`` outputs the value without HTML-escaping in the Tonnikala template engine, which is what you want since ``js_safe_dumps`` has already produced a string that is safe to embed in a ``<script>`` element. (Tonnikala escapes every ``$`` interpolation by default; ``$literal`` is the deliberate opt-out for already-safe markup.)

Enhanced JSON Renderer
======================

Tet provides an enhanced JSON renderer that automatically handles common Python types.

Built-in Type Adapters
----------------------

The enhanced renderer includes adapters for ``datetime.datetime``,
``datetime.date``, ``uuid.UUID`` and SQLAlchemy ``Row`` objects.

**SQLAlchemy Result Rows**
  Each :class:`sqlalchemy.engine.Row` is serialized as an object keyed by
  column label, so rows from a column query can be returned as they are:

.. code-block:: python

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service


    @service()
    class ParrotService(RequestScopedBaseService):
        db_session = autowired(Session)

        def names_and_species(self):
            # Each row renders as {"name": ..., "species": ...}
            return self.db_session.execute(select(Parrot.name, Parrot.species)).all()

ORM model instances (``Parrot`` objects) are not serialized automatically:
register an adapter for the model (see `Custom JSON Adapters`_) or build the
dictionaries in the service.

**Datetime Objects**
  Automatic ISO format serialization for dates and datetimes:

.. code-block:: python

    from datetime import date, datetime, timezone

    data = {"created": datetime.now(timezone.utc), "birthday": date(1990, 1, 1)}
    # Will serialize as:
    # {
    #     'created': '2024-01-15T10:30:00+00:00',
    #     'birthday': '1990-01-01'
    # }

**UUIDs**
  ``uuid.UUID`` values serialize as their canonical string form:

.. code-block:: python

    import uuid

    data = {"id": uuid.uuid7()}  # uuid7() needs Python 3.14+
    # Will serialize as {'id': '019a2f6e-8b1c-7d2e-9f3a-4b5c6d7e8f90'}

Using the Enhanced Renderer
---------------------------

Enable the enhanced JSON renderer in your application:

.. code-block:: python

    from tet.config import Configurator


    def main():
        with Configurator() as config:
            config.include("tet.renderers.json")
            # Enhanced JSON renderer is now available

            return config.make_wsgi_app()

The renderer is automatically registered as the default ``json`` renderer.

Custom JSON Adapters
====================

You can register custom adapters for your own types.

Adding Custom Adapters
----------------------

Use the ``add_json_adapter`` directive to register custom type adapters:

.. code-block:: python

    from decimal import Decimal

    from tet.config import Configurator


    def decimal_adapter(obj, request):
        return str(obj)


    def main():
        with Configurator() as config:
            config.include("tet.renderers.json")

            # Add custom adapter for Decimal
            config.add_json_adapter(for_=Decimal, adapter=decimal_adapter)

            return config.make_wsgi_app()

Multiple Renderers
------------------

You can register multiple JSON renderers with different names:

.. code-block:: python

    from pyramid.renderers import JSON
    from tet.config import Configurator


    def main():
        with Configurator() as config:
            config.include("tet.renderers.json")

            # Create a custom renderer for API responses
            api_renderer = JSON()
            api_renderer.add_adapter(
                Parrot, lambda obj, req: {"id": obj.id, "name": obj.name}
            )

            config.add_json_renderer(renderer=api_renderer, name="api_json")

            return config.make_wsgi_app()

Then use it in your views. The view stays thin: the query lives in a
service.

.. code-block:: python

    from tet.services import autowired
    from tet.view import ServiceViews, view_config


    class ParrotApiViews(ServiceViews):
        parrots = autowired(ParrotService)

        @view_config(route_name="api_endpoint", renderer="api_json")
        def list_parrots(self):
            return {"data": self.parrots.list_alive()}

JSON in Views
=============

Using JSON renderers in your view classes is straightforward. The examples
below are methods of a ``ServiceViews`` class like the one above, with the
``ParrotService`` injected as ``self.parrots``.

Basic JSON Response
-------------------

.. code-block:: python

    from datetime import datetime, timezone

    from tet.services import autowired
    from tet.view import ServiceViews, view_config


    class ApiViews(ServiceViews):
        parrots = autowired(ParrotService)

        @view_config(route_name="api", renderer="json")
        def status(self):
            return {
                "status": "success",
                "data": self.parrots.names_and_species(),
                "timestamp": datetime.now(timezone.utc),  # Automatically converted
            }

Handling JSON Input
-------------------

Read a JSON request body from ``self.request.json_body``. Add a method to
``ApiViews``:

.. code-block:: python

    @view_config(route_name="api_post", request_method="POST", renderer="json")
    def create(self):
        # The service validates and stores the data
        parrot = self.parrots.create(self.request.json_body)
        return {"id": parrot.id}

Error Handling
--------------

``json_body`` raises ``ValueError`` when the body is not valid JSON. Turn that
into a 400 response:

.. code-block:: python

    from pyramid.httpexceptions import HTTPBadRequest


    @view_config(route_name="api_post", request_method="POST", renderer="json")
    def create(self):
        try:
            data = self.request.json_body
        except ValueError as e:
            raise HTTPBadRequest(json_body={"error": "Invalid JSON: " + str(e)})

        parrot = self.parrots.create(data)
        return {"id": parrot.id}

Performance Considerations
==========================

**Caching JSON Responses**
  Consider caching frequently requested JSON data:

.. code-block:: python

    from functools import lru_cache

    from tet.view import ServiceViews, view_config


    @lru_cache(maxsize=100)
    def get_cached_data():
        return expensive_data_operation()


    class StatisticsViews(ServiceViews):
        @view_config(route_name="statistics", renderer="json")
        def statistics(self):
            return {"data": get_cached_data()}

**Large Data Sets**
  For large data sets, consider pagination or streaming. In ``ApiViews``:

.. code-block:: python

    @view_config(route_name="parrot_list", renderer="json")
    def list_page(self):
        page = int(self.request.params.get("page", 1))
        limit = int(self.request.params.get("limit", 20))

        data = self.parrots.page(page=page, limit=limit)

        return {"data": data, "page": page, "limit": limit, "has_more": len(data) == limit}

Best Practices
==============

**Always Use Safe Serialization**
  When embedding JSON in HTML, always use ``js_safe_dumps``.

**Register Type Adapters**
  Register adapters for your custom types to ensure consistent serialization.

**Handle Errors Gracefully**
  Always handle JSON parsing errors and return appropriate error responses.

**Use Appropriate HTTP Status Codes**
  Return proper HTTP status codes with your JSON responses.

**Validate JSON Input**
  Always validate JSON input data before processing.

**Consider Security**
  Be careful about what data you include in JSON responses to avoid information leakage.
