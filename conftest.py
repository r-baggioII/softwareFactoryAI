"""Shared by every test directory.

pytest's importlib mode names test modules after their path, so the Git proxy's tests under
`platform/` register a module called `platform`, which hides the standard library's. Code
that imports `platform` later (aiohttp, httpx2, attrs) then breaks. The standard library's
module is put back before each collection and each test.
"""

import importlib
import sys
from collections.abc import Iterator

import pytest

_STDLIB_PLATFORM = importlib.import_module("platform")  # loaded before any test module


def _restore() -> None:
    if sys.modules.get("platform") is not _STDLIB_PLATFORM:
        sys.modules["platform"] = _STDLIB_PLATFORM


def pytest_collectstart(collector: pytest.Collector) -> None:
    _restore()


@pytest.fixture(autouse=True)
def _stdlib_platform() -> Iterator[None]:
    _restore()
    yield
