import os
import re
import tempfile
import uuid
import json
import shutil
from pathlib import Path
from ..core.config import DATA_ROOT, PACKAGED, Runner, media_environment, separator_command, transcription_command

MODES = {"all": "消除全部人声", "male": "仅消除男声（实验性）", "female": "仅消除女声（实验性）", "none": "保留人声"}
PITCH_MIN, PITCH_MAX = -12, 12


def pitch_filter(key, sample_rate=44100):
    if isinstance(key, bool) or not isinstance(key, int) or not PITCH_MIN <= key <= PITCH_MAX:
        raise ValueError(f"升降调范围为 {PITCH_MIN} 至 {PITCH_MAX:+d} 半音")
    if not key:
        return "anull"
    factor = 2 ** (key / 12)
    # atempo restores duration after resampling, preserving A/V sync.
    return f"asetrate={sample_rate}*{factor:.12f},aresample={sample_rate},atempo={1/factor:.12f}"


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:100]
    if not name or name.split('.')[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(10)], *[f"LPT{i}" for i in range(10)]}:
        name = "BiliKTV_" + name
    return name


def render(video, audio, output, key, runner, subtitles=None, compatible=False, tempo=1, sample_rate=44100, fontsdir=None):
    """Mux prepared audio and retime video; audio must already match the tempo."""
    if type(tempo) not in (int, float) or not .5 <= tempo <= 1.5:
        raise ValueError("速度范围为 0.5 至 1.5 倍")
    if sample_rate not in (44100, 48000):
        raise ValueError("导出采样率需要为 44100 或 48000 Hz")
    import av
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        duration = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / 1_000_000
        if (subtitles or compatible or tempo != 1) and stream.codec_context.color_trc in (16, 18):
            raise ValueError("当前视频重编码支持 SDR 视频；请先将 HDR 源转换为 SDR 后再导出")
    if duration <= 0:
        raise ValueError("无法确定视频时长")
    output = Path(output)
    if output.exists():
        raise FileExistsError("输出文件已存在，请选择其他文件名")
    part = output.with_name(f".{output.stem}-{uuid.uuid4().hex}.part{output.suffix}")
    video_args = (["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
                  if compatible else ["-c:v", "copy"])
    effects = []
    if tempo != 1:
        effects.append(f"setpts=(PTS-STARTPTS)/{tempo:.12f}")
    if subtitles:
        def filter_path(path):
            """Escape both FFmpeg filter layers, including Windows drive colons."""
            escaped = str(Path(path).resolve()).replace("\\", "/")
            for char in ("\\", "'", ":"):
                escaped = escaped.replace(char, "\\" + char)
            return escaped.replace("\\", "\\\\").replace("'", "\\'").replace(",", "\\,").replace(";", "\\;").replace("[", "\\[").replace("]", "\\]")
        effect = "ass=filename=" + filter_path(subtitles)
        if fontsdir:
            effect += ":fontsdir=" + filter_path(fontsdir)
        elif os.environ.get("BILIKTV_FONT"):
            from ..lyrics.subtitles import font_path
            effect += ":fontsdir=" + filter_path(font_path().parent)
        effects.append(effect)
    if effects:
        video_args = ["-vf", ",".join(effects), "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
    try:
        runner.ffmpeg("-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
            "-map_metadata", "0", *video_args, "-af", f"aresample={sample_rate},{pitch_filter(key, sample_rate)},apad",
            "-c:a", "aac", "-b:a", "320k", "-ar", str(sample_rate), "-t", f"{duration / tempo:.9f}", "-movflags", "+faststart", part)
        runner.check()
        # On Windows rename fails if another job has created the target meanwhile.
        if os.name == "nt":
            part.rename(output)
        else:
            os.link(part, output)
            part.unlink()
        return output
    finally:
        part.unlink(missing_ok=True)


def make_ktv(bridge, link, page, mode, key, output_dir, progress, runner=None, local_video=None, subtitle_options=None, compatible=False, source_provider=None, keep_project=False, separation_quality="standard", separation_model=None):
    runner = runner or Runner()
    pitch_filter(key)
    if mode not in MODES:
        raise ValueError("未知人声处理模式")
    if separation_quality not in ("standard", "quality"):
        raise ValueError("未知分离质量设置")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    workspace = DATA_ROOT / ".work"
    workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="job-", dir=workspace) as temp:
        work = Path(temp)
        from .sources import BilibiliSource, LocalSource
        source_provider = source_provider or (LocalSource(local_video, runner=runner) if local_video else BilibiliSource(bridge, link))
        progress("读取本地视频…" if local_video else "下载当前账号可用的最高画质…")
        runner.check()
        source = source_provider.acquire(work, page)
        runner.check()
        title = source["title"]
        if "segments" in source:
            concat = work / "segments.txt"
            concat.write_text("\n".join("file '" + Path(p).name + "'" for p in source["segments"]), encoding="utf-8")
            video = audio = work / "source.mp4"
            runner.ffmpeg("-f", "concat", "-safe", "1", "-i", concat, "-c", "copy", video)
        else:
            video, audio = source["video"], source["audio"]
            if "width" in source:
                progress(f"已下载 {source['width']} × {source['height']} 原始视频")
        progress("提取无损音频…")
        wav = work / "source.wav"
        runner.ffmpeg("-i", audio, "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_f32le", wav)
        processed = wav
        singer_mode = (subtitle_options or {}).get("singer_mode", "gender")
        if mode != "none" or (subtitle_options and subtitle_options.get("source", "transcribe") == "transcribe"):
            from ..core.models import CATALOG, model_path
            identify = separation_model != "vocal" and singer_mode != "off" and bool(subtitle_options) and (
                subtitle_options.get("source") == "transcribe" or mode != "none")
            separation_mode = mode if mode in ("male", "female") else "roles" if identify or separation_model == "gender" else mode if mode != "none" else "all"
            from .separate import separation_model as resolve_model
            selected_model = resolve_model(separation_mode, separation_model)
            files = CATALOG[selected_model]["files"]
            missing = any(not model_path(name).is_file() or model_path(name).stat().st_size != size for name, _, size, _ in files)
            if missing and separation_mode == "roles" and subtitle_options and subtitle_options.get("source") == "online":
                raise ValueError("男女声分离模型尚未缓存，请先在本地模型中准备")
            progress("正在准备人声分离模型…" if missing else "正在本地分离人声…")
            command = separator_command(wav, work, separation_mode, separation_quality, separation_model) if separation_model else separator_command(wav, work, separation_mode, separation_quality)
            runner.run(command, env=media_environment())
            processed = work / "processed.wav" if mode != "none" else wav
            if not processed.exists():
                raise RuntimeError("分离器未生成所需音轨")
        if subtitle_options or keep_project:
            from ..lyrics.subtitles import save_project
            import av
            if not subtitle_options or subtitle_options.get("source") in ("import", "online"):
                result = {"language": (subtitle_options or {}).get("language") or "zh", "cues": []}
            else:
                from ..core.models import CATALOG, model_path
                name, _, size, _ = CATALOG[subtitle_options["model"]]["files"][0]
                missing = not model_path(name).is_file() or model_path(name).stat().st_size != size
                progress("正在准备歌词识别模型…" if missing else "正在本地识别歌词…")
                draft = work / "draft.json"
                runner.run(transcription_command(work / "vocals.wav", draft, subtitle_options["model"], subtitle_options["language"]), env=media_environment())
                result = json.loads(draft.read_text(encoding="utf-8"))
            with av.open(str(video)) as container:
                stream = container.streams.video[0]
                duration = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / 1_000_000
            for cue in result["cues"]:
                cue["end"] = min(cue["end"], duration)
            result["cues"] = [cue for cue in result["cues"] if cue["start"] < cue["end"]]
            if subtitle_options and subtitle_options.get("source") == "transcribe" and singer_mode != "off" and separation_model != "vocal" and result["cues"]:
                from .singers import identify_singers
                progress("识别歌词中的男声与女声…")
                result = identify_singers(result, work / "male.wav", work / "female.wav", "gender")
                runner.check()
            folder = output_dir / (safe_name(title) + "_project_" + uuid.uuid4().hex[:8])
            folder.mkdir()
            try:
                # Keep self-contained media for review and future exports after temporary cleanup.
                shutil.copy2(video, folder / ("video" + Path(video).suffix))
                shutil.copy2(processed, folder / "audio.wav")
                runner.ffmpeg("-i", wav, "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", folder / "review.wav")
                stems = {}
                (folder / "stems").mkdir()
                for name in ("source", "instrumental", "vocals", "male", "female"):
                    stem = work / (name + ".wav")
                    if stem.is_file():
                        shutil.copy2(stem, folder / "stems" / stem.name)
                        stems[name] = "stems/" + stem.name
                if (work / "vocals.wav").is_file():
                    runner.ffmpeg("-i", work / "vocals.wav", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", folder / "vocals.wav")
                receipt = work / "inference.json"
                if receipt.is_file():
                    shutil.copy2(receipt, folder / receipt.name)
                    result["inference"] = json.loads(receipt.read_text(encoding="utf-8"))
                runner.check()
                result.update(version=1, title=title, duration=duration, key=key,
                              video="video" + Path(video).suffix, audio="audio.wav", reference=None,
                              stems=stems, separation_mode=mode, separation_quality=separation_quality,
                              transcription_model=(subtitle_options or {}).get("model", "turbo"),
                              singer_mode="gender" if singer_mode == "voices" else singer_mode)
                path = folder / "subtitles.json"
                save_project(path, result)
                progress("制作工程已保存，可调整混音、歌词并导出素材")
                return path
            except BaseException:
                shutil.rmtree(folder)
                raise
        progress(f"升降调 {key:+d} 半音并合成原画视频…")
        output = output_dir / (safe_name(title) + f"_P{page}_{mode}_{key:+d}key_{uuid.uuid4().hex[:8]}.mp4")
        return render(video, processed, output, key, runner, compatible=compatible)
