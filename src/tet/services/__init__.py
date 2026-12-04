"""
Dependency injection support for Tet applications.

This module provides dependency injection via ``pyramid_di``. It is included
automatically when using the ``services`` feature.

The DI primitives (:func:`service`, :class:`RequestScopedBaseService`,
:class:`ApplicationScopedBaseService`, :class:`BaseService`,
:func:`autowired`) are re-exported here so application code can import
them from a single, stable location -- ``tet.services`` -- rather than
reaching into ``pyramid_di`` directly.

Business logic lives in services; views stay thin and call them.

Example
-------

Defining services::

    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service

    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        def get(self, user_id):
            return self.db_session.get(UserAccount, user_id)

    @service()
    class OrderService(RequestScopedBaseService):
        users = autowired(UserAccountService)

        def get_user_orders(self, user_id):
            return self.users.get(user_id).orders

Setup and scanning services. ``config.scan()`` registers views only;
services need ``config.scan_services()``::

    from tet.config import application_factory

    @application_factory(included_features=["services"])
    def main(config):
        config.scan_services("myapp.services")
        config.scan()

Using services in views::

    from tet.services import autowired
    from tet.view import ServiceViews, view_config

    from myapp.services import UserAccountService

    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)

        # route pattern: /user-account/{id:[0-9]+}
        @view_config(route_name="user_account", renderer="json")
        def show(self):
            user = self.users.get(int(self.request.matchdict["id"]))
            return {"username": user.username}

Where ``autowired()`` is not available, such as in root factories and
scripts, look the service up with ``request.find_service(UserAccountService)``.
"""

from pyramid.config import Configurator
from pyramid_di import (  # noqa: F401
    ApplicationScopedBaseService,
    BaseService,
    RequestScopedBaseService,
    autowired,
    service,
)

__all__ = [
    "ApplicationScopedBaseService",
    "BaseService",
    "RequestScopedBaseService",
    "autowired",
    "includeme",
    "service",
]


def includeme(config: Configurator) -> None:
    """Include pyramid_di for dependency injection support."""
    config.include("pyramid_di")
