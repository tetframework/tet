import subprocess
import sys

import pytest

import tet.security
from tet.security import models

TOKEN_AUTH_MODULES = ("jwt", "pyotp", "qrcode", "requests", "tet.security.policy")


def test_core_security_modules_do_not_load_token_authentication():
    # A fresh interpreter: this test process has the token modules loaded already.
    code = (
        "import sys\n"
        "import tet.security.authorization, tet.security.csrf\n"
        f"print(','.join(m for m in {TOKEN_AUTH_MODULES!r} if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""


def test_package_exports_resolve_lazily():
    assert tet.security.TokenMixin is models.TokenMixin
    assert set(tet.security.__all__) <= set(dir(tet.security))


def test_unknown_name_raises_attribute_error():
    with pytest.raises(AttributeError, match="NoSuchName"):
        tet.security.NoSuchName  # noqa: B018


def test_core_security_features_configure():
    # Runs with --noconftest on the oldest supported Pyramid in CI.
    from tet.config import Configurator

    config = Configurator(settings={})
    config.include("tet.security.csrf")
    config.include("tet.security.authorization")
    config.make_wsgi_app()
