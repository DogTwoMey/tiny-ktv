import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

from ..core.config import Runner
from ..core.models import model_path

SCORE_TYPE = "uncalibrated_cosine_similarity"
STATUSES = {"known_identity", "unknown_identity", "overlap_detected", "insufficient_evidence"}
ENCODERS = ("sony-byol", "3dspeaker-fusion", "3dspeaker-eres2netv2", "3dspeaker-campplus")


# region Reference library
def read_json(path, limit=2_000_000):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError("身份参考文件不存在或超出大小限制")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def number(value, name, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"身份匹配配置 {name} 无效")
    return float(value)


def match_settings(value):
    if not isinstance(value, dict):
        raise ValueError("参考库需要 settings 及独立校准的 threshold、margin")
    settings = {name: number(value.get(name), name, low, high)
                for name, low, high in (("threshold", -1, 1), ("margin", 0, 2))}
    settings.update({name: number(value.get(name, default), name, low, high)
                     for name, default, low, high in (("min_seconds", 1, .1, 30),
                                                       ("window_seconds", 4, 1, 30),
                                                       ("min_rms", .008, 0, 1))})
    if settings["min_seconds"] > settings["window_seconds"]:
        raise ValueError("min_seconds 不得超过 window_seconds")
    top_k = value.get("top_k", 5)
    if type(top_k) is not int or not 1 <= top_k <= 64:
        raise ValueError("top_k 须为 1–64 的整数")
    encoder = value.get("encoder", "3dspeaker-fusion")
    if encoder not in ENCODERS:
        raise ValueError("不支持的身份编码器配置")
    settings.update(top_k=top_k, encoder=encoder, encoder_explicit="encoder" in value,
                    calibration_status="user_configured",
                    calibration_id=str(value.get("calibration_id", ""))[:200])
    return settings


def identity_label(value, name, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ValueError(f"参考库 {name} 无效")
    return value


def load_library(manifest_path, reference_root=None):
    manifest_path = Path(manifest_path).resolve()
    library = read_json(manifest_path)
    if not isinstance(library, dict) or type(library.get("version")) is not int or library["version"] != 1:
        raise ValueError("身份参考库 version 须为 1")
    settings = match_settings(library.get("settings"))
    identities = library.get("identities")
    if not isinstance(identities, list) or not 1 <= len(identities) <= 64:
        raise ValueError("参考库需要 1–64 个身份")
    boundary = Path(reference_root).resolve() if reference_root is not None else None
    if boundary is not None and not manifest_path.is_relative_to(boundary):
        raise ValueError("身份参考库必须位于工程目录")
    labels, references, seen_ids = [], [], set()
    for identity in identities:
        if not isinstance(identity, dict):
            raise ValueError("参考库身份格式无效")
        label = {name: identity_label(identity.get(name), name, name != "singer_id")
                 for name in ("singer_id", "character_id", "voicebank_id")}
        label["display_name"] = identity_label(identity.get("display_name", label["singer_id"]), "display_name")
        if label["singer_id"] in seen_ids:
            raise ValueError("参考库 singer_id 重复")
        seen_ids.add(label["singer_id"])
        items = identity.get("references")
        if not isinstance(items, list) or not 2 <= len(items) <= 128:
            raise ValueError("每个身份需要至少两个已确认的独唱参考片段")
        seen_clips = set()
        for index, item in enumerate(items):
            if not isinstance(item, dict) or item.get("confirmed") is not True or item.get("overlap") is not False:
                raise ValueError("参考片段必须明确 confirmed=true、overlap=false")
            name = item.get("path")
            if not isinstance(name, str) or not name.strip() or len(name) > 4096:
                raise ValueError("参考音频路径无效")
            path = Path(name).expanduser()
            path = (path if path.is_absolute() else manifest_path.parent / path).resolve()
            if boundary is not None and not path.is_relative_to(boundary):
                raise ValueError("参考音频必须位于工程目录")
            if not path.is_file():
                raise ValueError("参考音频不存在")
            start = number(item.get("start", 0), "reference.start", 0, 86400)
            end = number(item["end"], "reference.end", 0, 86400) if "end" in item else None
            if end is not None and end <= start:
                raise ValueError("参考片段时间范围无效")
            key = (str(path), start, end)
            if key in seen_clips:
                raise ValueError("同一身份的参考片段重复")
            seen_clips.add(key)
            references.append({"reference_id": f"{label['singer_id']}:{index}", "singer_id": label["singer_id"],
                               "path": str(path), "start": start, "end": end,
                               "source": str(item.get("source", ""))[:1000],
                               "license": str(item.get("license", ""))[:1000]})
        labels.append(label)
    if len(references) > 512:
        raise ValueError("参考片段数量超过 512")
    return {"settings": settings, "identities": labels, "references": references}
# endregion


# region Candidate scores
def normalized_rows(vectors):
    vectors = np.asarray(vectors, dtype=float)
    if vectors.ndim != 2 or not len(vectors) or not np.isfinite(vectors).all():
        raise ValueError("身份编码器返回无效特征")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if np.any(norms < 1e-8):
        raise ValueError("身份编码器返回空特征")
    return vectors / norms


def match_embeddings(query, references, identities, settings):
    query = normalized_rows(query)
    candidates, window_scores = [], []
    for identity in identities:
        scored = []
        for reference in references:
            if reference["singer_id"] != identity["singer_id"]:
                continue
            vectors = normalized_rows(reference["embeddings"])
            if vectors.shape[1] != query.shape[1]:
                raise ValueError("身份特征维度不一致")
            similarities = np.clip(query @ vectors.T, -1, 1).max(axis=1)
            scored.append((float(similarities.mean()), similarities, reference["reference_id"]))
        if len(scored) < 2:
            continue
        scored.sort(key=lambda item: (-item[0], item[2]))
        per_window = np.mean([item[1] for item in scored[:2]], axis=0)
        window_scores.append(per_window)
        candidates.append({**identity, "score": float(per_window.mean()), "reference_count": len(scored),
                           "reference_scores": [{"reference_id": item[2], "score": item[0]} for item in scored[:2]]})
    if not candidates:
        return {"status": "insufficient_evidence", "reason": "insufficient_clean_references", "candidates": []}
    winners = np.argmax(np.array(window_scores), axis=0)
    candidates.sort(key=lambda item: (-item["score"], item["singer_id"]))
    score = candidates[0]["score"]
    gap = score - candidates[1]["score"] if len(candidates) > 1 else None
    accepted = score >= settings["threshold"] and (gap is None or gap >= settings["margin"])
    consistent = len(set(winners.tolist())) == 1
    incomplete = len(candidates) != len(identities)
    status = "insufficient_evidence" if incomplete else "known_identity" if accepted and consistent else "unknown_identity"
    return {"status": status, "reason": "configured_thresholds_passed" if status == "known_identity" else
            "insufficient_clean_references" if incomplete else
            "window_identity_disagreement" if not consistent else "below_threshold_or_margin",
            "score": score, "margin": gap, "candidates": candidates[:settings["top_k"]],
            **{name: candidates[0][name] if status == "known_identity" else None
               for name in ("singer_id", "character_id", "voicebank_id")}}


def cue_events(project):
    if not isinstance(project, dict):
        raise ValueError("歌词工程格式无效")
    duration = number(project.get("duration"), "duration", .02, 86400)
    cues = project.get("cues")
    if not isinstance(cues, list) or not 1 <= len(cues) <= 5000:
        raise ValueError("身份分析需要 1–5000 行有时间戳的歌词")
    events = []
    for index, cue in enumerate(cues):
        if not isinstance(cue, dict) or cue.get("alignment") is not None and not isinstance(cue["alignment"], dict):
            raise ValueError("歌词时间轴格式无效")
        start = number(cue.get("start"), "cue.start", 0, duration)
        end = number(cue.get("end"), "cue.end", 0, duration)
        if end <= start:
            raise ValueError("歌词时间范围无效")
        overlap = cue.get("role") == "duet" or cue.get("overlap_state") in ("suspected", "confirmed")
        estimated = bool((cue.get("alignment") or {}).get("estimated"))
        events.append({"cue_index": index, "start": start, "end": end,
                       "status": "overlap_detected" if overlap else "insufficient_evidence" if estimated else "pending",
                       "reason": "annotated_overlap" if overlap else "estimated_lyric_timing" if estimated else None,
                       "singer_id": None, "character_id": None, "voicebank_id": None,
                       "candidates": [], "score_type": SCORE_TYPE, "score_is_probability": False,
                       "review_status": "pending"})
    ordered = sorted(events, key=lambda item: (item["start"], item["end"]))
    last_end = 0
    for index, event in enumerate(ordered):
        if event["start"] < last_end or (index + 1 < len(ordered) and ordered[index + 1]["start"] < event["end"]):
            event.update(status="overlap_detected", reason="overlapping_lyric_intervals")
        last_end = max(last_end, event["end"])
    return events
# endregion


# region Local worker
def file_digest(path, runner=None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while block := handle.read(1024 * 1024):
            if runner:
                runner.check()
            digest.update(block)
    return digest.hexdigest()


def model_file(model_root):
    root = Path(model_root).resolve()
    for path in (root / "model.ts", root / "byol/model.ts"):
        if path.is_file():
            return path
    raise ValueError("唱声身份模型尚未准备：请将官方 44.1 kHz TorchScript model.ts 放入模型目录")


def _select_runtime_encoder(settings, model_root):
    encoder = settings.get("encoder", "3dspeaker-fusion")
    if settings.get("encoder_explicit") or model_root is None:
        return encoder
    # Preserve compatibility when a custom model_root explicitly supplies a Sony TorchScript file.
    root = Path(model_root).resolve()
    default_root = model_path("singer-identity/byol/model.ts").parent.parent.resolve()
    if root != default_root and any((root / rel).is_file() for rel in ("model.ts", "byol/model.ts")):
        return "sony-byol"
    return encoder


def model_files(model_root, encoder="3dspeaker-fusion"):
    if encoder == "sony-byol":
        return [model_file(model_root)]
    from .timbre import CAMPPLUS_FILE, ERES2NETV2_FILE
    needed = (
        (ERES2NETV2_FILE, CAMPPLUS_FILE) if encoder == "3dspeaker-fusion" else
        (ERES2NETV2_FILE,) if encoder == "3dspeaker-eres2netv2" else
        (CAMPPLUS_FILE,)
    )
    resolved = [model_path(name) for name in needed]
    if any(not path.is_file() for path in resolved):
        raise ValueError("同性别音色模型尚未准备，请在设置页一键下载「同性别音色区分」模型")
    return [path.resolve() for path in resolved]


def analyze_identities(project, vocals, manifest_path, model_root=None, runner=None,
                       progress=lambda text: None, *, reference_root=None):
    runner = runner or Runner()
    runner.check()
    vocals, manifest_path = Path(vocals).resolve(), Path(manifest_path).resolve()
    if not vocals.is_file():
        raise ValueError("缺少独立人声音轨")
    library_digest = file_digest(manifest_path, runner)
    library = load_library(manifest_path, reference_root)
    events = cue_events(project)
    explicit_root = model_root or os.environ.get("BILIKTV_SINGER_IDENTITY_ROOT")
    encoder = _select_runtime_encoder(library["settings"], explicit_root)
    public_settings = {k: v for k, v in library["settings"].items() if k != "encoder_explicit"}
    public_settings["encoder"] = encoder
    default_root = model_path("singer-identity/byol/model.ts").parent.parent
    root = explicit_root or default_root
    if not os.environ.get("BILIKTV_SINGER_IDENTITY_ROOT") and Path(root).resolve() == default_root.resolve():
        from ..core.models import CATALOG, prepare

        catalog_id = "sony-singer-identity" if encoder == "sony-byol" else "3dspeaker-timbre"
        if not all(model_path(f[0]).is_file() for f in CATALOG[catalog_id]["files"]):
            progress("准备本地声纹匹配模型…")
            prepare(catalog_id, check=runner.check)
    weights = model_files(root, encoder)
    paths = {vocals, manifest_path, *weights, *(Path(item["path"]) for item in library["references"])}
    progress("核验身份参考库与人声音轨…")
    hashes = {str(path): file_digest(path, runner) for path in paths}
    if hashes[str(manifest_path)] != library_digest:
        raise ValueError("身份参考库在读取期间发生变化")
    python = os.environ.get("BILIKTV_SINGER_IDENTITY_PYTHON", sys.executable)
    worker = Path(__file__).with_name("singer_identity_worker.py")
    with tempfile.TemporaryDirectory(prefix="biliktv-identity-") as temporary:
        request, target = Path(temporary) / "request.json", Path(temporary) / "result.json"
        payload = {**library, "settings": public_settings, "events": events, "vocals": str(vocals),
                   "duration": project["duration"], "model": str(weights[0])}
        if encoder != "sony-byol":
            payload.update(models=[str(item) for item in weights], encoder=encoder)
        request.write_text(json.dumps(payload), encoding="utf-8")
        progress("使用本地唱声身份编码器匹配多参考片段…")
        runner.run([python, str(worker), str(request), str(target)], cwd=Path(temporary))
        runner.check()
        result = read_json(target, 32_000_000)
        if (not isinstance(result, dict) or not isinstance(result.get("events"), list)
                or len(result["events"]) != len(events) or not isinstance(result.get("receipt"), dict)):
            raise ValueError("身份模型没有生成有效结果")
        for expected, actual in zip(events, result["events"]):
            if (not isinstance(actual, dict) or actual.get("status") not in STATUSES
                    or any(actual.get(name) != expected[name] for name in ("cue_index", "start", "end"))):
                raise ValueError("身份模型时间轴无效")
        for path, digest in hashes.items():
            runner.check()
            if not Path(path).is_file() or file_digest(path, runner) != digest:
                raise ValueError("身份分析期间音轨、模型或参考库已改变，请重新分析")
    result["version"] = 1
    result["identities"] = library["identities"]
    model_sha = hashes[str(weights[0])] if len(weights) == 1 else hashlib.sha256(
        ",".join(hashes[str(item)] for item in weights).encode("ascii")
    ).hexdigest()
    result["receipt"].update(library_sha256=hashes[str(manifest_path)], vocals_sha256=hashes[str(vocals)],
                             model_sha256=model_sha, settings=public_settings,
                             score_type=SCORE_TYPE, score_is_probability=False,
                             aggregation="mean_top_2_reference_cosine; mean_query_windows; max_reference_windows",
                             overlap_method="lyric_intervals_or_existing_annotation",
                             references=[{key: item[key] for key in ("reference_id", "singer_id", "start", "end", "source", "license")}
                                         | {"audio_sha256": hashes[item["path"]]} for item in library["references"]])
    return result


def main():
    parser = argparse.ArgumentParser(description="本地多参考唱声身份候选匹配")
    parser.add_argument("project", type=Path)
    parser.add_argument("vocals", type=Path)
    parser.add_argument("library", type=Path)
    parser.add_argument("--model-root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    library = load_library(args.library)
    explicit_root = args.model_root or os.environ.get("BILIKTV_SINGER_IDENTITY_ROOT")
    encoder = _select_runtime_encoder(library["settings"], explicit_root)
    root = explicit_root or model_path("singer-identity/byol/model.ts").parent.parent
    protected = [args.project, args.vocals, args.library,
                 *model_files(root, encoder),
                 *(Path(item["path"]) for item in library["references"])]
    if any(args.output.resolve() == path.resolve() or (args.output.exists() and args.output.samefile(path))
           for path in protected):
        raise ValueError("输出文件不得覆盖工程、模型或参考素材")
    result = analyze_identities(read_json(args.project), args.vocals, args.library, root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=args.output.parent, encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(result, handle, ensure_ascii=False, allow_nan=False, indent=2)
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(args.output)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
# endregion
