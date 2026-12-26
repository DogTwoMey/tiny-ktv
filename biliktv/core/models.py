"""Unified model catalog, SHA-256 verified downloads, and offline model packs."""
import argparse
import errno
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import requests

from .. import USER_AGENT
from .config import DATA_ROOT, MODEL_ROOT, PACKAGED, Cancelled

# region Catalog
UVR = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/"
SEPARATOR = "https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/"
METADATA = "https://raw.githubusercontent.com/TRvlvr/application_data/3826b05b570dbd4fbedbc807758803b35348ba1b/"
WHISPER = "https://openaipublic.azureedge.net/main/whisper/models/"
SPEAKER_REPO = "csukuangfj/speaker-embedding-models"
SPEAKER_REVISION = "0743f301363dec56491a490f6d6cbc9d67f9a3bf"
HF_SPEAKER = f"https://huggingface.co/{SPEAKER_REPO}/resolve/{SPEAKER_REVISION}/"
HF_OFFICIAL = "https://huggingface.co/"
HF_MIRROR = "https://hf-mirror.com/"

ERES2NETV2_ONNX = "3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx"
CAMPPLUS_ONNX = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"

VOCAL_MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"
KARAOKE_MODEL = "UVR_MDXNET_KARA_2.onnx"
GENDER_MODEL = "bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt"

VOCAL_FILES = (
    (VOCAL_MODEL, UVR + VOCAL_MODEL, 66759214, "317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc"),
    ("download_checks.json", METADATA + "filelists/download_checks.json", 28267, "d3622e1fa19c161d3cf704927711b453d593a3f1eb0f2e0838c3136907935151"),
    ("mdx_model_data.json", METADATA + "mdx_model_data/model_data_new.json", 15358, "1aca8f9bcc57233bc714029663a9ec2345d9c7721f91e5e08f46392a879c6a9a"),
    ("vr_model_data.json", METADATA + "vr_model_data/model_data_new.json", 4380, "6a2021b9aa355c10f845b68c73944d47bd9e1fdf37b8a584b14ce8f88b09bb2f"),
)
KARAOKE_FILES = VOCAL_FILES + (
    (KARAOKE_MODEL, UVR + KARAOKE_MODEL, 52786726, "bf32e15105a09c0f7dddd2b67346146334d6f3ecb399ed7638eba2ab07cbf5f4"),
)
GENDER_FILES = VOCAL_FILES + (
    (GENDER_MODEL, SEPARATOR + GENDER_MODEL, 527119779, "3cf11736d1b42a11ae55d8299316585921477dd2a671b24b663660846ca9861b"),
    ("config_chorus_male_female_bs_roformer.yaml", SEPARATOR + "config_chorus_male_female_bs_roformer.yaml", 1847, "363ef6bef5f0fd89b69e6e0f90dcc102dec6aaeb6e55790cae1796bebdf5097e"),
)
WHISPER_WEIGHTS = {
    "small": ("small.pt", 483617219, "9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794"),
    "turbo": ("large-v3-turbo.pt", 1617941637, "aff26ae408abcba5fbf8813c21e62b0941638c5f6eebfb145be0c9839262a19a"),
    "large-v3": ("large-v3.pt", 3087371615, "e5b1a55b89c1367dacf97e3e19bfd829a01529dbfdeefa8caeb59b3f1b81dadb"),
}

HYPERSYNC_REVISION = "b2e501d5fd2ca4e0987a65d12f9951dfa946e3d2"
HYPERSYNC_LICENSE = f"cc-by-nc-sa-4.0:{HYPERSYNC_REVISION}"
HYPERSYNC_DIRECTORY = "hypersync-420m-v4"
HYPERSYNC_URL = f"{HF_OFFICIAL}HyperAGI/HyperSync-420M/resolve/{HYPERSYNC_REVISION}/"
HYPERSYNC_FILES = (
    ("audio_config.json", 2103, "574edd985b91198e83c082d017c528860dfa89f6aae2bf1bd80d5b6c9c44a34c"),
    ("LICENSE.md", 1753, "61a6b35a501e5838523f9ef9810669d50a8cd327d330b6cdb4d655a74ed8ff32"),
    ("model.safetensors", 1130164864, "cc937770f4a6888cc7b236d53ae0d63d065b96e5584a06d28251bb1e0d84c2e9"),
    ("model_config.json", 1725, "bb7a6883cab4b09bd83b7a2af7be26e7e46e61d582c23969abdcf8a0fec6d019"),
    ("README.md", 3176, "882dc8f6abd750f537b7b543f63bbfc983f04f683032dbbae37bafd50e9a083f"),
    ("text_config.json", 2242, "56a4043f7b6479c8ec30ffc67c3bf5311478e2cb6b7899534ad826d8773de32d"),
    ("tokenizer/merges.txt", 1671853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
    ("tokenizer/tokenizer_config.json", 12666, "3ab80063f8511deb9566e6ad438d17b7a6277fcffd52d92854112f19d36bd81c"),
    ("tokenizer/vocab.json", 2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
    ("vocab_map.json", 892238, "e6e7e03790fe8bdb0cb61ceb0248e22522b1c05f9d84dbd54a97f32cd068ba11"),
)

CATALOG = {
    "vocal": {
        "label": "伴奏 / 人声分离",
        "source": "UVR MDX-Net",
        "group": "separation",
        "description": "分离伴奏与完整人声，适合常规 KTV 伴唱制作。",
        "files": VOCAL_FILES,
    },
    "karaoke": {
        "label": "主唱 / 和声伴唱分离",
        "source": "UVR MDX-Net Karaoke",
        "group": "separation",
        "description": "从人声中提取独立和声/伴唱音轨，支持在混音台中单独静音或保留和声伴唱。",
        "files": KARAOKE_FILES,
    },
    "gender": {
        "label": "男声 / 女声合唱分离",
        "source": "BS-Roformer",
        "group": "separation",
        "description": "进一步拆分男女声部并识别对唱角色（包含基础人声分离）。",
        "files": GENDER_FILES,
    },
    **{
        key: {
            "label": f"歌词识别 · {key.upper() if key != 'turbo' else 'Turbo（推荐）'}",
            "source": "OpenAI Whisper",
            "group": "transcription",
            "description": "本地多语种歌词识别与逐字时间轴对齐。",
            "files": ((f"whisper/{name}", f"{WHISPER}{digest}/{name}", size, digest),),
        }
        for key, (name, size, digest) in WHISPER_WEIGHTS.items()
    },
    "hypersync": {
        "label": "HyperSync-420M v4",
        "source": "HyperAGI",
        "group": "alignment",
        "description": "对齐已有歌词与歌声，生成逐行和逐字时间。",
        "files": tuple((f"{HYPERSYNC_DIRECTORY}/{name}", HYPERSYNC_URL + name, size, digest)
                       for name, size, digest in HYPERSYNC_FILES),
    },
    "3dspeaker-timbre": {
        "label": "同性别音色区分 · ERes2NetV2 + CAM++（推荐）",
        "source": "3D-Speaker",
        "group": "voice-matching",
        "description": "本地双声纹编码器融合，用于区分同性别多演唱者与跨段声线匹配。",
        "files": (
            (
                f"voice-matching/{ERES2NETV2_ONNX}",
                HF_SPEAKER + ERES2NETV2_ONNX,
                71441526,
                "bf1a75b9930474cf3389ef415e6e5d38ca96fea4a3a00f7e301d080a58ee2239",
            ),
            (
                f"voice-matching/{CAMPPLUS_ONNX}",
                HF_SPEAKER + CAMPPLUS_ONNX,
                28281164,
                "aa3cfc16963a10586a9393f5035d6d6b57e98d358b347f80c2a30bf4f00ceba2",
            ),
        ),
    },
}

FALLBACK_URLS: dict[str, tuple[str, ...]] = {
    f"voice-matching/{ERES2NETV2_ONNX}": (
        f"{HF_MIRROR}{SPEAKER_REPO}/resolve/{SPEAKER_REVISION}/{ERES2NETV2_ONNX}",
    ),
    f"voice-matching/{CAMPPLUS_ONNX}": (
        f"{HF_MIRROR}{SPEAKER_REPO}/resolve/{SPEAKER_REVISION}/{CAMPPLUS_ONNX}",
    ),
}

_EXPECTED_SIZES = {name: size for spec in CATALOG.values() for name, _, size, _ in spec["files"]}
_URL_FALLBACKS = {url: FALLBACK_URLS[name] for spec in CATALOG.values() for name, url, *_ in spec["files"] if name in FALLBACK_URLS}


# Build ordered primary and mirror download URLs while preserving strict SHA-256 verification.
def candidate_urls(url: str, name: str | None = None, fallbacks: tuple[str, ...] = ()) -> tuple[str, ...]:
    ordered: list[str] = []

    def add(candidate: str) -> None:
        if candidate and candidate not in ordered:
            ordered.append(candidate)

    custom_hf = os.environ.get("BILIKTV_HF_ENDPOINT", "").strip().rstrip("/")
    if url.startswith(HF_OFFICIAL) and custom_hf.startswith("https://"):
        add(custom_hf + "/" + url.removeprefix(HF_OFFICIAL))
    add(url)
    for extra in (*fallbacks, *(FALLBACK_URLS.get(name, ()) if name else _URL_FALLBACKS.get(url, ()))):
        if extra.startswith(HF_OFFICIAL) and custom_hf.startswith("https://"):
            add(custom_hf + "/" + extra.removeprefix(HF_OFFICIAL))
        add(extra)
    for item in list(ordered):
        if item.startswith(HF_OFFICIAL):
            add(HF_MIRROR + item.removeprefix(HF_OFFICIAL))
    return tuple(ordered)


# Resolve a cached model file path, falling back to user data when packaged bundle omits weights.
def model_path(name: str) -> Path:
    if PACKAGED and name.startswith(HYPERSYNC_DIRECTORY + "/"):
        return DATA_ROOT / ".models" / name
    bundled = MODEL_ROOT / name
    if PACKAGED and name in _EXPECTED_SIZES:
        if not bundled.is_file() or bundled.stat().st_size != _EXPECTED_SIZES[name]:
            return DATA_ROOT / ".models" / name
    return bundled
# endregion


# region Atomic download & file lock
def sha256(path: str | Path, check=lambda: None) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            check()
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def model_lock(path: str | Path, check=lambda: None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    if any(item.is_symlink() for item in (path, lock, path.with_suffix(path.suffix + ".part"))):
        raise ValueError("模型文件不能使用符号链接")
    with lock.open("a+b") as handle:
        if not lock.stat().st_size:
            handle.write(b"0")
            handle.flush()
        while True:
            check()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


# Resume, verify, and atomically install a pinned weight file with automatic mirror failover.
def ensure_file(
    path: str | Path,
    url: str,
    size: int,
    digest: str,
    *,
    name: str | None = None,
    fallbacks: tuple[str, ...] = (),
    progress=lambda *_: None,
    check=lambda: None,
) -> None:
    if url.startswith(HYPERSYNC_URL) or (name and name.startswith(HYPERSYNC_DIRECTORY + "/")):
        _require_consent("hypersync")
    path = Path(path)
    progress(0, size, "waiting")
    with model_lock(path, check):
        progress(0, size, "verifying")
        if path.exists() and path.stat().st_size == size and sha256(path, check) == digest:
            progress(size, size, "ready")
            return
        partial = path.with_suffix(path.suffix + ".part")
        sources = candidate_urls(url, name, fallbacks)
        last_error: Exception | None = None
        for index, candidate in enumerate(sources):
            check()
            start = partial.stat().st_size if partial.exists() else 0
            if start > size:
                partial.unlink(missing_ok=True)
                start = 0
            try:
                if start < size:
                    progress(start, size, "downloading")
                    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
                    if start:
                        headers["Range"] = f"bytes={start}-"
                    with requests.get(candidate, headers=headers, stream=True, timeout=(10, 20)) as response:
                        response.raise_for_status()
                        compressed = bool(response.headers.get("Content-Encoding", "").strip().lower() not in ("", "identity"))
                        if start and response.status_code == 206 and not compressed:
                            if response.headers.get("Content-Range") != f"bytes {start}-{size - 1}/{size}":
                                raise RuntimeError("模型下载范围校验失败")
                            mode = "ab"
                        else:
                            expected_len = response.headers.get("Content-Length")
                            if not compressed and expected_len is not None and expected_len.isdigit() and int(expected_len) != size:
                                raise RuntimeError("模型源返回大小与固定清单不一致")
                            mode = "wb"
                            start = 0
                        with partial.open(mode) as output:
                            for block in response.iter_content(262144):
                                check()
                                if start + len(block) > size:
                                    raise RuntimeError("模型下载超过预期大小")
                                output.write(block)
                                start += len(block)
                                progress(start, size, "downloading")
                check()
                progress(size, size, "verifying")
                if partial.stat().st_size != size or sha256(partial, check) != digest:
                    partial.unlink(missing_ok=True)
                    raise RuntimeError("模型完整性校验失败，请重试下载")
                check()
                partial.replace(path)
                progress(size, size, "ready")
                return
            except Cancelled:
                raise
            except (requests.RequestException, RuntimeError, ValueError, OSError) as error:
                check()
                last_error = error
                if index + 1 == len(sources):
                    raise
        if last_error is not None:
            raise last_error


# Download and verify all files belonging to a catalog entry.
def prepare(identifier: str, **kwargs) -> None:
    _require_consent(identifier)
    spec = CATALOG[identifier]
    for name, url, size, digest in spec["files"]:
        ensure_file(model_path(name), url, size, digest, name=name, **kwargs)
# endregion


# region Capability status & download manager
def dependency_blockers(dependencies: dict[str, bool], kinds) -> list[dict]:
    return [{"code": "missing_dependency", "dependency": kind} for kind in kinds if not dependencies.get(kind, False)]


def _timbre_ready() -> bool:
    files = (
        f"voice-matching/{ERES2NETV2_ONNX}",
        f"voice-matching/{CAMPPLUS_ONNX}",
    )
    if not all(model_path(name).is_file() for name in files):
        return False
    required = ("numpy", "soundfile", "onnxruntime", "scipy", "torch", "torchaudio")
    return all(importlib.util.find_spec(name) is not None for name in required)


def timbre_status() -> dict:
    return {"runtime_ready": _timbre_ready()}


def harmony_entries() -> list[dict]:
    from ..harmony import external as _external

    statuses = _external.model_status()
    entries = []
    for identifier, status in statuses.items():
        builtin = identifier == "spectral"
        entries.append(
            {
                "id": identifier,
                "label": status["label"],
                "order": status["order"],
                "capabilities": status["capabilities"],
                "source": "tiny-ktv 内置" if builtin else "本地扩展环境",
                "description": "开箱即用的频谱和弦与参考调性解析。" if builtin else "使用本地独立虚拟环境运行的高级和弦识别扩展。",
                "group": "harmony",
                "runtime_status": "integrated",
                "runtime_ready": status["ready"],
                "status": "builtin" if builtin else ("ready" if status["ready"] else "external"),
                "stage": "ready" if status["ready"] else "idle",
                "installed": True if builtin else status["ready"],
                "verified": True if builtin else status["ready"],
                "bytes": 0,
                "expected_bytes": 0,
                "completed_bytes": 0,
                "partial_bytes": 0,
                "download_available": False,
            }
        )
    structured = statuses.get("structured")
    if structured is not None:
        pitch_ready = bool(structured.get("ready") and "pitch" in structured.get("capabilities", ()))
        entries.append(
            {
                "id": "practice-crepe",
                "label": "练唱音高曲线（CREPE）",
                "source": "本地扩展环境",
                "description": "在录音跟唱复盘中提取音高轨迹并与伴奏调性对比。",
                "group": "pitch",
                "runtime_status": "integrated",
                "runtime_ready": pitch_ready,
                "status": "ready" if pitch_ready else "external",
                "stage": "ready" if pitch_ready else "idle",
                "installed": pitch_ready,
                "verified": pitch_ready,
                "bytes": 0,
                "expected_bytes": 0,
                "completed_bytes": 0,
                "partial_bytes": 0,
                "download_available": False,
            }
        )
    return entries


def requested_models(studio, check: str, target: str) -> list[dict]:
    requirements = []
    recipe = {}
    if check == "retry":
        recipe = studio.get("recipe", target)
        operation = recipe["operation"]
        if operation == "generate":
            from .preferences import JobRequest

            request = JobRequest.model_validate(recipe["request"])
            if request.mode != "none" or request.lyrics_source == "transcribe":
                roles = request.mode in ("male", "female") or (request.singer_mode != "off" and request.lyrics_source != "none")
                requirements.append({"id": "separate", "model_id": request.separation_model or ("gender" if roles else "vocal")})
                if request.lyrics_source == "transcribe":
                    requirements.append({"id": "transcribe", "model_id": request.model})
                if roles and request.singer_mode == "voices":
                    requirements.append({"id": "singers", "model_id": "3dspeaker-timbre"})
            return requirements
        if operation == "separate":
            from ..media.separate import separation_model

            model = separation_model(recipe["mode"], recipe.get("model_id"))
            requirements.append({"id": "separate", "model_id": model})
            if model != "karaoke" and (recipe.get("split_harmony") or recipe["mode"] == "harmony"):
                requirements.append({"id": "separate", "model_id": "karaoke"})
            if recipe.get("split_voices"):
                requirements.append({"id": "singers", "model_id": "3dspeaker-timbre"})
            return requirements
        if operation not in ("align", "singers"):
            return []
        target = recipe["asset_id"]
        check = "align" if operation == "align" else recipe.get("mode", "gender")

    project = studio.project(target)
    folder = Path(studio.get("asset", target)["path"]).parent.resolve()
    if check in ("align", "align-words"):
        from ..lyrics.alignment import alignment_source, singing_region

        generator = project.get("generator")
        model = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
        options = recipe.get("options", {})
        needs_whisper = check == "align-words" or options.get("words_only")
        if needs_whisper:
            requirements.append({"id": "align-whisper", "model_id": model})
        elif hypersync_directory() is not None:
            eligible = singing_region(project) if project.get("cues") else 12 <= project["duration"] <= 360
            requirements.append({"id": "align", "model_id": "hypersync"} if eligible else
                                {"id": "align-whisper", "model_id": model})
        else:
            requirements.append({"id": "align", "model_id": model})
        if not options.get("cached_only") and alignment_source(project, folder, "lead")[1] == "source":
            requirements.append({"id": "separate", "model_id": "vocal"})
    elif check == "references":
        from ..media.singer_identity import load_library

        manifest = folder / "singer-references" / "library.json"
        if not manifest.is_file():
            raise ValueError("请先在工程中准备已确认的身份参考库")
        load_library(manifest, folder)
        requirements.append({"id": "singers", "model_id": "3dspeaker-timbre"})
    elif check in ("voices", "gender"):
        from ..media.production import stem_paths

        if not {"male", "female"}.issubset(stem_paths(project, folder)):
            requirements.append({"id": "separate", "model_id": "gender"})
        if check == "voices":
            requirements.append({"id": "singers", "model_id": "3dspeaker-timbre"})
    return requirements


def operation_status(models: list[dict], dependencies: dict[str, bool], media_ready: bool) -> list[dict]:
    operations = [
        {"id": "export", "available": True, "blockers": []},
        {"id": "produce", "available": media_ready, "blockers": [] if media_ready else [{"code": "missing_media_runtime"}]},
    ]
    for model in models:
        identifier = model["id"]
        if identifier in ("vocal", "karaoke", "gender"):
            names, kinds = ["separate"], ["separation"]
        elif identifier in WHISPER_WEIGHTS:
            names, kinds = ["transcribe", "align", "align-whisper"], []
        elif identifier == "hypersync":
            if not model.get("alignment_default"):
                continue
            names, kinds = ["align"], []
        elif identifier == "3dspeaker-timbre":
            names, kinds = ["singers"], ["separation"]
        elif model.get("group") == "harmony":
            names, kinds = ["harmony"], []
        else:
            continue
        downloadable = model.get("download_available", True)
        for name in names:
            required = ["transcription" if name == "transcribe" else "alignment"] if name in ("transcribe", "align", "align-whisper") else kinds
            blockers = dependency_blockers(dependencies, required)
            if model.get("installed") is False and downloadable:
                blockers.append({"code": "missing_weights", "model_id": identifier})
            elif model.get("installed") is True and model.get("verified") is False and downloadable:
                blockers.append({"code": "unverified_weights", "model_id": identifier})
            if model.get("runtime_ready") is False and (not downloadable or model.get("installed") is not False):
                blockers.append({"code": "missing_model_runtime", "model_id": identifier})
            known = model.get("installed") is not None or model.get("runtime_ready") is True
            operations.append(
                {
                    "id": name,
                    "model_id": identifier,
                    "available": False if blockers else (True if known else None),
                    "blockers": blockers,
                }
            )
    return operations


class DownloadBusy(RuntimeError):
    pass


def _file_signature(path: Path):
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


# endregion


# region HyperSync non-commercial use
def _consent_file() -> Path:
    return DATA_ROOT / ".local" / "hypersync-consent.json"


def hypersync_accepted() -> bool:
    try:
        record = json.loads(_consent_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(record, dict) and record.get("noncommercial") is True
            and record.get("revision") == HYPERSYNC_LICENSE)


def _require_consent(identifier):
    if identifier == "hypersync" and not hypersync_accepted():
        raise ValueError("请先在设置 → 本地模型中确认 HyperSync-420M v4 仅用于非商业用途。")


def _hypersync_runtime():
    required = ("torch", "torchaudio", "transformers", "safetensors", "tokenizers", "numba",
                "soundfile", "whisper", "stable_whisper", "huggingface_hub")
    return all(importlib.util.find_spec(name) is not None for name in required)


@lru_cache(maxsize=1)
def _verified_hypersync(files):
    return all(sha256(path) == digest for path, digest, _ in files)


def hypersync_directory() -> Path | None:
    if "hypersync" not in CATALOG or not hypersync_accepted() or not _hypersync_runtime():
        return None
    files = []
    try:
        for name, _, size, digest in CATALOG["hypersync"]["files"]:
            path = model_path(name)
            signature = _file_signature(path)
            if not signature or signature[0] != size or path.is_symlink():
                return None
            files.append((path, digest, signature))
        if files and _verified_hypersync(tuple(files)) and hypersync_accepted():
            return model_path(HYPERSYNC_DIRECTORY + "/model.safetensors").parent
    except OSError:
        return None
    return None
# endregion


# region Downloads
class ModelDownloads:
    """Manage one cancellable background model download without loading GPU libraries."""

    def __init__(self, events=None):
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.thread = None
        self.active = None
        self.closed = False
        self.states: dict[str, dict] = {}
        self.verified: dict[str, tuple] = {}
        self.events = events

    def _notify(self):
        if self.events is not None:
            self.events.publish("models")

    def set_hypersync_consent(self, noncommercial: bool, revision: str) -> dict:
        if revision != HYPERSYNC_LICENSE or type(noncommercial) is not bool:
            raise ValueError("请刷新本地模型页面并核对当前许可。")
        with self.lock:
            path = _consent_file()
            if noncommercial:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
                    json.dump({"revision": revision, "noncommercial": True}, tmp)
                try:
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            else:
                path.unlink(missing_ok=True)
                if self.active == "hypersync":
                    self.cancelled.set()
                    self.states["hypersync"]["stage"] = "cancelling"
            self._notify()
            return {"noncommercial_accepted": noncommercial, "license_revision": revision}

    def snapshot(self) -> dict:
        with self.lock:
            models, cached = [], {}
            for identifier, spec in CATALOG.items():
                signatures = tuple(_file_signature(model_path(name)) for name, *_ in spec["files"])
                size = sum(sig[0] for sig in signatures if sig)
                complete = all(sig and sig[0] == item[2] for sig, item in zip(signatures, spec["files"]))
                verified = complete and self.verified.get(identifier) == signatures
                partial = sum(
                    min(item[2], part.stat().st_size)
                    for item in spec["files"]
                    if (part := model_path(item[0]).with_suffix(Path(item[0]).suffix + ".part")).is_file()
                )
                for (name, *_), sig in zip(spec["files"], signatures):
                    cached[name] = sig[0] if sig else 0
                extra = timbre_status() if identifier == "3dspeaker-timbre" else {}
                if identifier == "hypersync":
                    accepted = hypersync_accepted()
                    ready = complete and accepted and hypersync_directory() is not None
                    verified = verified or ready
                    extra = {"noncommercial_accepted": accepted, "license_revision": HYPERSYNC_LICENSE,
                             "alignment_default": ready, "runtime_ready": _hypersync_runtime(),
                             "download_available": accepted}
                state = dict(self.states.get(identifier, {}))
                if not state or state["status"] == "ready":
                    state = {
                        "status": "ready" if verified else ("cached" if complete else "missing"),
                        "completed_bytes": size,
                        "stage": "ready" if complete else "idle",
                    }
                models.append(
                    {
                        "id": identifier,
                        "label": spec["label"],
                        "source": spec["source"],
                        "description": spec["description"],
                        "group": spec.get("group", "general"),
                        "runtime_status": "integrated",
                        "download_available": True,
                        "bytes": size,
                        "expected_bytes": sum(item[2] for item in spec["files"]),
                        "partial_bytes": partial,
                        "installed": complete,
                        "verified": verified,
                        **extra,
                        **state,
                    }
                )
            models.extend(harmony_entries())
            return {"models": models, "model_bytes": sum(cached.values()), "active": self.active}

    def start(self, identifier: str) -> dict:
        if identifier not in CATALOG:
            raise KeyError(identifier)
        spec = CATALOG[identifier]
        with self.lock:
            _require_consent(identifier)
            if self.closed:
                raise DownloadBusy("工作室正在停止")
            if self.active == identifier:
                return self.snapshot()
            if self.active is not None:
                raise DownloadBusy("请等待当前模型下载完成，或先取消下载")
            self.cancelled.clear()
            self.active = identifier
            self.states[identifier] = {"status": "running", "stage": "waiting", "completed_bytes": 0}
            self.thread = threading.Thread(target=self._run, args=(identifier, spec), name="ktv-models", daemon=True)
            self.thread.start()
            self._notify()
            return self.snapshot()

    def cancel(self, identifier: str) -> dict:
        if identifier not in CATALOG:
            raise KeyError(identifier)
        with self.lock:
            if self.active == identifier:
                self.cancelled.set()
                self.states[identifier]["stage"] = "cancelling"
                self._notify()
            return self.snapshot()

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def _run(self, identifier: str, spec: dict) -> None:
        done = 0
        try:
            for name, url, size, digest in spec["files"]:
                self._check()

                def progress(count, _total, stage):
                    with self.lock:
                        self.states[identifier].update(
                            completed_bytes=done + count,
                            stage="cancelling" if self.cancelled.is_set() else stage,
                        )

                ensure_file(model_path(name), url, size, digest, name=name, check=self._check, progress=progress)
                done += size
            self._check()
            with self.lock:
                self.verified[identifier] = tuple(_file_signature(model_path(name)) for name, *_ in spec["files"])
                self.states[identifier].update(status="ready", stage="ready", completed_bytes=done)
        except Cancelled:
            with self.lock:
                self.states[identifier].update(status="cancelled", stage="cancelled")
        except Exception:
            with self.lock:
                self.states[identifier].update(
                    status="failed",
                    stage="failed",
                    error="模型准备失败，请检查主机网络、可用磁盘和目录权限后重试。已下载部分会自动续传。",
                )
        finally:
            with self.lock:
                self.active = None
            self._notify()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.cancelled.set()
            thread = self.thread
        if thread:
            thread.join(timeout=25)
# endregion


# region Offline model pack CLI
def pack_model(identifier: str, destination: str | Path) -> Path:
    if identifier == "hypersync":
        raise ValueError("HyperSync 权重请由使用者在本机确认用途后下载。")
    spec = CATALOG[identifier]
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "format": 1,
        "model": identifier,
        "files": [{"path": name, "url": url, "size": size, "sha256": digest} for name, url, size, digest in spec["files"]],
    }
    with destination.open("xb") as target:
        try:
            with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
                archive.writestr("MODEL_PACK.json", json.dumps(manifest, indent=2) + "\n")
                for name, _, size, digest in spec["files"]:
                    path = model_path(name)
                    with model_lock(path):
                        if not path.is_file() or path.stat().st_size != size or sha256(path) != digest:
                            raise ValueError("模型尚未准备完整，请先在设置中下载并校验")
                        archive.write(path, ".models/" + name)
        except BaseException:
            target.close()
            destination.unlink(missing_ok=True)
            raise
    checksum = destination.with_name(destination.name + ".sha256")
    checksum.write_text(f"{sha256(destination)}  {destination.name}\n", encoding="ascii")
    return destination


def unpack_model(source: str | Path) -> str:
    with zipfile.ZipFile(source) as archive:
        info = archive.getinfo("MODEL_PACK.json")
        if info.file_size > 32768:
            raise ValueError("模型包清单过大")
        manifest = json.loads(archive.read(info))
        identifier = manifest.get("model") if isinstance(manifest, dict) and manifest.get("format") == 1 else None
        if identifier not in CATALOG:
            raise ValueError("不支持的模型包")
        _require_consent(identifier)
        files = CATALOG[identifier]["files"]
        expected = {".models/" + name: (size, digest) for name, _, size, digest in files}
        names = archive.namelist()
        if len(names) != len(expected) + 1 or set(names) != set(expected) | {"MODEL_PACK.json"}:
            raise ValueError("模型包包含未知或重复文件")
        with tempfile.TemporaryDirectory(prefix="biliktv-model-pack-") as folder:
            staging = Path(folder)
            for name, (size, digest) in expected.items():
                info = archive.getinfo(name)
                if info.file_size != size or (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("模型包文件大小或类型无效")
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as entry, target.open("xb") as output:
                    while chunk := entry.read(1024 * 1024):
                        written += len(chunk)
                        if written > size:
                            raise ValueError("模型包文件超出预期大小")
                        output.write(chunk)
                if written != size or sha256(target) != digest:
                    raise ValueError("模型包完整性校验失败")
            for name, _, size, digest in files:
                target = model_path(name)
                with model_lock(target):
                    if target.is_file() and target.stat().st_size == size and sha256(target) == digest:
                        continue
                    partial = target.with_suffix(target.suffix + ".part")
                    shutil.copyfile(staging / ".models" / name, partial)
                    os.replace(partial, target)
    return identifier


# Probe remote download URLs and mirrors via 1-byte Range request to confirm availability and byte size.
def verify_sources(identifier: str | None = None, timeout: float = 12.0) -> list[dict]:
    _require_consent(identifier)
    targets = [identifier] if identifier else [k for k in CATALOG if k != "hypersync" or hypersync_accepted()]
    results = []
    for model_id in targets:
        for name, url, expected_size, _ in CATALOG[model_id]["files"]:
            probes = []
            for candidate in candidate_urls(url, name):
                try:
                    with requests.get(
                        candidate,
                        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", "Range": "bytes=0-0"},
                        stream=True,
                        timeout=timeout,
                    ) as resp:
                        status = resp.status_code
                        encoding = resp.headers.get("Content-Encoding", "").strip().lower()
                        content_range = resp.headers.get("Content-Range", "")
                        content_len = resp.headers.get("Content-Length", "")
                        remote_size = None
                        if encoding not in ("", "identity"):
                            # Transparently compressed text asset: verify full body length when small.
                            body = resp.content if expected_size <= 262144 else b""
                            remote_size = len(body) if body else None
                        elif status == 206 and "/" in content_range:
                            total_part = content_range.rsplit("/", 1)[-1]
                            if total_part.isdigit():
                                remote_size = int(total_part)
                        elif status == 200 and content_len.isdigit():
                            remote_size = int(content_len)
                        ok = status in (200, 206) and remote_size == expected_size
                        probes.append({"url": candidate, "status": status, "remote_size": remote_size, "ok": ok})
                except requests.RequestException as error:
                    probes.append({"url": candidate, "status": None, "error": type(error).__name__, "ok": False})
            results.append({
                "model": model_id,
                "file": name,
                "expected_size": expected_size,
                "healthy": any(item["ok"] for item in probes),
                "sources": probes,
            })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    dl = sub.add_parser("download")
    dl.add_argument("model", choices=CATALOG)
    pk = sub.add_parser("pack")
    pk.add_argument("model", choices=CATALOG)
    pk.add_argument("destination", type=Path)
    up = sub.add_parser("unpack")
    up.add_argument("source", type=Path)
    vf = sub.add_parser("verify-sources")
    vf.add_argument("model", nargs="?", choices=CATALOG)
    args = parser.parse_args()
    if args.command == "download":
        prepare(args.model)
        print("Model verified:", args.model)
    elif args.command == "pack":
        print(pack_model(args.model, args.destination))
    elif args.command == "verify-sources":
        report = verify_sources(args.model)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not all(item["healthy"] for item in report):
            sys.exit(1)
    else:
        print("Model installed:", unpack_model(args.source))


if __name__ == "__main__":
    main()
# endregion
