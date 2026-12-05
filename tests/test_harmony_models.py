"""Check external chord-model wiring without acquiring or running checkpoints."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from biliktv.harmony.external import CHORDFORMER_WEIGHTS, model_status, parse_lab, recognize
from biliktv.harmony.harmony_model_worker import parse_labels


def test_crema_observations_keep_confidence_and_boundaries(tmp_path):
    from biliktv.harmony.external import parse_crema, wsl_path

    assert wsl_path("C:\\Users\\Mey\\song name.wav") == "/mnt/c/Users/Mey/song name.wav"
    path = tmp_path / "crema.json"
    observations = [{"start": .2, "end": 1., "root": 0, "quality": "maj", "confidence": .6},
                    {"start": 1., "end": 2.08, "root": 0, "quality": "maj", "confidence": .8,
                     "symbol": "C:maj/3", "bass": 4}]
    path.write_text(json.dumps(observations), encoding="utf-8")
    segments = parse_crema(path, 2.)
    assert [(s["start"], s["end"], s["confidence"]) for s in segments] == [(0., .2, 0.), (.2, 1., .6), (1., 2., .8)]
    assert segments[-1]["symbol"] == "C:maj/3" and segments[-1]["bass"] == 4
    for update in ({"confidence": float("nan")}, {"confidence": 1.1}, {"start": .5}, {"end": float("inf")}):
        path.write_text(json.dumps([observations[0], {**observations[1], **update}]), encoding="utf-8")
        with pytest.raises(ValueError):
            parse_crema(path, 2.)
from biliktv.core.config import Runner


@pytest.mark.parametrize("identifier,family,checkpoint", [
    ("chordmini-btc", "chordmini", "btc_model_best.pth"),
    ("chordmini-chordnet", "chordmini", "2e1d_model_best.pth"),
    ("chordformer", "chordformer", None),
])
def test_external_model_invocation_uses_separate_checkout(tmp_path, monkeypatch, identifier, family, checkpoint):
    root = tmp_path / family
    python = root / "python.exe"
    needed = ([root / "src/evaluation/test.py", root / "config/ChordMini.yaml", root / "checkpoints" / checkpoint]
              if checkpoint else [root / "chord_recognition.py", root / "confor_head16.py",
                                  root / "data/submission_chord_list.txt",
                                  *(root / "cache_data" / name for name in CHORDFORMER_WEIGHTS)])
    for path in [python, *needed]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setenv("BILIKTV_" + family.upper() + "_ROOT", str(root))
    monkeypatch.setenv("BILIKTV_" + family.upper() + "_PYTHON", str(python))
    assert model_status()[identifier]["ready"]

    class Runner:
        def check(self):
            pass

        def run(self, command, cwd=None):
            assert command[0] == str(python) and cwd == root
            if command[2] == "parse":
                Path(command[4]).write_text(json.dumps({"N": {"root": None, "quality": "N", "confidence": 0.0}}), encoding="utf-8")
            elif checkpoint:
                assert command[command.index("--checkpoint") + 1] == str(root / "checkpoints" / checkpoint)
                assert command[command.index("--model_type") + 1] == ("BTC" if identifier.endswith("btc") else "ChordNet")
                target = Path(command[command.index("--save_dir") + 1]) / "analysis.lab"
            else:
                assert Path(command[1]).name == "harmony_model_worker.py"
                assert command[2] == "chordformer"
                target = Path(command[-1])
            if command[2] != "parse":
                target.write_text("0 1 N\n", encoding="utf-8")

    segments = recognize(Path("analysis.wav"), 1, identifier, Runner(), lambda _: None)
    assert len(segments) == 1 and segments[0]["quality"] == "N"


def test_missing_or_empty_model_output_is_an_error(tmp_path):
    target = tmp_path / "analysis.lab"
    with pytest.raises(ValueError, match="没有生成"):
        parse_lab(target, 2, {})
    target.touch()
    with pytest.raises(ValueError, match="没有生成"):
        parse_lab(target, 2, {})


def test_harte_extensions_and_inversions_are_kept(tmp_path, monkeypatch):
    target = tmp_path / "analysis.lab"
    target.write_text("0 1 C:9\n1 2 C:maj/3\n", encoding="utf-8")
    calls = []

    def encode(label, reduce_extended_chords=False):
        calls.append(reduce_extended_chords)
        return 0, [int(i in ([0, 2, 4, 7, 10] if label == "C:9" else [0, 4, 7])) for i in range(12)], 4 if "/3" in label else 0

    chord = SimpleNamespace(encode=encode, split=lambda label: ("C", "9" if label == "C:9" else "maj", set(), "1"))
    monkeypatch.setitem(sys.modules, "mir_eval", SimpleNamespace(chord=chord))
    mapping = tmp_path / "chords.json"
    parse_labels(target, mapping)
    extended, inverted = parse_lab(target, 2, json.loads(mapping.read_text(encoding="utf-8")))
    assert calls == [True, True]
    assert (extended["quality"], extended["symbol"], extended["pitches"]) == (
        "other", "C:9", [0, 2, 4, 7, 10])
    assert (inverted["quality"], inverted["symbol"], inverted["bass"]) == (
        "maj", "C:maj/3", 4)


def test_chordformer_worker_runs_in_isolated_python_process(tmp_path, monkeypatch):
    root = tmp_path / "chordformer"
    for name in ("data/submission_chord_list.txt", *["cache_data/" + item for item in CHORDFORMER_WEIGHTS]):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (root / "confor_head16.py").write_text(
        "def set_specific_gpu(index=5):\n    assert index == 0\nset_specific_gpu()  # upstream device selection\n",
        encoding="utf-8")
    (root / "chord_recognition.py").write_text(
        "import confor_head16\nimport sys\nfrom pathlib import Path\n"
        "Path(sys.argv[2]).write_text('0 1 C:9\\n1 2 C:maj/3\\n', encoding='utf-8')\n",
        encoding="utf-8")
    package = root / "mir_eval"
    package.mkdir()
    (package / "__init__.py").write_text("from . import chord\n", encoding="utf-8")
    (package / "chord.py").write_text(
        "def encode(label, reduce_extended_chords=False):\n"
        "    assert reduce_extended_chords\n"
        "    pitches = (0, 2, 4, 7, 10) if label == 'C:9' else (0, 4, 7)\n"
        "    return 0, [int(i in pitches) for i in range(12)], 4 if '/3' in label else 0\n"
        "def split(label):\n"
        "    return 'C', '9' if label == 'C:9' else 'maj', set(), '3' if '/3' in label else '1'\n",
        encoding="utf-8")
    monkeypatch.setenv("BILIKTV_CHORDFORMER_ROOT", str(root))
    monkeypatch.setenv("BILIKTV_CHORDFORMER_PYTHON", sys.executable)
    monkeypatch.setenv("PYTHONPATH", str(root))
    source = tmp_path / "analysis.wav"
    source.touch()

    segments = recognize(source, 2, "chordformer", Runner(), lambda _: None)
    assert [(part["quality"], part["symbol"], part["bass"]) for part in segments] == [
        ("other", "C:9", None), ("maj", "C:maj/3", 4)]


@pytest.mark.parametrize("identifier,checkpoint,model_type", [
    ("chordmini-btc", "btc_model_best.pth", "BTC"),
    ("chordmini-chordnet", "2e1d_model_best.pth", "ChordNet"),
])
def test_chordmini_worker_preserves_short_chords_and_no_chord(tmp_path, monkeypatch, identifier, checkpoint, model_type):
    root = tmp_path / "chordmini"
    for name in ("config/ChordMini.yaml", "checkpoints/" + checkpoint):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    script = root / "src/evaluation/test.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import argparse\nfrom pathlib import Path\n"
        "parser = argparse.ArgumentParser()\n"
        "for key in ('model_type', 'checkpoint', 'config', 'audio_dir', 'save_dir', 'kernel_size', "
        "'vote_aggregation', 'min_segment_duration'):\n    parser.add_argument('--' + key)\n"
        "for key in ('use_overlap', 'use_gaussian', 'smooth_predictions', 'smooth_logits'):\n"
        "    parser.add_argument('--' + key, action='store_true')\n"
        "args = parser.parse_args()\n"
        f"assert args.model_type == {model_type!r}\n"
        f"assert Path(args.checkpoint).name == {checkpoint!r}\n"
        "assert Path(args.audio_dir).name == 'smoke.wav'\n"
        "assert args.use_overlap and args.use_gaussian and args.smooth_predictions\n"
        "intervals = [(0, 1, 'C'), (1, 1.1, 'G'), (1.1, 2.1, 'C'), (2.1, 2.2, 'N')]\n"
        "lines = [f'{start} {end} {label}\\n' for start, end, label in intervals\n"
        "         if end - start >= float(args.min_segment_duration)]\n"
        "Path(args.save_dir, Path(args.audio_dir).stem + '.lab').write_text(''.join(lines), encoding='utf-8')\n",
        encoding="utf-8")
    package = root / "mir_eval"
    package.mkdir()
    (package / "__init__.py").write_text("from . import chord\n", encoding="utf-8")
    (package / "chord.py").write_text(
        "def encode(label, reduce_extended_chords=False):\n"
        "    return {'C': 0, 'G': 7}[label], [int(i in (0, 4, 7)) for i in range(12)], 0\n"
        "def split(label):\n"
        "    return label, 'maj', set(), '1'\n", encoding="utf-8")
    monkeypatch.setenv("BILIKTV_CHORDMINI_ROOT", str(root))
    monkeypatch.setenv("BILIKTV_CHORDMINI_PYTHON", sys.executable)
    monkeypatch.setenv("PYTHONPATH", str(root))
    source = tmp_path / "smoke.wav"
    source.touch()

    segments = recognize(source, 2.2, identifier, Runner(), lambda _: None)
    assert [(part["start"], part["end"], part["root"], part["quality"]) for part in segments] == [
        (0, 1, 0, "maj"), (1, 1.1, 7, "maj"), (1.1, 2.1, 0, "maj"), (2.1, 2.2, None, "N")]
