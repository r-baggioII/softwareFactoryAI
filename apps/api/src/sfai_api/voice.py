"""Voice calls (spec §7.3, ADR 22): a LiveKit room per intake session.

`POST /voice/sessions` opens an intake session, as the chat does, and a LiveKit room for it.
The browser gets a token to join that room, and the token itself dispatches the voice worker
by name, passing it the session id and a voice token. The worker transcribes what the client
says and posts it to `POST /voice/sessions/{id}/turns` with that voice token, which is good
for that one session, as that one client, for an hour. It speaks the reply.

So voice is only a channel: the conversation, the Spec and the Work Item are the intake's.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from livekit import api as livekit
from pydantic import BaseModel
from sqlalchemy import select

from sfai_api.auth import ClientPrincipal, Principal
from sfai_api.db import DbSession, IntakeSessionRow
from sfai_api.intake import (
    IntakeDep,
    IntakeSession,
    MessageIn,
    Reply,
    SessionCreate,
    open_session,
    take_turn,
)
from sfai_api.orchestration import OrchestratorDep
from sfai_api.settings import Settings, get_settings

router = APIRouter(prefix="/voice/sessions", tags=["voice"])
_bearer = HTTPBearer(auto_error=False)

AUDIENCE = "sfai-voice"
CONSENT = {
    "es": "Esta llamada se transcribe para armar tu pedido.",
    "en": "This call is transcribed to write your request down.",
}


class VoiceSession(BaseModel):
    url: str  # LiveKit, for the browser
    token: str  # to join the room; it also dispatches the voice worker
    room: str
    session: IntakeSession


def mint_voice_token(settings: Settings, session_id: UUID, principal: Principal) -> str:
    if settings.voice_token_secret is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "voice is not configured")
    now = datetime.now(UTC)
    claims = {
        "aud": AUDIENCE,
        "sub": str(principal.user_id),
        "tenant_id": str(principal.tenant_id),
        "intake_session_id": str(session_id),
        "iat": now,
        "exp": now + timedelta(hours=1),
    }
    return jwt.encode(claims, settings.voice_token_secret.get_secret_value(), algorithm="HS256")


def livekit_token(settings: Settings, room: str, principal: Principal, metadata: str) -> str:
    if settings.livekit_api_key is None or settings.livekit_api_secret is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "voice is not configured")
    dispatch = livekit.RoomAgentDispatch(agent_name=settings.voice_agent_name, metadata=metadata)
    return (
        livekit.AccessToken(
            settings.livekit_api_key.get_secret_value(),
            settings.livekit_api_secret.get_secret_value(),
        )
        .with_identity(f"client-{principal.user_id}")
        .with_name("cliente")
        .with_grants(livekit.VideoGrants(room_join=True, room=room))
        .with_room_config(livekit.RoomConfiguration(agents=[dispatch]))
        .with_ttl(timedelta(hours=1))
        .to_jwt()
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def start_call(
    body: SessionCreate,
    principal: ClientPrincipal,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> VoiceSession:
    """An intake session to talk through, and the room to talk in."""
    if settings.voice_token_secret is None or settings.livekit_api_key is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "voice is not configured")
    opened = open_session(body, principal, db, channel="voice")
    session = opened.session
    greeting = f"{CONSENT.get(session.language, CONSENT['en'])} {opened.reply}"
    metadata = json.dumps(
        {
            "intake_session_id": str(session.id),
            "voice_token": mint_voice_token(settings, session.id, principal),
            "greeting": greeting,
            "language": session.language,
        }
    )
    room = f"intake-{session.id}"
    return VoiceSession(
        url=settings.livekit_url,
        room=room,
        session=session,
        token=livekit_token(settings, room, principal, metadata),
    )


def voice_caller(
    session_id: UUID,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    """The voice worker, on behalf of one client, for one session only."""
    if credentials is None or settings.voice_token_secret is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "a voice token is needed")
    try:
        claims: dict[str, Any] = jwt.decode(
            credentials.credentials,
            settings.voice_token_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=AUDIENCE,
            options={"require": ["exp", "sub", "aud", "intake_session_id", "tenant_id"]},
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid voice token") from exc
    if claims["intake_session_id"] != str(session_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this token is for another session")
    return Principal(
        user_id=claims["sub"], tenant_id=claims["tenant_id"], roles=frozenset({"client_requester"})
    )


@router.post("/{session_id}/turns")
async def voice_turn(
    session_id: UUID,
    body: MessageIn,
    caller: Annotated[Principal, Depends(voice_caller)],
    db: DbSession,
    intake: IntakeDep,
    orchestrator: OrchestratorDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Reply:
    """What the client just said, transcribed. The reply is for the worker to speak."""
    row = db.scalar(
        select(IntakeSessionRow).where(
            IntakeSessionRow.id == session_id,
            IntakeSessionRow.tenant_id == caller.tenant_id,
            IntakeSessionRow.user_id == caller.user_id,
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "intake session not found")
    return await take_turn(row, body.text, caller, db, intake, orchestrator, settings)
