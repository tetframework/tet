"""
Simple SQLAlchemy session setup with transaction management.

This module provides utilities for setting up SQLAlchemy with Pyramid,
including transaction management via ``pyramid_tm`` and dependency
injection via ``pyramid_di``.

Features
--------

- Automatic session lifecycle tied to request
- Transaction management with automatic commit/rollback
- Alembic-friendly naming conventions for constraints
  (``DEFAULT_NAMING_CONVENTION``)
- Dependency injection of sessions via pyramid_di

Example
-------

The declarative base, with the Alembic-friendly constraint names::

    from sqlalchemy import MetaData
    from sqlalchemy.orm import DeclarativeBase
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION

    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)

Setup. Import every model before ``setup_sqlalchemy()``; the database URL
comes from the environment, not from an ``.ini`` file::

    import os

    from tet.config import application_factory

    @application_factory(included_features=["services"])
    def main(config):
        config.include("tet.sqlalchemy.simple")
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
        config.setup_sqlalchemy()
        config.scan_services("myapp.services")
        config.scan()

Using the session in a service; views call the service::

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service

    @service()
    class ParrotService(RequestScopedBaseService):
        db_session = autowired(Session)

        def list_alive(self):
            return self.db_session.scalars(select(Parrot).where(Parrot.alive)).all()
"""

import warnings
from typing import Any, Optional

from pyramid.config import Configurator
from pyramid.request import Request
from zope.interface import Interface

# Recommended naming convention used by Alembic, as various different database
# providers will autogenerate vastly different names making migrations more
# difficult. See: http://alembic.zzzcomputing.com/en/latest/naming.html
DEFAULT_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

_NOT_SET = object()


def declarative_base(*, metadata=_NOT_SET, naming_convention=_NOT_SET) -> Any:
    """
    Create a legacy declarative base, using the given naming convention,
    defaulting to the DEFAULT_NAMING_CONVENTION of this module.

    .. deprecated:: 0.6
        Subclass :class:`sqlalchemy.orm.DeclarativeBase` instead, with
        ``metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)``.

    :return: the newly created declarative_base
    """
    warnings.warn(
        "tet.sqlalchemy.simple.declarative_base() is deprecated; subclass "
        "sqlalchemy.orm.DeclarativeBase with "
        "metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)",
        DeprecationWarning,
        stacklevel=2,
    )

    from sqlalchemy.orm import declarative_base
    from sqlalchemy.schema import MetaData

    if naming_convention is _NOT_SET:
        naming_convention = DEFAULT_NAMING_CONVENTION

    if metadata is _NOT_SET:
        metadata = MetaData(naming_convention=naming_convention)

    return declarative_base(metadata=metadata)


def get_tm_session(session_factory, transaction_manager):
    """
    Get a ``sqlalchemy.orm.Session`` instance backed by a transaction.

    This function will hook the session to the transaction manager which
    will take care of committing any changes.

    - When using pyramid_tm it will automatically be committed or aborted
      depending on whether an exception is raised.
    - When using scripts you should wrap the session in a manager yourself.
      For example::

          import transaction

          engine = get_engine(settings)
          session_factory = get_session_factory(engine)
          with transaction.manager:
              dbsession = get_tm_session(session_factory, transaction.manager)
    """
    import zope.sqlalchemy

    dbsession = session_factory()
    zope.sqlalchemy.register(dbsession, transaction_manager=transaction_manager)
    return dbsession


def setup_sqlalchemy(
    config: Configurator,
    *,
    settings: Optional[dict] = _NOT_SET,
    prefix: str = "sqlalchemy.",
    engine: Optional["sqlalchemy.Engine"] = _NOT_SET,  # noqa: F821  (optional dep, imported lazily)
    name: str = "",
) -> None:
    """
    Sets up SQLAlchemy, creating a request scoped service for the ORM session.
    Include all models before calling this configurator.

    :param config: the configurator
    :param base: The declarative base class. Required
    :param settings: Optional settings dictionary for the engine creation
    :param prefix: Optional settings prefix for the engine settings
    :param engine: The engine to use - if specified, settings must not be
                given, or vice versa
    :param name: the alternate name for which to bind the session service
    """

    from sqlalchemy import engine_from_config
    from sqlalchemy.orm import Session, configure_mappers, scoped_session, sessionmaker

    if settings is not _NOT_SET:
        if engine is not _NOT_SET:
            raise ValueError("Only one of settings, engine may be specified")
    else:
        settings = config.registry.settings

    if engine is _NOT_SET:
        engine = engine_from_config(settings, prefix)

    session_factory = sessionmaker()
    session_factory.configure(bind=engine)

    if "tet.sqlalchemy.simple.factories" not in config.registry:
        config.registry["tet.sqlalchemy.simple.factories"] = {}

    config.registry["tet.sqlalchemy.simple.factories"][name] = session_factory

    def _session_service(context: Any, request: Request):
        # One session per request. Services are cached per context object:
        # autowired() looks them up without a context and request.find_service()
        # with request.context, so building a session for each gave one request
        # two sessions, on two connections that commit one after the other.
        if context is not None:
            return request.find_service(Session, None, name=name)
        return get_tm_session(session_factory, request.tm)

    config.register_service_factory(_session_service, Session, Interface, name=name)

    config.register_service(
        scoped_session(session_factory),
        name="scoped_session" + (":" + name if name else ""),
    )

    config.action("tet.sqlalchemy.simple.configure_mappers", configure_mappers)


def includeme(config: Configurator) -> None:
    """
    Include the simple SQLAlchemy configuration with reasonable defaults.

    :param config: the configurator
    """
    try:
        import sqlalchemy  # noqa: F401  (availability check)
    except ImportError as e:
        raise RuntimeError(
            "sqlalchemy cannot be imported, unable to include tet.sqlalchemy.simple"
        ) from e

    config.include("pyramid_di")

    settings = config.get_settings()
    settings["tm.manager_hook"] = "pyramid_tm.explicit_manager"

    # use pyramid_tm to hook the transaction lifecycle to the request
    config.include("pyramid_tm")

    config.add_directive("setup_sqlalchemy", setup_sqlalchemy)
