"""Tests for the SQLAlchemy model helpers: the declarative base and the password mixin."""

import pytest
from sqlalchemy import MetaData, String, Unicode
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from tet.sqlalchemy.password import UserPasswordMixin
from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION, declarative_base


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


class UserAccount(UserPasswordMixin, Base):
    __tablename__ = "user_account"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)


class TestUserPasswordMixin:
    def test_password_column(self):
        column = UserAccount.__table__.c.password
        assert isinstance(column.type, Unicode)
        assert column.nullable

    def test_constraint_names_follow_naming_convention(self):
        table = UserAccount.__table__
        assert table.primary_key.name == "pk_user_account"
        unique = {c.name for c in table.constraints if c is not table.primary_key}
        assert unique == {"uq_user_account_username"}

    def test_setting_password_hashes_it(self):
        user = UserAccount(username="praline")
        user.password = "secret123"

        assert user.password != "secret123"
        assert user.validate_password("secret123")
        assert not user.validate_password("wrong")

    def test_no_password_never_validates(self):
        user = UserAccount(username="praline")

        assert user.password is None
        assert not user.validate_password("")

    def test_works_with_deprecated_declarative_base(self):
        with pytest.warns(DeprecationWarning):
            LegacyBase = declarative_base()

        class LegacyUser(UserPasswordMixin, LegacyBase):
            __tablename__ = "legacy_user"

            id: Mapped[int] = mapped_column(primary_key=True)

        user = LegacyUser()
        user.password = "secret123"
        assert user.validate_password("secret123")


class TestDeclarativeBase:
    def test_is_deprecated(self):
        with pytest.warns(DeprecationWarning, match="DeclarativeBase"):
            declarative_base()

    def test_uses_default_naming_convention(self):
        with pytest.warns(DeprecationWarning):
            base = declarative_base()

        for key, template in DEFAULT_NAMING_CONVENTION.items():
            assert base.metadata.naming_convention[key] == template

    def test_custom_naming_convention(self):
        convention = {"pk": "primary_%(table_name)s"}
        with pytest.warns(DeprecationWarning):
            base = declarative_base(naming_convention=convention)

        assert base.metadata.naming_convention["pk"] == "primary_%(table_name)s"
