"""
PShell snippet utilities for interactive debugging.

This module provides utilities for running Python snippets in the
Pyramid pshell environment. Snippets are Python files with a ``run()``
function that can be executed interactively.

Example
-------

Configure snippets path in your INI file::

    [app:main]
    tet.snippets = %(here)s/snippets

Create a snippet file ``snippets/create_user.py``::

    def run(username, email):
        from sqlalchemy.orm import Session
        from myapp.models import UserAccount
        session = env["request"].find_service(Session)
        user = UserAccount(username=username, email=email)
        session.add(user)
        return user

Use in pshell::

    >>> snippets.create_user("john", "john@example.com")
    <UserAccount: john>
"""

import glob
import inspect
import os


class SnippetAccess:
    def __init__(self, filename):
        self.filename = filename

    def __call__(self, *args, **kwargs):
        with open(self.filename, "rb") as f:
            content = f.read()

        lcls = {}
        glbls = inspect.stack()[1][0].f_globals
        # Running the developer's own snippet files (from the tet.snippets
        # setting) inside pshell, which already runs arbitrary code, is the
        # point of this helper.
        exec(content, glbls, lcls)  # nosec B102
        return lcls["run"](*args, **kwargs)

    def __repr__(self):
        return f"Snippet: {self.filename}"


def _list_paths(snippet_path):
    for file in glob.glob(os.path.join(snippet_path, "*.py")):
        mod = os.path.splitext(os.path.basename(file))[0]
        yield mod, file


class _Snippets:
    def __init__(self, env):
        self._env = env
        self._snippet_path = self._env["registry"].settings.get("tet.snippets")
        self._snippets = []
        if self._snippet_path:
            for mod, file in _list_paths(self._snippet_path):
                setattr(self, mod, SnippetAccess(file))
                self._snippets.append(mod)

    def __call__(self):
        print("Available snippets:")
        for i in sorted(self._snippets):
            print("  *", i)

    def __repr__(self):
        return "Snippets access. call with () to list snippets"


def Snippets(snippet_path):
    class Snippets(_Snippets):
        pass

    return Snippets(snippet_path)
