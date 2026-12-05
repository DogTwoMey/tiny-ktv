import wave

import av
import pytest

from biliktv.core.config import Runner
from biliktv.media.sources import LocalSource


def test_audio_source_provides_video_canvas_without_replacing_audio(tmp_path):
    audio = tmp_path / "practice.wav"
    with wave.open(str(audio), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0\0" * 32000)
    original = audio.read_bytes()
    media = LocalSource(audio, runner=Runner()).acquire(tmp_path)
    assert media["audio"] == audio
    assert audio.read_bytes() == original
    with av.open(str(media["video"])) as container:
        assert container.streams.video[0].width == 1280
        assert len(container.streams.audio) == 0
        assert container.duration / 1_000_000 == pytest.approx(2, abs=.05)
