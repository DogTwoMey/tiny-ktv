import io
import zipfile

import numpy as np
import pytest
import soundfile as sf

from biliktv.media.production import MixSettings, export_daw_bundle, render_mix, singer_gain_windows


def test_role_windows_preserve_gaps_and_shared_overlaps():
    project = {"duration": 8, "cues": [
        {"start": 1, "end": 3, "role": "female", "singer_id": "female-1"},
        {"start": 2, "end": 4, "role": "female", "singer_id": "female-2"},
        {"start": 3, "end": 5, "role": "duet"},
        {"start": 6, "end": 7, "role": "male", "singer_id": "male-1"},
    ]}
    mix = MixSettings(singer_gains={"female-1": 0, "female-2": .4})
    assert singer_gain_windows(project, "female", mix) == [(1, 2, 0), (2, 3, .4)]
    assert singer_gain_windows(project, "male", mix) == []
    assert singer_gain_windows(project, "source", mix) == []
    solo = mix.model_copy(update={"singer_solo": ["female-2"]})
    assert singer_gain_windows(project, "female", solo) == [(0, 2, 0), (2, 4, .4), (4, 8, 0)]


def test_removed_solo_identity_does_not_silence_remaining_singers():
    project = {"duration": 4, "cues": [
        {"start": 1, "end": 2, "role": "female", "singer_id": "female-2"},
    ]}
    mix = MixSettings(singer_solo=["female-1"], singer_gains={"female-2": .5})
    assert singer_gain_windows(project, "female", mix) == [(1, 2, .5)]


@pytest.mark.parametrize("start,tempo", [(0, 1), (.5, .5)])
def test_export_applies_role_gain_on_source_clock_before_tempo(tmp_path, start, tempo):
    rate = 48000
    signal = .1 * np.sin(2 * np.pi * 440 * np.arange(4 * rate) / rate)
    sf.write(tmp_path / "female.wav", signal, rate, subtype="FLOAT")
    project = {"duration": 4, "audio": "female.wav", "stems": {"female": "female.wav"}, "cues": [
        {"start": 1, "end": 2, "role": "female", "singer_id": "female-1"},
        {"start": 2, "end": 3, "role": "female", "singer_id": "female-2"},
    ]}
    mix = MixSettings(quality="standard", tempo=tempo, gains={"female": 0},
                      singer_gains={"female-1": 0, "female-2": .5})
    rendered = render_mix(project, tmp_path, tmp_path / "mix.wav", mix, start=start)
    audio, output_rate = sf.read(rendered)
    assert len(audio) == round((4 - start) / tempo * output_rate)

    def amplitude(source_time):
        begin = round((source_time - start) / tempo * output_rate)
        chunk = audio[begin:begin + round(.1 * output_rate)]
        return np.sqrt(np.mean(chunk ** 2))

    assert amplitude(1.3) < 1e-5
    assert .45 < amplitude(2.3) / amplitude(3.3) < .55
    assert amplitude(.7) > .04
    assert .95 < amplitude(.7) / amplitude(3.3) < 1.05


def test_daw_stems_preserve_audio_while_mix_applies_role_controls(tmp_path):
    rate = 48000
    signal = .1 * np.sin(2 * np.pi * 440 * np.arange(2 * rate) / rate)
    sf.write(tmp_path / "female.wav", signal, rate, subtype="FLOAT")
    project = {"title": "Role mix", "duration": 2, "audio": "female.wav",
               "stems": {"female": "female.wav"}, "cues": [
        {"start": 0, "end": 1, "role": "female", "singer_id": "female-1"},
        {"start": 1, "end": 2, "role": "female", "singer_id": "female-2"},
    ]}
    mix = MixSettings(quality="standard", gains={"female": 0},
                      singer_gains={"female-1": 0}, singer_solo=["female-2"])
    bundle = export_daw_bundle(project, tmp_path, tmp_path / "stems.zip", mix)
    with zipfile.ZipFile(bundle) as archive:
        stem, _ = sf.read(io.BytesIO(archive.read("female.wav")))
        mixed, _ = sf.read(io.BytesIO(archive.read("mix.wav")))
    assert np.sqrt(np.mean(stem[rate // 4:rate // 2] ** 2)) > .04
    assert np.max(abs(mixed[rate // 4:rate // 2])) < 1e-5
    assert np.sqrt(np.mean(mixed[rate + rate // 4:rate + rate // 2] ** 2)) > .04


def test_role_export_handles_the_ten_thousand_lyric_limit(tmp_path):
    rate, count = 48000, 10000
    sf.write(tmp_path / "female.wav", np.full(2 * rate, .1), rate, subtype="FLOAT")
    project = {"duration": 2, "audio": "female.wav", "stems": {"female": "female.wav"}, "cues": [
        {"start": index / 5000, "end": (index + .5) / 5000,
         "role": "female", "singer_id": "female-1"} for index in range(count)
    ]}
    mix = MixSettings(quality="standard", gains={"female": 0}, singer_gains={"female-1": .5})
    rendered = render_mix(project, tmp_path, tmp_path / "mix.wav", mix)
    audio, output_rate = sf.read(rendered)
    assert len(audio) == 2 * output_rate
    assert np.isfinite(audio).all()
    assert .04 < np.max(abs(audio)) <= .11


@pytest.mark.parametrize("controls", [
    {"singer_gains": {"female-1": float("nan")}},
    {"singer_gains": {"female-1": 1.01}},
    {"singer_gains": {"female-1": -.01}},
    {"singer_gains": {"source": 0}},
    {"singer_solo": ["female-0"]},
])
def test_role_controls_validate_untrusted_recipe(controls):
    with pytest.raises(ValueError):
        MixSettings(**controls)
