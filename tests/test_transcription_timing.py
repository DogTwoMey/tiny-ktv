import json
from types import SimpleNamespace
import pytest


def test_chinese_draft_uses_acoustic_word_boundaries_and_keeps_review_pending(tmp_path, monkeypatch):
    stable_whisper = pytest.importorskip("stable_whisper")
    import soundfile
    from biliktv.lyrics import alignment as transcribe
    monkeypatch.setattr(transcribe, "prepare_model", lambda _: (tmp_path / "model.pt", "digest"))
    monkeypatch.setattr("biliktv.media.separate.select_device", lambda: (SimpleNamespace(type="cpu"), "CUDA unavailable"))
    monkeypatch.setattr(soundfile, "info", lambda _: SimpleNamespace(duration=40))
    def recognize(source, **options):
        assert options["word_timestamps"] is True and options["vad"] is False
        assert options["regroup"] is False and options["language"] == "zh"
        return SimpleNamespace(to_dict=lambda: {"language": "zh", "segments": [
            {"text": "春风来了", "start": 32.1, "end": 35.2,
             "words": [{"word": "春风来了", "start": 32.1, "end": 35.2, "probability": .9}]}]})
    monkeypatch.setattr(stable_whisper, "load_model", lambda *a, **k: SimpleNamespace(transcribe=recognize))
    target = tmp_path / "draft.json"
    transcribe.transcribe("fixture.wav", target, language="zh")
    draft = json.loads(target.read_text(encoding="utf-8"))
    cue = draft["cues"][0]
    assert (cue["start"], cue["end"]) == (32.1, 35.2)
    assert cue["tokens"] == [{"text": "春风来了", "ruby": ""}]
    assert not cue["reviewed"] and draft["generator"]["timing"] == "stable-ts"
