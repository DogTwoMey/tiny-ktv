import json
import zipfile

import numpy as np
import pytest
import soundfile as sf

from biliktv.media.production import MixSettings, describe, export_daw_bundle, render_mix, rubberband_available, stem_paths
from biliktv.core.config import Cancelled, Runner
from biliktv.lyrics.subtitles import save_project


def fixture_project(folder, duration=2):
    rate = 44100
    signal = .1 * np.sin(2 * np.pi * 440 * np.arange(round(duration * rate)) / rate)
    sf.write(folder / "audio.wav", np.column_stack((signal, signal)), rate, subtype="FLOAT")
    sf.write(folder / "voice.wav", np.column_stack((signal[:rate], signal[:rate])), rate, subtype="FLOAT")
    return {"version": 1, "title": "Synthetic song", "language": "en", "duration": duration,
            "key": 0, "video": "video.mp4", "audio": "audio.wav", "reference": None, "cues": [],
            "stems": {"source": "audio.wav", "instrumental": "audio.wav", "vocals": "voice.wav"}}


@pytest.mark.parametrize("quality,key,tempo", [("standard", -12, .5), ("standard", 12, 1.5),
                                               ("rubberband", 7, .8), ("rubberband", -5, 1.25)])
def test_real_pitch_tempo_mix_and_exact_frame_count(tmp_path, quality, key, tempo):
    project = fixture_project(tmp_path)
    settings = MixSettings(key=key, tempo=tempo, quality=quality, gains={"instrumental": -6})
    if quality == "rubberband" and not rubberband_available():
        with pytest.raises(ValueError, match="Rubber Band"):
            render_mix(project, tmp_path, tmp_path / "mix.wav", settings)
        assert not (tmp_path / "mix.wav").exists()
        return
    result = render_mix(project, tmp_path, tmp_path / "mix.wav", settings)
    samples, rate = sf.read(result)
    assert sf.info(result).subtype == "PCM_24"
    assert samples.shape == (round(project["duration"] / tempo * rate), 2)
    segment = samples[round(.3 * rate):round(.9 * rate), 0]
    frequency = np.fft.rfftfreq(len(segment), 1 / rate)[np.argmax(abs(np.fft.rfft(segment)))]
    assert abs(frequency - 440 * 2 ** (key / 12)) < 4
    assert np.max(np.abs(samples)) < .12
    with pytest.raises(FileExistsError):
        render_mix(project, tmp_path, result, settings)


def test_daw_bundle_pads_stems_and_transforms_markers_and_click(tmp_path):
    project = fixture_project(tmp_path)
    settings = MixSettings(tempo=.8, bpm=120, beat_offset=.2, click=True,
                           gains={"instrumental": 0, "vocals": -3},
                           markers=[{"time": .4, "label": "Verse"}])
    target = export_daw_bundle(project, tmp_path, tmp_path / "session.zip", settings)
    with zipfile.ZipFile(target) as archive:
        manifest = json.loads(archive.read("session.json"))
        assert manifest["bpm"] == 96
        assert manifest["markers"] == [{"time": .5, "label": "Verse"}]
        wavs = [name for name in archive.namelist() if name.endswith(".wav")]
        assert {"source.wav", "instrumental.wav", "vocals.wav", "mix.wav", "click.wav"} == set(wavs)
        import io
        for name in wavs:
            info = sf.info(io.BytesIO(archive.read(name)))
            assert (info.frames, info.channels, info.samplerate, info.subtype) == (120000, 2, 48000, "PCM_24")
        click, rate = sf.read(io.BytesIO(archive.read("click.wav")))
        assert np.all(click[:round(.25 * rate)] == 0)
        assert np.max(abs(click[round(.25 * rate):round(.3 * rate)])) > .1
        assert "0.500000,Verse" in archive.read("markers.csv").decode("utf-8-sig")


def test_unavailable_stems_and_legacy_capabilities_are_explicit(tmp_path):
    project = fixture_project(tmp_path)
    project.pop("stems")
    save_project(tmp_path / "project.json", project)
    info = describe(tmp_path / "project.json")
    assert not info["can_separate"]
    assert [stem["id"] for stem in info["stems"] if stem["available"]] == ["processed"]
    with pytest.raises(ValueError, match="尚未生成"):
        render_mix(project, tmp_path, tmp_path / "missing.wav", MixSettings(gains={"male": 0}))
    project["stems"] = {"source": "../outside.wav"}
    with pytest.raises(ValueError, match="工程目录"):
        stem_paths(project, tmp_path)


@pytest.mark.parametrize("settings", [{"tempo": float("nan")}, {"key": True}, {"gains": {}}, {"gains": {"vocals": float("inf")}},
                                      {"gains": {"anything": 0}}, {"sample_rate": 1234}])
def test_production_settings_reject_invalid_filters(settings):
    with pytest.raises(ValueError):
        MixSettings(**settings)


def test_cancellation_and_missing_rubberband_publish_nothing(tmp_path, monkeypatch):
    project = fixture_project(tmp_path)
    runner = Runner()
    runner.cancelled.set()
    with pytest.raises(Cancelled):
        render_mix(project, tmp_path, tmp_path / "cancelled.wav", MixSettings(), runner)
    monkeypatch.setattr("biliktv.media.production.rubberband_available", lambda: False)
    assert MixSettings().quality == "standard"
    save_project(tmp_path / "project.json", project)
    assert describe(tmp_path / "project.json")["mix_defaults"]["quality"] == "standard"
    with pytest.raises(ValueError, match="Rubber Band"):
        render_mix(project, tmp_path, tmp_path / "unavailable.wav", MixSettings(quality="rubberband"))
    assert not list(tmp_path.glob(".*.part.wav"))


def test_separator_preserves_float_writing_and_records_quality_configuration(tmp_path, monkeypatch):
    from types import SimpleNamespace
    pytest.importorskip("torch")
    sep_mod = pytest.importorskip("audio_separator.separator")
    from biliktv.media.separate import create_separator
    captured = {}
    def factory(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(check_ffmpeg_installed=lambda: None)
    monkeypatch.setattr(sep_mod, "Separator", factory)
    create_separator(tmp_path, tmp_path, SimpleNamespace(type="cpu"), "quality")
    assert captured["use_soundfile"] is True
    assert captured["mdx_params"]["enable_denoise"] is True
    assert captured["mdxc_params"]["overlap"] == 4


@pytest.mark.parametrize("source", [None, "import", "online", "video"])
def test_keep_project_retains_source_and_can_reopen_without_lyrics(tmp_path, monkeypatch, source):
    from biliktv.media.pipeline import make_ktv
    from biliktv.lyrics.subtitles import load_project
    project = fixture_project(tmp_path)
    runner = Runner()
    video = tmp_path / "source.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=2",
                  "-i", tmp_path / "audio.wav", "-c:v", "libx264", "-c:a", "aac", video)
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    monkeypatch.setattr("biliktv.media.pipeline.separator_command", lambda *_: pytest.fail("Manual projects do not need inference"))
    monkeypatch.setattr("biliktv.media.pipeline.transcription_command", lambda *_: pytest.fail("Only transcription needs Whisper"))
    options = {"source": source, "language": "en", "model": "small"} if source else None
    path = make_ktv(1, "none", 0, tmp_path / "projects", lambda _: None,
                    local_video=video, keep_project=True, subtitle_options=options)
    saved = load_project(path)
    assert not saved["cues"] and (path.parent / saved["stems"]["source"]).is_file()
    assert sf.info(path.parent / saved["stems"]["source"]).channels == 2
    assert describe(path)["can_separate"]


@pytest.mark.parametrize("cancel", [False, True])
def test_media_ready_exposes_only_lyric_metadata_before_separation(tmp_path, monkeypatch, cancel):
    from types import SimpleNamespace
    from biliktv.media.pipeline import make_ktv

    runner = Runner()
    video = tmp_path / "source.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=size=160x90:rate=10:duration=1.5",
                  "-f", "lavfi", "-i", "anullsrc=duration=2", "-c:v", "libx264", "-c:a", "aac", video)
    meta = {"title": "Original", "song": "Track", "artist": "Singer"}
    source = SimpleNamespace(acquire=lambda *_: {**meta, "video": video, "audio": video, "duration": 3})
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    calls = []

    def ready(fields, duration):
        calls.append((fields, duration))
        if cancel:
            runner.cancelled.set()

    def separate(*_):
        assert calls == [(meta, 1.5)]
        raise RuntimeError("separator stopped")

    monkeypatch.setattr("biliktv.media.pipeline.separator_command", separate)
    with pytest.raises(Cancelled if cancel else RuntimeError, match="已取消" if cancel else "separator stopped"):
        make_ktv(1, "all", 0, tmp_path / "projects", lambda _: None, runner, source_provider=source,
                 subtitle_options={"source": "online", "singer_mode": "off"}, on_media_ready=ready)
    assert calls == [(meta, 1.5)]
    assert not list((tmp_path / ".work").iterdir())


def test_preview_starts_at_requested_source_position_and_preserves_beats(tmp_path):
    project = fixture_project(tmp_path, 4)
    settings = MixSettings(tempo=.5, bpm=120, beat_offset=.2, click=True)
    target = render_mix(project, tmp_path, tmp_path / "preview.wav", settings, start=1, length=.4)
    assert sf.info(target).frames == 38400
    with pytest.raises(ValueError, match="起点"):
        render_mix(project, tmp_path, tmp_path / "bad.wav", settings, start=4)


def test_reseparation_preserves_custom_tracks_and_prior_files(tmp_path):
    from biliktv.media.production import separate_project
    project = fixture_project(tmp_path)
    project["stems"]["drums"] = "voice.wav"
    before = (tmp_path / project["audio"]).read_bytes()
    class SeparatorRunner(Runner):
        def run(self, args, env=None):
            from pathlib import Path
            import shutil
            work = Path(args[-2])
            for name in ("instrumental", "vocals", "male", "female", "processed"):
                shutil.copy2(tmp_path / "audio.wav", work / f"{name}.wav")
            (work / "inference.json").write_text(json.dumps({"device": "cuda", "stages": []}))
    project["singer_analysis"] = {"assigned": 2, "stem_by_singer": {"male-1": "female"}}
    updated = separate_project(project, tmp_path, "male", SeparatorRunner())
    assert updated["singer_analysis"] == {"assigned": 2}
    assert project["singer_analysis"]["stem_by_singer"] == {"male-1": "female"}
    assert updated["stems"]["drums"] == "voice.wav"
    assert (tmp_path / updated["audio"]).is_file()
    assert project["audio"] == "audio.wav" and (tmp_path / project["audio"]).read_bytes() == before
    assert "male" not in project["stems"] and updated["inference"]["device"] == "cuda"

    class HarmonySeparatorRunner(Runner):
        def run(self, args, env=None):
            from pathlib import Path
            import shutil
            assert args[-3:] == ["standard", "karaoke", "harmony"]
            work = Path(args[-5])
            for name in ("instrumental", "vocals", "harmony", "processed"):
                shutil.copy2(tmp_path / "audio.wav", work / f"{name}.wav")
            (work / "inference.json").write_text(json.dumps({"device": "cuda", "split_harmony": True, "stages": []}))

    updated["singer_analysis"]["stem_by_singer"] = {"male-1": "female"}
    with_harmony = separate_project(updated, tmp_path, "harmony", HarmonySeparatorRunner(), model_id="karaoke", split_harmony=True)
    assert "harmony" in with_harmony["stems"]
    assert (tmp_path / with_harmony["stems"]["harmony"]).is_file()
    assert with_harmony["stems"]["male"] == updated["stems"]["male"]
    assert with_harmony["singer_analysis"] == updated["singer_analysis"]


def test_video_export_with_tempo_uses_transformed_audio_and_timeline(tmp_path):
    import av
    from biliktv.media.pipeline import render
    project = fixture_project(tmp_path)
    runner = Runner()
    video = tmp_path / "video.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=2",
                  "-c:v", "libx264", video)
    mix = render_mix(project, tmp_path, tmp_path / "mix.wav", MixSettings(tempo=.8))
    output = render(video, mix, tmp_path / "result.mp4", 0, runner, tempo=.8, sample_rate=48000)
    with av.open(output) as media:
        assert abs(media.duration / 1_000_000 - 2.5) < .11
        assert media.streams.audio[0].sample_rate == 48000


def test_studio_production_retimes_duet_lyrics_and_twelve_second_media_once(tmp_path, monkeypatch):
    import av
    from biliktv.core.studio import Studio
    from biliktv.lyrics import subtitles as subtitles
    project = fixture_project(tmp_path, 12)
    project["subtitle_style"] = {"mode": "karaoke", "font_size": 32, "color": "#FFD54F", "bottom": 90,
                                  "next_line": False, "countdown": False}
    project["cues"] = [{"start": 3, "end": 6, "role": role, "reviewed": True,
                        "tokens": [{"text": text, "ruby": ""}],
                        "words": [{"text": text, "start": 3, "end": 6}]}
                       for role, text in (("male", "Hello"), ("female", "World"))]
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=10:duration=12",
                  "-c:v", "libx264", tmp_path / "video.mp4")
    path = tmp_path / "project.json"
    save_project(path, project)
    snapshots = []
    original_writer = subtitles.write_ass
    def write_ass(snapshot, target, **options):
        snapshots.append(snapshot)
        return original_writer(snapshot, target, **options)
    monkeypatch.setattr(subtitles, "write_ass", write_ass)
    studio = Studio(tmp_path / "studio")
    try:
        asset = studio.register(path)
        job = studio.produce(asset["id"], {"format": "video", "burn_subtitles": True,
                                           "mix": {"key": 4, "tempo": .75, "sample_rate": 48000}})
        studio.futures[job["id"]][0].result(timeout=60)
        final = studio.get("job", job["id"])
        assert final["status"] == "completed", final
        output = studio.get("asset", final["asset_id"])["path"]
        with av.open(output) as media:
            assert abs(media.duration / 1_000_000 - 16) < .11
            assert media.streams.audio[0].sample_rate == 48000
            frames = list(media.decode(video=0))
            before = min(frames, key=lambda frame: abs(frame.time - 2)).to_ndarray(format="rgb24")
            active = min(frames, key=lambda frame: abs(frame.time - 5)).to_ndarray(format="rgb24")
            assert np.count_nonzero(np.any(before != active, axis=2)) > 100
        assert snapshots[0]["duration"] == 16
        assert [(cue["role"], cue["start"], cue["end"]) for cue in snapshots[0]["cues"]] == [
            ("male", 4, 8), ("female", 4, 8)]
        decoded = tmp_path / "decoded.wav"
        runner.ffmpeg("-i", output, "-vn", "-ac", "1", decoded)
        audio, rate = sf.read(decoded)
        segment = audio[2*rate:3*rate]
        # NOTE: Rubber Band can split the shifted sine into two close spectral peaks.
        bins = np.fft.rfftfreq(len(segment), 1 / rate)
        power = abs(np.fft.rfft(segment * np.hanning(len(segment)))) ** 2
        peak = np.abs(bins - bins[power.argmax()]) <= 20
        frequency = np.average(bins[peak], weights=power[peak])
        assert abs(frequency - 440 * 2 ** (4/12)) < 3
    finally:
        studio.close()
