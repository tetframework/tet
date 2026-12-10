import typing as tp
import urllib.parse

AUTH_ROUTE_PREFIX = "/api/v1/auth"


def auth_url(*path_segments: str, **query_params: tp.Any) -> str:
    """Build the URL of an auth route: ``auth_url("users", "me", "password")``."""
    path = "/".join([AUTH_ROUTE_PREFIX, *(str(segment) for segment in path_segments)])
    query = {key: value for key, value in query_params.items() if value is not None}
    if query:
        return f"{path}?{urllib.parse.urlencode(query, quote_via=urllib.parse.quote)}"
    return path
