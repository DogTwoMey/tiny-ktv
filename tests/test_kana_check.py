import copy
from pathlib import Path
import pytest

from biliktv.lyrics.kana_check import (KANA, check_project, check_status, cue_signature, decode_ctc,
                               expected_reading, normalize_kana, reading_report)
from biliktv.lyrics.subtitles import load_project, save_project, validate, cue_warning


def project():
    return {"version": 1, "title": "Kana", "language": "ja", "duration": 8, "key": 0,
            "video": "video.mp4", "audio": "audio.wav", "reference": None,
            "cues": [{"start": 2, "end": 5, "tokens": [{"text": "未来", "ruby": "みらい"},
                     {"text": "へ進もう", "ruby": "へすすもう"}], "reviewed": True}]}


def test_acoustic_difference_keeps_special_readings_and_expires_on_edit(tmp_path):
    data = project()
    cue = data["cues"][0]
    original = copy.deepcopy(cue["tokens"])
    cue["kana_check"] = reading_report(cue, "あしたへすすもう")
    assert cue["tokens"] == original
    assert check_status(cue) == "读音差异·待核"
    assert "读音待核" in cue_warning(cue)
    acoustic_signature = cue["kana_check"]["signature"]
    cue["tokens"][0]["ruby"] = "あした"
    assert check_status(cue) == "需重新检查"
    cue["kana_check"]["confirmed_signature"] = cue_signature(cue)
    assert check_status(cue) == "读音已听审"
    assert cue["kana_check"]["signature"] == acoustic_signature
    save_project(tmp_path / "project.json", data)
    restored = load_project(tmp_path / "project.json")
    assert restored == data
    cue["start"] = 2.1
    assert check_status(cue) == "需重新检查"


def test_reading_outcomes_do_not_imply_human_approval():
    cue = project()["cues"][0]
    cue["kana_check"] = reading_report(cue, "ミライ ヘ ススモウ")
    assert check_status(cue) == "识别一致·待听审"
    assert normalize_kana("ｷｮｳ、カレー！") == "きょうかれー"
    assert reading_report(cue, "")["status"] == "empty"
    assert reading_report(cue, "にほんご")["status"] == "unreliable"
    cue["tokens"].append({"text": "Good game", "ruby": ""})
    assert reading_report(cue, "みらいへすすもう")["status"] == "unsupported"
    assert expected_reading(cue).endswith("Good game")


def test_ctc_repeat_blank_and_full_vocabulary():
    assert len(KANA) == 83 and len(set(KANA)) == 83
    assert decode_ctc([0, 1, 1, 0, 1, 2, 2, 0], KANA) == "ああい"


def test_cancelled_worker_keeps_original_project(tmp_path):
    from biliktv.core.config import Cancelled
    original = project()
    before = copy.deepcopy(original)
    (tmp_path / "vocals.wav").touch()
    class Runner:
        def ffmpeg(self, *args):
            Path(args[-1]).touch()
        def run(self, *args, **kwargs):
            raise Cancelled()
    with pytest.raises(Cancelled):
        check_project(original, tmp_path, Runner())
    assert original == before
    assert not list(tmp_path.glob(".kana-check-*"))


def test_worker_serializes_request_and_returns_only_completed_result(tmp_path):
    original = project()
    before = copy.deepcopy(original)
    (tmp_path / "vocals.wav").touch()
    class Runner:
        def ffmpeg(self, *args):
            Path(args[-1]).touch()
        def run(self, args, **kwargs):
            candidate = load_project(args[-2])
            candidate["cues"][0]["kana_check"] = reading_report(candidate["cues"][0], "あしたへすすもう")
            save_project(args[-1], candidate)
        def check(self):
            pass
    result = check_project(original, tmp_path, Runner())
    assert result != original and original == before
    assert check_status(result["cues"][0]) == "读音差异·待核"
    original["language"] = "zh"
    with pytest.raises(ValueError, match="日语"):
        check_project(original, tmp_path, Runner())


@pytest.mark.parametrize("report", [{"status": "invented"}, {"status": "match", "heard": 42}])
def test_invalid_saved_evidence_is_rejected(report):
    data = project()
    data["cues"][0]["kana_check"] = report
    with pytest.raises(ValueError, match="假名"):
        validate(data)
