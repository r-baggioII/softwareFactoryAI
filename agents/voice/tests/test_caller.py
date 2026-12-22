"""The simulated caller's recording, without LiveKit or Cartesia."""

import asyncio
import wave
from array import array

from sfai_voice.caller import FRAME, RATE, Microphone, Recording


def test_recording_aligns_a_late_side_and_writes_stereo(tmp_path) -> None:
    rec = Recording()
    rec.add("caller", array("h", [100] * RATE).tobytes(), now=rec.start)  # 1 s
    rec.add("agent", array("h", [-7] * (RATE // 2)).tobytes(), now=rec.start + 0.25)
    seconds = rec.write(tmp_path / "call.wav")

    assert seconds == 1.0
    with wave.open(str(tmp_path / "call.wav")) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (2, 2, RATE)
        samples = array("h", wav.readframes(wav.getnframes()))
    left, right = samples[0::2], samples[1::2]
    assert set(left) == {100}
    late = RATE // 4
    assert set(right[:late]) == {0}
    assert set(right[late : late + RATE // 2]) == {-7}
    assert set(right[late + RATE // 2 :]) == {0}  # padded to the caller's length


def test_microphone_sends_silence_then_the_line_then_silence() -> None:
    mic = Microphone(source=None, recording=Recording())  # type: ignore[arg-type]
    assert mic.next_frame() == b"\0\0" * FRAME

    async def speak() -> None:
        line = array("h", [5] * (FRAME + 10)).tobytes()
        task = asyncio.create_task(mic.say(line))
        await asyncio.sleep(0)
        frames = [mic.next_frame()]
        while not task.done():
            frames.append(mic.next_frame())
            await asyncio.sleep(0)
        sent = array("h", b"".join(frames))
        assert list(sent[: FRAME + 10]) == [5] * (FRAME + 10)
        assert set(sent[FRAME + 10 :]) == {0}
        assert len(sent) >= FRAME + 10 + int(RATE * 1.5)  # the end-of-turn silence
        assert all(len(f) == FRAME * 2 for f in frames)

    asyncio.run(speak())
    assert mic.next_frame() == b"\0\0" * FRAME


def test_recording_knows_when_the_agent_last_spoke() -> None:
    rec = Recording()
    rec.add("agent", b"\0\0" * FRAME, now=rec.start + 1)
    assert rec.agent_spoke == 0.0  # silence is not speech
    rec.add("agent", array("h", [0, 4000] * (FRAME // 2)).tobytes(), now=rec.start + 2)
    assert rec.agent_spoke == rec.start + 2
