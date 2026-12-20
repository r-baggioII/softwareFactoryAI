"""Per-run MCP tokens (ADR 17): signed by the runner, checked by the MCP servers."""

import time
from uuid import uuid4

import jwt
import pytest
from sfai_api.run_tokens import AUDIENCE, ISSUER, InvalidRunToken, mint, verify
from sfai_schemas import RunClaims

SECRET = "runner-and-mcp-share-this-secret-0000"
CLAIMS = RunClaims(run_id=uuid4(), workitem_id=uuid4(), tenant_id=uuid4(), repo="acme/shop",
                   agent="qa")  # fmt: skip


def test_a_token_round_trips() -> None:
    assert verify(mint(CLAIMS, SECRET, 60), SECRET) == CLAIMS


def test_bad_tokens_are_refused() -> None:
    with pytest.raises(InvalidRunToken):
        verify(mint(CLAIMS, SECRET, 60), "another-secret-of-at-least-32-chars!!")
    with pytest.raises(InvalidRunToken):
        verify(mint(CLAIMS, SECRET, -1), SECRET)  # expired
    with pytest.raises(InvalidRunToken):
        verify("not.a.token", SECRET)
    # An API token (other audience and issuer) is not a run token.
    api = jwt.encode({"sub": "u", "aud": "sfai-api", "iss": "sfai-dev",
                      "exp": int(time.time()) + 60}, SECRET, algorithm="HS256")  # fmt: skip
    with pytest.raises(InvalidRunToken):
        verify(api, SECRET)
    # The right audience and issuer, but not a run's claims.
    odd = jwt.encode({"sub": "x", "aud": AUDIENCE, "iss": ISSUER, "exp": int(time.time()) + 60,
                      "agent": "voice"}, SECRET, algorithm="HS256")  # fmt: skip
    with pytest.raises(InvalidRunToken):
        verify(odd, SECRET)


def test_a_short_secret_is_refused() -> None:
    with pytest.raises(ValueError, match="32 characters"):
        mint(CLAIMS, "short", 60)
