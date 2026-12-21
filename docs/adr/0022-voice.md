# 22. Voice: LiveKit and Cartesia on top of the intake

Date: 2026-12-21 · Status: accepted (M4 part 5 of ADR 19)

## Context

Spec §7.3 describes the Voice Agent:

- LiveKit Agents, with a speech-to-text → LLM → text-to-speech pipeline.
- The API issues the room token to a signed-in user.
- A consent notice when the call starts, and the transcript stored with the Work Item.

ADR 19 made voice a channel of the intake, not a second brain. The owner chose Cartesia,
through an API key on its free tier, for both speech-to-text and text-to-speech.

## Decision

### LiveKit server

- 1.14.1, pinned by digest, in Compose.
- Host networking, bound to 127.0.0.1 by `platform/livekit/livekit.yaml`: WebRTC through
  Docker's port mapping is fragile.
- Ports: 17880 (signalling) and 17881 (TCP). All the audio goes through one UDP port, 17882.
- The keys come from `.env` (`scripts/bootstrap-env.sh`).

### The API

**`POST /voice/sessions`** (a client) does what the chat does, plus a room:

- It opens an intake session.
- It creates the room `intake-<session>`.
- It returns a LiveKit token to join it. The token also dispatches the worker by name
  (`sfai-intake`), with metadata: the session id, the greeting (the consent notice first)
  and a voice token.

**The voice token** is an HS256 JWT signed with `SFAI_VOICE_TOKEN_SECRET`, with audience
`sfai-voice`. It names one session, one client and one tenant, and lasts an hour.

**`POST /voice/sessions/{id}/turns`** takes only that token, only for its own session. It
runs the same turn as the chat (`take_turn`), so the conversation, the read-back, the
confirmation and the Work Item are the intake's.

### The worker (`agents/voice`, `make voice`)

- LiveKit Agents 1.9.6.
- **Speech:** Cartesia Ink for speech-to-text and Cartesia Sonic 3 for text-to-speech,
  with the Spanish voice "Ximena" (`SFAI_VOICE_TTS_VOICE` changes it). Silero detects when
  someone speaks.
- **No LLM of its own.** When the client finishes speaking, the transcript goes to the
  turns endpoint and the reply is spoken.
- **A reply slower than 3 s** is preceded by "Un momento, lo anoto.": the proposal takes
  20–40 s on Qwen4.
- **After the confirmation** it says goodbye and takes no more turns.

**Everything about turns is local and explicit:**

- Voice-activity turn detection.
- A turn ends after 1.2 s of silence.
- What the client says over the greeting is kept.
- No preemptive replies.

Left to its defaults, the first real call tried to send the audio to LiveKit Cloud's turn
and interruption detectors (rejected with 401: no account). People pause between sentences,
and with the default 0.5 s, sentences were split into separate turns.

### The portal

`/call` ("Hablar"):

- It asks for the room, joins it with `livekit-client` and turns the microphone on.
- It plays the assistant's audio.
- It shows the transcript by reading the intake session every 2 s.
- On confirmation it links the Work Item and hangs up.

### The simulated caller

`sfai-voice-caller` tries a real call without a microphone:

1. It opens a call through the API as a client.
2. Each of its lines is spoken by Cartesia, in another voice, and sent as the microphone's
   audio.
3. It waits for the reply in the session.

## Consequences

- **The audio's path:** Cartesia receives the call's audio and the replies' text. LiveKit
  stays on this machine.
- **The transcript:** the intake session's messages, which become the Work Item's
  conversation.
- **Audio is not stored:** there is nothing to expire, so the spec's 30-day TTL has no
  object.
- **The voice token:** the browser can read it in its own LiveKit token's metadata. It can
  only post turns to the client's own session, which the chat already allows.
- **What was checked:**
  - Tests, for the API's tokens, scope and settings.
  - Tests, for the worker with a fake API and session: the consent, turns, a slow reply, an
    error, the goodbye and silence.
  - **A real call on Qwen4**, with the simulated caller, after the fixes above:
    - Three spoken lines became three complete turns. Only a few words were lost in
      transcription, such as "Hola" at the start.
    - On turn 3 the assistant read a proposal with 5 faithful criteria.
    - Replies took about 10 s, and 41 s for the proposal, which the new "Un momento" covers.
    - No call was confirmed: the confirmation path is the chat's, already tested.
- **Not done yet:**
  - The portal's call page has not been tried with a real microphone.
  - The transcript in the portal is polled, not pushed.
  - The worker runs on the host (`make voice`), not in Compose.
  - Cartesia's free tier has a credit cap (20 000).
