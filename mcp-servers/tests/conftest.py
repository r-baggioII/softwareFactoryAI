import importlib
import os
import sys
from collections.abc import Iterator

import pytest

# Set before sfai_api is imported; the same values as apps/api/tests/conftest.py.
os.environ["SFAI_ENVIRONMENT"] = "test"
os.environ["SFAI_DATABASE_URL"] = os.environ.get(
    "SFAI_TEST_DATABASE_URL", "postgresql+psycopg://sfai:sfai@127.0.0.1:15432/sfai_test"
)
os.environ["SFAI_JWT_SECRET"] = "test-secret-that-is-at-least-32-chars"


def _stdlib_platform() -> object:
    found = sys.modules.get("platform")
    if not hasattr(found, "system"):
        sys.modules.pop("platform", None)
        found = importlib.import_module("platform")
    return found


# pytest's importlib mode registers the repo's `platform/` folder as a module named `platform`
# while it collects and runs the Git proxy's tests, and the MCP client's HTTP stack imports
# the standard library's `platform` lazily. Each test here gets the real one back.
STDLIB_PLATFORM = _stdlib_platform()


@pytest.fixture(autouse=True)
def _real_platform_module() -> Iterator[None]:
    saved = sys.modules.get("platform")
    sys.modules["platform"] = STDLIB_PLATFORM  # type: ignore[assignment]
    yield
    if saved is not None:
        sys.modules["platform"] = saved
