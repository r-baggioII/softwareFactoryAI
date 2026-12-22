"""`sfai-voice-caller`: a simulated caller, to try a real call without a microphone (ADR 22).

It opens a call through the API as a client would, joins the LiveKit room, and says its
lines: each one is spoken by Cartesia (another voice) and sent as the microphone's audio.
After each line it waits for the intake's reply in the session, and for it to be spoken.
With `--record` it saves the call as a stereo WAV (left the caller, right the assistant), and
with `--result` the session and Work Item as JSON: what M4's demo keeps (ADR 23).
It uses Cartesia credits (its own lines, and the worker's speech and transcription) and the
intake's model: ask before running it. Needs the API, LiveKit and `make voice`.
"""

import argparse
import asyncio
import json
import os
import time
import wave
from array import array
from pathlib import Path

import httpx
from livekit import rtc

RATE = 24000
FRAME = RATE // 50  # 20 ms
# The assistant answers every turn within a few seconds, if only with "Un momento": silence
# that long after a line means the line never became a turn.
NOT_HEARD_S = 20
LOUD = 500  # a 16-bit sample above this is speech, not silence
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


class Recording:
    """Both sides of the call, 16-bit PCM at RATE, aligned on the call's clock."""

    def __init__(self) -> None:
        self.start = time.monotonic()
        self.sides: dict[str, bytearray] = {"caller": bytearray(), "agent": bytearray()}
        self.agent_spoke = 0.0  # when the assistant was last heard, on the monotonic clock

    def add(self, side: str, pcm: bytes, now: float | None = None) -> None:
        buf = self.sides[side]
        if not buf:  # a side that starts late starts with silence
            late = (now if now is not None else time.monotonic()) - self.start
            buf.extend(b"\0\0" * max(0, int(late * RATE)))
        buf.extend(pcm)
        if side == "agent" and pcm and max(map(abs, array("h", pcm))) > LOUD:
            self.agent_spoke = now if now is not None else time.monotonic()

    def write(self, path: Path) -> float:
        """A stereo WAV: left the caller, right the agent. Returns its length in seconds."""
        left, right = (array("h", bytes(self.sides[s])) for s in ("caller", "agent"))
        n = max(len(left), len(right))
        left.extend([0] * (n - len(left)))
        right.extend([0] * (n - len(right)))
        both = array("h", [0]) * (2 * n)
        both[0::2], both[1::2] = left, right
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(both.tobytes())
        return n / RATE


class Microphone:
    """Sends audio all through the call: a line when there is one, silence otherwise."""

    def __init__(self, source: rtc.AudioSource, recording: Recording) -> None:
        self.source = source
        self.recording = recording
        self.pending = bytearray()
        self.said: asyncio.Event | None = None

    def next_frame(self) -> bytes:
        if not self.pending:
            return b"\0\0" * FRAME
        chunk = bytes(self.pending[: FRAME * 2]).ljust(FRAME * 2, b"\0")
        del self.pending[: FRAME * 2]
        if not self.pending and self.said:
            self.said.set()
        return chunk

    async def run(self) -> None:
        while True:  # capture_frame waits while the source's queue is full: real-time pace
            chunk = self.next_frame()
            self.recording.add("caller", chunk)
            await self.source.capture_frame(rtc.AudioFrame(chunk, RATE, 1, FRAME))

    async def say(self, pcm: bytes) -> None:
        """Speak a line, then a second and a half of silence (the end of the turn)."""
        self.said = asyncio.Event()
        self.pending.extend(pcm + b"\0\0" * int(RATE * 1.5))
        await self.said.wait()


async def record_agent(track: rtc.Track, recording: Recording) -> None:
    async for event in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
        recording.add("agent", bytes(event.frame.data))


async def main_async(
    api_url: str,
    token: str,
    repo: str,
    lines: list[str],
    record: Path | None = None,
    result: Path | None = None,
) -> None:
    recording = Recording()
    outcome: dict[str, object] = {}
    tasks: list[asyncio.Task[None]] = []
    async with (
        httpx.AsyncClient(
            base_url=api_url, headers={"Authorization": f"Bearer {token}"}, timeout=60
        ) as api,
        httpx.AsyncClient() as tts,
    ):
        call = (await api.post("/voice/sessions", json={"repo": repo})).raise_for_status().json()
        sid = call["session"]["id"]
        print(f"session {sid}, room {call['room']}", flush=True)
        outcome.update(session_id=sid, room=call["room"], state="open", workitem_id=None)
        room = rtc.Room()

        @room.on("track_subscribed")
        def _heard(track: rtc.Track, *_: object) -> None:
            if track.kind == rtc.TrackKind.KIND_AUDIO:
                tasks.append(asyncio.create_task(record_agent(track, recording)))

        await room.connect(call["url"], call["token"])
        recording.start = time.monotonic()
        source = rtc.AudioSource(RATE, 1, queue_size_ms=200)
        microphone = Microphone(source, recording)
        tasks.append(asyncio.create_task(microphone.run()))
        track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        await room.local_participant.publish_track(track, options)
        await asyncio.sleep(8)  # the worker joins and says the greeting
        try:
            for line in lines:
                before = len((await api.get(f"/intake/sessions/{sid}")).json()["messages"])
                print(f"\ncaller> {line}", flush=True)
                start = time.monotonic()
                await microphone.say(await speech(tts, line))
                spoken = time.monotonic()
                heard_it = True
                while True:  # the transcript reaches the intake, which answers
                    await asyncio.sleep(1)
                    session = (await api.get(f"/intake/sessions/{sid}")).json()
                    if len(session["messages"]) >= before + 2:
                        break
                    quiet = recording.agent_spoke < spoken
                    if quiet and time.monotonic() - spoken > NOT_HEARD_S:
                        heard_it = False  # the line never reached the intake: say the next one
                        break
                    if time.monotonic() - start > 180:
                        print("(no reply in 3 minutes)")
                        return
                if not heard_it:
                    print(f"  (not heard in {NOT_HEARD_S} s)", flush=True)
                    continue
                heard, reply = session["messages"][-2:]
                print(f"  transcribed> {heard['text']}", flush=True)
                print(f"agent ({time.monotonic() - start:.0f}s)> {reply['text']}", flush=True)
                outcome.update(state=session["state"], workitem_id=session.get("workitem_id"))
                await asyncio.sleep(3 + len(reply["text"]) / 15)  # let the reply be spoken
                if session["state"] == "confirmed":
                    print(f"\nconfirmed: Work Item {session['workitem_id']}")
                    await asyncio.sleep(6)  # the goodbye
                    return
        finally:
            for task in tasks:
                task.cancel()
            await room.disconnect()
            if record:
                print(f"recording: {record} ({recording.write(record):.0f} s)", flush=True)
            if result:
                result.write_text(json.dumps(outcome, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:18000")
    parser.add_argument("--repo", default="r-baggioII/whiteabord")
    parser.add_argument("--line", action="append", help="what the caller says; repeatable")
    parser.add_argument("--lines", type=Path, help="a file with one line per turn")
    parser.add_argument("--record", type=Path, help="save the call here as a stereo WAV")
    parser.add_argument("--result", type=Path, help="save the session and Work Item here (JSON)")
    args = parser.parse_args()
    token = os.environ.get("SFAI_TOKEN")
    if not token:
        raise SystemExit("set SFAI_TOKEN to a client token (make token)")
    lines = args.line or LINES
    if args.lines:
        lines = [x.strip() for x in args.lines.read_text().splitlines() if x.strip()]
    asyncio.run(main_async(args.api, token, args.repo, lines, args.record, args.result))
