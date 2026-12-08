"""Tests write rooms, guests, bookings, calls and emails into the database they run against, and a
running worker would then act on them (for example email "call back" alerts for test calls). So the
suite refuses any database whose name does not end in _test, unless SRINAMO_TESTS_ON_DB names it
explicitly (for a throw-away Compose project, see the README)."""
import os
from urllib.parse import urlparse

import pytest


def pytest_configure(config):
    from app.config import get_settings

    url = get_settings().DATABASE_URL
    name = urlparse(url.replace("+asyncpg", "")).path.lstrip("/")
    if name.endswith("_test") or os.getenv("SRINAMO_TESTS_ON_DB") == name:
        return
    raise pytest.UsageError(
        f"Refusing to run the tests against database '{name}': they create rooms, bookings, calls and "
        "emails there, and a running worker acts on them. Use a throw-away database whose name ends in "
        "_test, or set SRINAMO_TESTS_ON_DB to its name if it really is throw-away."
    )
