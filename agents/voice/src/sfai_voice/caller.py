"""`sfai-voice-caller`: a simulated caller, to try a real call without a microphone (ADR 22).

It opens a call through the API as a client would, joins the LiveKit room, and says its
lines: each one is spoken by Cartesia (another voice) and sent as the microphone's audio.
After each line it waits for the intake's reply in the session, and for it to be spoken.
It uses Cartesia credits (its own lines, and the worker's speech and transcription) and the
intake's model: ask before running it. Needs the API, LiveKit and `make voice`.
"""

import argparse
import asyncio
import os
import time

import httpx
from livekit import rtc

RATE = 24000
FRAME = RATE // 50  # 20 ms
CALLER_VOICE = "2fc4f1ec-bfd0-46f1-8e6d-d4279eaaf838"  # Cartesia's "Mateo", es
LINES = [
    "Hola. Tengo un problema con la lista de tableros: no sé en qué orden aparecen.",
    "Quiero poder ordenarla por nombre o por el último que modifiqué, y elegir entre los dos.",
    "Sí, un menú arriba de la lista. Que se acuerde de lo que elegí. Por defecto, el último "
    "modificado primero.",
    "Sí, está bien así.",
]


async def speech(http: httpx.AsyncClient, text: str) -> bytes:
    """16-bit PCM at 24 kHz, mono."""
    r = await http.post(
        "https://api.cartesia.ai/tts/bytes",
        headers={"X-API-Key": os.environ["CARTESIA_API_KEY"], "Cartesia-Version": "2025-04-16"},
        json={
            "model_id": "sonic-3",
            "transcript": text,
            "voice": {"mode": "id", "id": CALLER_VOICE},
            "language": "es",
            "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": RATE},
        },
        timeout=60,
    )
    r.raise_for_status()
    return r.content


async def say(source: rtc.AudioSource, pcm: bytes) -> None:
    """Send the audio at real-time pace, then a second and a half of silence (end of turn)."""
    pcm += b"\0\0" * int(RATE * 1.5)
    for i in range(0, len(pcm), FRAME * 2):
        chunk = pcm[i : i + FRAME * 2].ljust(FRAME * 2, b"\0")
        await source.capture_frame(rtc.AudioFrame(chunk, RATE, 1, FRAME))


async def main_async(api_url: str, token: str, repo: str, lines: list[str]) -> None:
    async with (
        httpx.AsyncClient(
            base_url=api_url, headers={"Authorization": f"Bearer {token}"}, timeout=60
        ) as api,
        httpx.AsyncClient() as tts,
    ):
        call = (await api.post("/voice/sessions", json={"repo": repo})).raise_for_status().json()
        sid = call["session"]["id"]
        print(f"session {sid}, room {call['room']}", flush=True)
        room = rtc.Room()
        await room.connect(call["url"], call["token"])
        source = rtc.AudioSource(RATE, 1)
        track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        await room.local_participant.publish_track(track, options)
        await asyncio.sleep(8)  # the worker joins and says the greeting
        try:
            for line in lines:
                before = len((await api.get(f"/intake/sessions/{sid}")).json()["messages"])
                print(f"\ncaller> {line}", flush=True)
                start = time.monotonic()
                await say(source, await speech(tts, line))
                while True:  # the transcript reaches the intake, which answers
                    await asyncio.sleep(1)
                    session = (await api.get(f"/intake/sessions/{sid}")).json()
                    if len(session["messages"]) >= before + 2:
                        break
                    if time.monotonic() - start > 180:
                        print("(no reply in 3 minutes)")
                        return
                heard, reply = session["messages"][-2:]
                print(f"  transcribed> {heard['text']}", flush=True)
                print(f"agent ({time.monotonic() - start:.0f}s)> {reply['text']}", flush=True)
                await asyncio.sleep(3 + len(reply["text"]) / 15)  # let the reply be spoken
                if session["state"] == "confirmed":
                    print(f"\nconfirmed: Work Item {session['workitem_id']}")
                    await asyncio.sleep(6)  # the goodbye
                    return
        finally:
            await room.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:18000")
    parser.add_argument("--repo", default="r-baggioII/whiteabord")
    parser.add_argument("--line", action="append", help="what the caller says; repeatable")
    args = parser.parse_args()
    token = os.environ.get("SFAI_TOKEN")
    if not token:
        raise SystemExit("set SFAI_TOKEN to a client token (make token)")
    asyncio.run(main_async(args.api, token, args.repo, args.line or LINES))
