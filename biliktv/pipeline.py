import os
import re
import tempfile
import uuid
import json
import shutil
from pathlib import Path
from .runtime import DATA_ROOT, PACKAGED, Runner, media_environment, separator_command, transcription_command

MODES = {"all": "消除全部人声", "male": "仅消除男声（实验性）", "female": "仅消除女声（实验性）", "none": "保留人声"}
PITCH_MIN, PITCH_MAX = -6, 6


def pitch_filter(key):
    if isinstance(key, bool) or not isinstance(key, int) or not PITCH_MIN <= key <= PITCH_MAX:
        raise ValueError(f"升降调范围为 {PITCH_MIN} 至 {PITCH_MAX:+d} 半音")
    if not key:
        return "anull"
    factor = 2 ** (key / 12)
    # atempo restores duration after resampling, preserving A/V sync.
    return f"asetrate=44100*{factor:.12f},aresample=44100,atempo={1/factor:.12f}"


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:100]
    if not name or name.split('.')[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(10)], *[f"LPT{i}" for i in range(10)]}:
        name = "BiliKTV_" + name
    return name


def render(video, audio, output, key, runner, subtitles=None, compatible=False):
    import av
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        duration = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / 1_000_000
        if (subtitles or compatible) and stream.codec_context.color_trc in (16, 18):
            raise ValueError("当前字幕烧录支持 SDR 视频；请先将 HDR 源转换为 SDR 后再导出")
    if duration <= 0:
        raise ValueError("无法确定视频时长")
    output = Path(output)
    if output.exists():
        raise FileExistsError("输出文件已存在，请选择其他文件名")
    part = output.with_name(f".{output.stem}-{uuid.uuid4().hex}.part{output.suffix}")
    video_args = (["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
                  if compatible else ["-c:v", "copy"])
    if subtitles:
        def filter_path(path):
            """Escape both FFmpeg filter layers, including Windows drive colons."""
            escaped = str(Path(path).resolve()).replace("\\", "/")
            for char in ("\\", "'", ":"):
                escaped = escaped.replace(char, "\\" + char)
            return escaped.replace("\\", "\\\\").replace("'", "\\'").replace(",", "\\,").replace(";", "\\;").replace("[", "\\[").replace("]", "\\]")
        effect = "ass=filename=" + filter_path(subtitles)
        if os.environ.get("BILIKTV_FONT"):
            from .subtitles import font_path
            effect += ":fontsdir=" + filter_path(font_path().parent)
        video_args = ["-vf", effect, "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
    try:
        runner.ffmpeg("-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
            "-map_metadata", "0", *video_args, "-af", f"aresample=44100,{pitch_filter(key)},apad",
            "-c:a", "aac", "-b:a", "320k", "-ar", "44100", "-t", f"{duration:.9f}", "-movflags", "+faststart", part)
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


def make_ktv(bridge, link, page, mode, key, output_dir, progress, runner=None, local_video=None, subtitle_options=None, compatible=False, source_provider=None):
    runner = runner or Runner()
    pitch_filter(key)
    if mode not in MODES:
        raise ValueError("未知人声处理模式")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    workspace = DATA_ROOT / ".work"
    workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="job-", dir=workspace) as temp:
        work = Path(temp)
        from .sources import BilibiliSource, LocalSource
        source_provider = source_provider or (LocalSource(local_video) if local_video else BilibiliSource(bridge, link))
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
        if mode != "none" or subtitle_options:
            progress("正在使用内置模型分离人声…" if PACKAGED else "正在本地分离人声；首次运行可能需要下载模型…")
            runner.run(separator_command(wav, work, mode if mode != "none" else "all"), env=media_environment())
            processed = work / "processed.wav" if mode != "none" else wav
            if not processed.exists():
                raise RuntimeError("分离器未生成所需音轨")
        if subtitle_options:
            from .subtitles import save_project
            import av
            if subtitle_options.get("source") == "import":
                result = {"language": subtitle_options["language"] or "zh", "cues": []}
            else:
                progress("本地生成字幕草稿；首次使用需下载 Whisper 模型（turbo 约 1.6 GB）…")
                draft = work / "draft.json"
                runner.run(transcription_command(work / "vocals.wav", draft, subtitle_options["model"], subtitle_options["language"]), env=media_environment())
                result = json.loads(draft.read_text(encoding="utf-8"))
            with av.open(str(video)) as container:
                stream = container.streams.video[0]
                duration = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / 1_000_000
            for cue in result["cues"]:
                cue["end"] = min(cue["end"], duration)
            result["cues"] = [cue for cue in result["cues"] if cue["start"] < cue["end"]]
            folder = output_dir / (safe_name(title) + "_subtitles_" + uuid.uuid4().hex[:8])
            folder.mkdir()
            try:
                # Keep self-contained media for review and future exports after temporary cleanup.
                shutil.copy2(video, folder / ("video" + Path(video).suffix))
                shutil.copy2(processed, folder / "audio.wav")
                runner.ffmpeg("-i", wav, "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", folder / "review.wav")
                runner.ffmpeg("-i", work / "vocals.wav", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", folder / "vocals.wav")
                runner.check()
                result.update(version=1, title=title, duration=duration, key=key,
                              video="video" + Path(video).suffix, audio="audio.wav", reference=None)
                path = folder / "subtitles.json"
                save_project(path, result)
                progress("字幕草稿已保存，请在编辑器中审核后导出")
                return path
            except BaseException:
                shutil.rmtree(folder)
                raise
        progress(f"升降调 {key:+d} 半音并合成原画视频…")
        output = output_dir / (safe_name(title) + f"_P{page}_{mode}_{key:+d}key_{uuid.uuid4().hex[:8]}.mp4")
        return render(video, processed, output, key, runner, compatible=compatible)
