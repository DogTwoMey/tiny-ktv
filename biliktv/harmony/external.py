"""Run user-installed chord recognizers and retain their chord spelling."""
import json
import math
import os
import hashlib
import shutil
import tempfile
from pathlib import Path, PureWindowsPath

from ..core.config import DATA_ROOT

# region Model runtime
MODELS = {
    "chordmini-btc": ("chordmini", "btc_model_best.pth"),
    "chordmini-chordnet": ("chordmini", "2e1d_model_best.pth"),
    "chordformer": ("chordformer", None),
    "crema": ("crema", None),
    "structured": ("chordformer", None),
}
CHORDFORMER_WEIGHTS = tuple(f"chordformer_head16(1.0,1.0)_s{i}.best.sdict" for i in range(5))
MODEL_LABELS = {"structured": "结构化和声 · 旋律与节拍", "spectral": "本地频谱分析", "chordmini-btc": "ChordMini · BTC",
                "chordmini-chordnet": "ChordMini · ChordNet", "chordformer": "ChordFormer", "crema": "CREMA"}


def model_root(family):
    """Find a separately prepared upstream checkout without accepting paths from HTTP."""
    override = os.environ.get("BILIKTV_" + family.upper() + "_ROOT")
    return Path(override).expanduser().resolve() if override else DATA_ROOT / ".models" / "harmony" / family


def model_python(family):
    """Use each upstream project's own environment to avoid dependency conflicts."""
    override = os.environ.get("BILIKTV_" + family.upper() + "_PYTHON")
    root = model_root(family)
    if override:
        return Path(override).expanduser().resolve()
    if family == "crema":
        return root / ".venv-linux/bin/python"
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def wsl_path(path):
    value = PureWindowsPath(path)
    if len(value.drive) != 2 or value.drive[1] != ":" or not value.is_absolute():
        raise ValueError("CREMA 的 WSL 环境需要本机磁盘绝对路径")
    return "/mnt/" + value.drive[0].lower() + "/" + "/".join(value.parts[1:])


def crema_command(root, source, target):
    worker = Path(__file__).with_name("harmony_model_worker.py")
    paths = [model_python("crema"), worker, root, Path(source).resolve(), target]
    if os.name == "nt":
        python, script, checkout, audio, output = map(wsl_path, paths)
        return ["wsl.exe", "-d", os.environ.get("BILIKTV_CREMA_WSL_DISTRO", "Ubuntu"), "--exec",
                python, script, "crema", checkout, audio, output]
    python, script, checkout, audio, output = map(str, paths)
    return [python, script, "crema", checkout, audio, output]


def crema_ready(root):
    try:
        ready = json.loads((root / "ready.json").read_text(encoding="utf-8"))
        return (ready["device"] == "GPU:0" and ready["tensorflow"] == "2.21.0"
                and ready["requirements_sha256"] == hashlib.sha256((root / "requirements.lock").read_bytes()).hexdigest()
                and ready["model_sha256"] == hashlib.sha256((root / "training/chords/resources/model.h5").read_bytes()).hexdigest()
                and (os.name != "nt" or shutil.which("wsl.exe") is not None))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def model_status():
    """Report whether official source and checkpoint files exist locally."""
    result = {"spectral": {"label": MODEL_LABELS["spectral"], "ready": True}}
    for identifier, (family, checkpoint) in MODELS.items():
        root = model_root(family)
        if family == "crema":
            needed = [root / "crema/models/chord.py", root / ".venv-linux/pyvenv.cfg",
                      *(root / "training/chords/resources" / name for name in ("model.h5", "model_spec.pkl", "pump.pkl", "version.txt"))]
            result[identifier] = {"label": MODEL_LABELS[identifier],
                                  "ready": all(path.is_file() for path in needed) and crema_ready(root)}
            continue
        if checkpoint:
            needed = [root / "src/evaluation/test.py", root / "config/ChordMini.yaml", root / "checkpoints" / checkpoint]
        else:
            needed = [root / "chord_recognition.py", root / "confor_head16.py", root / "data/submission_chord_list.txt",
                      *(root / "cache_data" / name for name in CHORDFORMER_WEIGHTS)]
        result[identifier] = {"label": MODEL_LABELS[identifier],
                              "ready": all(path.is_file() for path in (*needed, model_python(family)))}
        if identifier == 'structured':
            result[identifier]['ready'] = result[identifier]['ready'] and all(
                (root / 'structure' / name).is_file() for name in ('final0.ckpt', 'ready.json', 'beat-dbn.json'))
    for order, identifier in enumerate(MODEL_LABELS):
        result[identifier]['order'] = order
        result[identifier]['capabilities'] = ['chords', 'key', 'beats', 'pitch'] if identifier == 'structured' else ['chords', 'key']
    return result
# endregion


# region Annotation validation
def recognize_structure(source, rhythm, melody, runner, meter_sections=None):
    if not model_status()['structured']['ready']:
        raise ValueError('结构化和声模型尚未准备，请安装 Beat This!、节拍解码器与 CREPE')
    root = model_root('chordformer')
    with tempfile.TemporaryDirectory(prefix='biliktv-structure-') as temporary:
        output = Path(temporary) / 'analysis.json'
        meter_path = Path(temporary) / 'meter.json'
        meter_path.write_text(json.dumps(meter_sections or []), encoding='utf-8')
        runner.run([str(model_python('chordformer')), str(Path(__file__).with_name('harmony_structure_worker.py')),
                    str(root), str(source), str(output), str(rhythm), str(melody) if melody else '', str(meter_path)], cwd=root)
        if not output.is_file() or output.stat().st_size > 12_000_000:
            raise ValueError('结构化和声没有生成有效结果')
        return json.loads(output.read_text(encoding='utf-8'))


# Run isolated CREPE pitch extraction in the local structure worker environment.
def extract_pitch_trace(source: Path, runner) -> dict:
    if not model_status()['structured']['ready']:
        raise ValueError('音高分析需先准备结构化和声的 CREPE 本地环境')
    root = model_root('chordformer')
    worker = Path(__file__).with_name('pitch_worker.py')
    with tempfile.TemporaryDirectory(prefix='practice-pitch-') as folder:
        output = Path(folder) / 'pitch.json'
        runner.run([str(model_python('chordformer')), str(worker), str(source), str(output)], cwd=root)
        if not output.is_file() or output.stat().st_size > 2_000_000:
            raise ValueError('音高结果缺失或过大')
        return json.loads(output.read_text(encoding='utf-8'))


def parse_lab(path, duration, candidates):
    """Convert ordered model intervals into a complete, bounded song timeline."""
    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("模型没有生成有效的和弦时间轴")
    segments, previous, seen = [], 0.0, False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        seen = True
        parts = line.split(maxsplit=2)
        if len(parts) != 3:
            raise ValueError("模型和弦时间轴格式无效")
        try:
            start, end = float(parts[0]), float(parts[1])
        except ValueError as error:
            raise ValueError("模型和弦时间轴格式无效") from error
        if not (math.isfinite(start) and math.isfinite(end) and previous <= start < end):
            raise ValueError("模型和弦时间轴无序或重叠")
        if start >= duration:
            break
        if start > previous + 1e-6:
            segments.append({"start": round(previous, 6), "end": round(start, 6),
                             "root": None, "quality": "N", "confidence": 0.0})
        label = parts[2].strip()
        if label not in candidates:
            raise ValueError("模型和弦标记无法解析；请检查模型输出")
        segments.append({"start": round(start, 6), "end": round(min(end, duration), 6),
                         **candidates[label]})
        previous = min(end, duration)
        if previous >= duration:
            break
    if not seen:
        raise ValueError("模型没有生成有效的和弦时间轴")
    if previous < duration:
        segments.append({"start": round(previous, 6), "end": round(duration, 6),
                         "root": None, "quality": "N", "confidence": 0.0})
    return segments


def parse_crema(path, duration):
    from .analyzer import ChordSegment, MAX_SEGMENTS

    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("CREMA 没有生成有效的和弦时间轴")
    observations = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(observations, list) or not 0 < len(observations) <= MAX_SEGMENTS:
        raise ValueError("CREMA 和弦时间轴格式无效")
    segments, previous = [], 0.
    for item in observations:
        if not isinstance(item, dict):
            raise ValueError("CREMA 和弦时间轴格式无效")
        start, end = item.get("start"), item.get("end")
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start) or not math.isfinite(end) or not previous <= start < end):
            raise ValueError("CREMA 和弦时间轴无序或重叠")
        if start >= duration:
            break
        if start > previous + 1e-6:
            segments.append({"start": round(previous, 6), "end": round(start, 6),
                             "root": None, "quality": "N", "confidence": 0.})
        segment = ChordSegment.model_validate({**item, "start": round(start, 6), "end": round(min(end, duration), 6)}).model_dump()
        segments.append(segment)
        previous = min(end, duration)
    if previous < duration:
        segments.append({"start": round(previous, 6), "end": round(duration, 6),
                         "root": None, "quality": "N", "confidence": 0.})
    if len(segments) > MAX_SEGMENTS:
        raise ValueError("CREMA 和弦片段数量超出限制")
    return segments
# endregion


# region Model invocation
def recognize(source, duration, identifier, runner, progress):
    """Call the selected official inference entry point in a cancellable process."""
    if identifier not in MODELS:
        raise ValueError("未知和声分析模型")
    if not model_status()[identifier]["ready"]:
        raise ValueError("模型尚未准备；请按歌曲和声文档放置官方源码及权重")
    family, checkpoint = MODELS[identifier]
    root = model_root(family)
    python = model_python(family)
    progress("使用 " + MODEL_LABELS[identifier] + " 分析和弦…")
    with tempfile.TemporaryDirectory(prefix="biliktv-chords-") as folder:
        if family == "crema":
            target = Path(folder) / "analysis.json"
            runner.run(crema_command(root, source, target), cwd=root)
            runner.check()
            return parse_crema(target, duration)
        target = Path(folder) / (Path(source).stem + ".lab" if checkpoint else "analysis.lab")
        worker = Path(__file__).with_name("harmony_model_worker.py")
        if checkpoint:
            command = [str(python), str(root / "src/evaluation/test.py"),
                       "--model_type", "BTC" if identifier.endswith("btc") else "ChordNet",
                       "--checkpoint", str(root / "checkpoints" / checkpoint),
                       "--config", str(root / "config/ChordMini.yaml"),
                       "--audio_dir", str(source), "--save_dir", folder,
                       "--use_overlap", "--use_gaussian", "--kernel_size", "9",
                       "--vote_aggregation", "logit", "--min_segment_duration", "0",
                       "--smooth_predictions"]
            if identifier.endswith("btc"):
                command.append("--smooth_logits")
        else:
            command = [str(python), str(worker), "chordformer", str(root), str(source), str(target)]
        runner.run(command, cwd=root)
        runner.check()
        if not target.is_file() or target.stat().st_size > 2_000_000:
            raise ValueError("模型没有生成有效的和弦时间轴")
        mapping = Path(folder) / "chords.json"
        runner.run([str(python), str(worker), "parse", str(target), str(mapping)], cwd=root)
        if not mapping.is_file() or mapping.stat().st_size > 2_000_000:
            raise ValueError("模型和弦标记解析失败")
        candidates = json.loads(mapping.read_text(encoding="utf-8"))
        runner.check()
        return parse_lab(target, duration, candidates)
# endregion
