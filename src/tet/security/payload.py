"""Reading a JSON request body that may be anything at all.

``request.json_body`` raises on a body that is not JSON and returns whatever
the client sent otherwise: a list, a number, ``null``, an object whose
``password`` is a number.  Code that goes on to call ``body["password"]`` or
to hash the value then fails with an error of its own, and the client gets a
``500`` for a request that was simply malformed.

The functions here answer such a request with ``400`` instead.  The auth views
read their bodies with them, and a login callback should too.
"""

import typing as tp

from pyramid.httpexceptions import HTTPBadRequest
from pyramid.request import Request

__all__ = ["bad_request", "json_object", "string_field"]

NOT_JSON_MESSAGE = "The request body is not valid JSON."
NOT_AN_OBJECT_MESSAGE = "The request body must be a JSON object."


def bad_request(message: str) -> HTTPBadRequest:
    """Return a ``400`` response with *message* in the JSON body the auth views answer with."""
    return HTTPBadRequest(json_body={"message": message})


def json_object(request: Request) -> dict[str, tp.Any]:
    """Return the JSON object in the body of *request*.

    Raises :class:`~pyramid.httpexceptions.HTTPBadRequest` when the body is
    empty, is not UTF-8, is not JSON, or is JSON but not an object.
    """
    try:
        body = request.json_body
    except ValueError as e:  # json.JSONDecodeError and UnicodeDecodeError
        raise bad_request(NOT_JSON_MESSAGE) from e
    if not isinstance(body, dict):
        raise bad_request(NOT_AN_OBJECT_MESSAGE)
    return body


@tp.overload
def string_field(
    body: tp.Mapping[str, tp.Any], name: str, *, required: tp.Literal[True] = True
) -> str: ...


@tp.overload
def string_field(
    body: tp.Mapping[str, tp.Any], name: str, *, required: bool
) -> tp.Optional[str]: ...


def string_field(
    body: tp.Mapping[str, tp.Any], name: str, *, required: bool = True
) -> tp.Optional[str]:
    """Return the string in field *name* of *body*.

    Raises :class:`~pyramid.httpexceptions.HTTPBadRequest` when the field
    holds anything but a string.  A field that is absent or ``null`` is a bad
    request too, unless *required* is false: then it is ``None``.
    """
    value = body.get(name)
    if value is None:
        if required:
            raise bad_request(f"Missing required field: {name}.")
        return None
    if not isinstance(value, str):
        raise bad_request(f"Field {name} must be a string.")
    return value
