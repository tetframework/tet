"""
Root factory base class for SQLAlchemy-backed traversal.

This module provides a base class for implementing Pyramid traversal
with SQLAlchemy models.

Example
-------

Creating a root factory::

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.sqlalchemy.factory import SQLARootFactory

    class ParrotFactory(SQLARootFactory):
        def supplier(self, item):
            session = self.request.find_service(Session)
            return session.scalars(select(Parrot).where(Parrot.name == item)).one()

Using in route configuration. The pattern needs ``*traverse``: with a plain
``{name}`` placeholder, traversal never calls ``supplier()``::

    config.add_route("parrot", "/parrot/*traverse", factory=ParrotFactory)

A view on that route gets the ``Parrot`` as its context. A name that matches
no row raises ``KeyError`` in traversal, which ends as a 404.
"""

from sqlalchemy.exc import DataError
from sqlalchemy.orm.exc import MultipleResultsFound, NoResultFound


class SQLARootFactory:
    """
    Base class for SQLAlchemy-backed traversal root factories.

    Subclasses must implement :meth:`supplier` to look up resources.
    SQLAlchemy exceptions are converted to :exc:`KeyError` for Pyramid traversal.
    """

    def __init__(self, request):
        """Initialize with the current request."""
        self.request = request

    def __getitem__(self, item):
        """Look up a resource by key, delegating to :meth:`supplier`."""
        try:
            return self.supplier(item)
        except (MultipleResultsFound, NoResultFound, DataError) as e:
            raise KeyError(item) from e
