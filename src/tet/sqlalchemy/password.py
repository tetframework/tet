"""
Password hashing mixin for SQLAlchemy user models.

This module provides a mixin class that adds password handling to
SQLAlchemy models. Passwords are hashed with :func:`tet.util.crypt.crypt`
(passlib ``sha256_crypt``).

Example
-------

Creating a user model with password support::

    from sqlalchemy import String
    from sqlalchemy.orm import Mapped, mapped_column
    from tet.sqlalchemy.password import UserPasswordMixin

    class UserAccount(UserPasswordMixin, Base):
        __tablename__ = "user_account"  # "user" is reserved in PostgreSQL

        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(100), unique=True)

Using the password property::

    user = UserAccount(username="john")
    user.password = "secret123"  # Automatically hashed

    # Later, validate password
    if user.validate_password("secret123"):
        print("Password correct!")
"""

from sqlalchemy import Unicode
from sqlalchemy.orm import declared_attr, mapped_column, synonym

from ..util.crypt import crypt, verify


class UserPasswordMixin:
    """
    Mixin that adds password hashing to SQLAlchemy user models.

    Provides a ``password`` property that automatically hashes on set,
    and a :meth:`validate_password` method for verification.
    """

    # Deliberately without a ``Mapped[...]`` annotation.  An annotated attribute
    # is a dataclass field of a ``MappedAsDataclass`` model, and this mixin is
    # not a dataclass: SQLAlchemy 2.1 refuses to map such a model, and 2.0 made
    # the hash a required constructor argument.  Unannotated, the column is
    # mapped all the same and stays out of ``__init__()`` and ``repr()``.
    _password = mapped_column("password", Unicode, nullable=True)

    def _set_password(self, password):
        self._password = crypt(password)

    def _get_password(self):
        """Return the hashed version of the password."""
        return self._password

    def validate_password(self, password):
        """
        Validate a plaintext password against the stored hash.

        :param password: Plaintext password to validate
        :return: True if password matches, False otherwise
        """
        if self._password is None:
            return False

        return verify(password, self._password)

    @declared_attr
    def password(cls):
        """Password property that hashes on set and returns hash on get."""
        return synonym(
            "_password", descriptor=property(cls._get_password, cls._set_password)
        )
