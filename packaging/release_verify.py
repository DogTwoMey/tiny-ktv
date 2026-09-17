import argparse
import json
import os
from pathlib import Path
import tempfile
import sys
import traceback


def main(args):
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--full", action="store_true")
    options = parser.parse_args(args)
    report = {"ok": False, "checks": [], "offline": options.offline}
    destination = Path(options.report)
    try:
        from biliktv.runtime import ROOT, DATA_ROOT, Bridge, Runner, ffmpeg_path, transcription_command, media_environment
        assert sys.flags.isolated, "Python must run isolated"
        assert Path(sys.base_prefix).resolve() == (ROOT / "runtime/python").resolve()
        for value in sys.path:
            assert Path(value).resolve().is_relative_to(ROOT), "Unexpected external Python path"
        import av
        import numpy
        import torch
        import onnxruntime
        import tkinter
        import numba.np.ufunc.tbbpool
        for module in (av, numpy, onnxruntime, torch, tkinter):
            assert Path(module.__file__).resolve().is_relative_to(ROOT)
        assert torch.version.cuda == "13.0", "Release must contain CUDA-enabled PyTorch"
        onnxruntime.preload_dlls()
        assert "CUDAExecutionProvider" in onnxruntime.get_available_providers()
        from biliktv.separate import select_device
        device, reason = select_device()
        report["compute"] = {"device": device.type, "fallback_reason": reason, "torch": torch.__version__, "cuda": torch.version.cuda}
        report["inference"] = []
        report["checks"].append("Isolated bundled CPython and native ML libraries")
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel.GetModuleHandleW.restype = ctypes.c_void_p
        kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
        for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll", "msvcp140.dll", "tbb12.dll"):
            handle = kernel.GetModuleHandleW(dll)
            assert handle, f"Native runtime not loaded: {dll}"
            location = ctypes.create_unicode_buffer(32768)
            assert kernel.GetModuleFileNameW(handle, location, len(location))
            assert Path(location.value).resolve().is_relative_to(ROOT), f"External native runtime: {dll}"
        if device.type == "cuda":
            for dll in ("cudart64_13.dll", "cublas64_13.dll", "cudnn64_9.dll"):
                handle = kernel.GetModuleHandleW(dll)
                assert handle, f"CUDA library not loaded: {dll}"
                location = ctypes.create_unicode_buffer(32768)
                assert kernel.GetModuleFileNameW(handle, location, len(location))
                assert Path(location.value).resolve().is_relative_to(ROOT), f"External CUDA runtime: {dll}"
        report["checks"].append("VC, TBB and active CUDA DLLs loaded from the bundle")
        bridge = Bridge()
        try:
            assert bridge.call("ping") == {"ready": True}
            assert bridge.call("logout") == {"authenticated": False}
        finally:
            bridge.close()
        report["checks"].append("Self-contained .NET bridge without installed runtime")
        from biliktv.app import App
        app = App()
        app.withdraw()
        app.update()
        assert app.mode.get() == "all"
        assert tuple(app.key["values"]) == tuple(f"{key:+d}" for key in range(-6, 7))
        assert app.key.get() == "+0"
        app.destroy()
        report["checks"].append("Tk/Tcl and complete desktop initialization")
        from biliktv.pipeline import make_ktv
        from biliktv.separate import prepare_models
        prepare_models("male")
        report["checks"].append("All bundled model weights and metadata hashes")
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="release-verify-", dir=DATA_ROOT) as temporary:
            work = Path(temporary)
            class VerifiedRunner(Runner):
                def run(self, args, env=None):
                    result = super().run(args, env=env)
                    if "separate" in args:
                        receipt = json.loads((Path(args[-2]) / "inference.json").read_text(encoding="utf-8"))
                        assert receipt["device"] == device.type
                        assert all(stage["backend"] in (("cuda", "CUDAExecutionProvider") if device.type == "cuda" else ("cpu", "CPUExecutionProvider")) for stage in receipt["stages"])
                        report["inference"].append(receipt)
                    return result
            runner = VerifiedRunner()
            source = work / "输入 test.mp4"
            runner.ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3",
                          "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-ac", "2",
                          "-c:v", "libx264", "-c:a", "aac", "-t", "3", source)
            modes = ("none", "all", "male", "female") if options.full else ("none",)
            for mode, key in [("none", -6)] + [(mode, 6) for mode in modes]:
                output = make_ktv(None, None, 1, mode, key, work,
                                  lambda text: None, runner, local_video=source)
                with av.open(str(output)) as media:
                    video = media.streams.video[0]
                    assert (video.width, video.height) == (320, 180)
                    assert abs(media.duration / 1_000_000 - 3) < 0.1
                    assert media.streams.audio
                if mode == "none":
                    import soundfile
                    decoded = work / f"pitch-{key:+d}.wav"
                    runner.ffmpeg("-i", output, "-vn", "-ac", "1", decoded)
                    samples, rate = soundfile.read(decoded)
                    segment = samples[rate:2 * rate]
                    frequency = numpy.fft.rfftfreq(len(segment), 1 / rate)[numpy.argmax(abs(numpy.fft.rfft(segment)))]
                    assert abs(frequency - 440 * 2 ** (key / 12)) < 3
                report["checks"].append(f"Offline video export: {mode}, {key:+d} semitones")
            from biliktv.subtitles import annotate, save_project, export_project, replace_lyrics, cue_text
            from biliktv.subtitle_timeline import WaveAudio, waveform
            from biliktv.lyrics_api import default_config, save_config, load_config
            from biliktv.subtitle_editor import SubtitleEditor
            from biliktv.transcribe import prepare_model
            model_path, model_hash = prepare_model("turbo")
            assert model_path.is_relative_to(ROOT), "Whisper must be bundled"
            report["whisper_model_sha256"] = model_hash
            tokens = annotate("未来へ歌おう", "ja")
            assert any(token["ruby"] for token in tokens)
            audio = work / "audio.wav"
            runner.ffmpeg("-i", source, "-vn", "-ac", "1", "-ar", "22050", audio)
            (work / "review.wav").write_bytes(audio.read_bytes())
            assert waveform(audio)
            transport = WaveAudio(audio)
            try:
                assert abs(transport.duration() - 3) < .1
                transport.play(.5, 1)
                transport.pause()
                assert .5 <= transport.position() <= 1
            finally:
                transport.close()
            project = {"version": 1, "title": "Subtitle verification", "language": "ja", "duration": 3.0,
                       "key": 0, "video": source.name, "audio": audio.name, "reference": None,
                       "subtitle_style": {"mode": "sweep", "next_line": True, "countdown": True},
                       "cues": [{"start": 0.5, "end": 2.5, "tokens": tokens, "reviewed": True}]}
            reflowed, _ = replace_lyrics(project, "未来へ\n歌おう")
            assert [cue_text(cue) for cue in reflowed["cues"]] == ["未来へ", "歌おう"]
            project_path = work / "subtitles.json"
            save_project(project_path, project)
            subtitle_video = export_project(project_path, runner)
            with av.open(str(subtitle_video)) as media:
                assert media.streams.video[0].width == 320
            gui = App()
            gui.withdraw()
            editor = SubtitleEditor(gui, project_path)
            editor.withdraw()
            gui.update()
            main_status = gui.status.get()
            gui.background(lambda: "Retrieval completed", editor.status.set, owner=editor)
            gui.worker.join(2)
            gui.drain()
            assert editor.status.get() == "Retrieval completed" and gui.status.get() == main_status
            assert not gui.busy and gui.task_owner is None
            assert editor.reviewed.get()
            editor.text.set("{未来|あした}へ")
            assert not editor.reviewed.get()
            assert editor.save()
            editor.destroy()
            gui.destroy()
            config = default_config()
            config["providers"]["Qwen"]["api-token"] = "release-verification-not-a-real-key"
            config_path = work / "lyrics-api.dat"
            save_config(config, config_path)
            assert load_config(config_path) == config
            assert b"release-verification-not-a-real-key" not in config_path.read_bytes()
            report["checks"].append("Offline ruby dictionary, subtitle editor, ASS burn-in and encrypted API settings")
            report["checks"].append("Waveform, native audio transport, reference line breaks, sweep style and editor-scoped retrieval status")
            if options.full:
                draft = work / "transcribed.json"
                runner.run(transcription_command(audio, draft, "turbo", "ja"), env=media_environment())
                receipt = json.loads(draft.read_text(encoding="utf-8"))
                assert receipt["generator"]["device"] == device.type
                assert all(not cue["reviewed"] for cue in receipt["cues"])
                report["subtitle_inference"] = receipt["generator"]
                report["checks"].append("Bundled Whisper turbo offline inference on the selected device")
                from biliktv.runtime import alignment_command
                from biliktv.alignment import reference_project
                from biliktv.one_play import TapTiming
                fixture = ROOT / "runtime/app/fixtures/alignment.wav"
                import soundfile
                samples, sample_rate = soundfile.read(fixture)
                alignment_project = dict(project, language="en", duration=len(samples) / sample_rate)
                alignment_project = reference_project(alignment_project,
                    "The morning light is shining through the window.\nWe sing together and welcome a brand new day.")
                request, response = work / "align-request.json", work / "align-response.json"
                save_project(request, alignment_project)
                runner.run(alignment_command(fixture, request, response), env=media_environment())
                aligned = json.loads(response.read_text(encoding="utf-8"))
                assert aligned["alignment"]["device"] == device.type
                first, second = aligned["cues"]
                assert abs(first["start"] - 2.11) < .15 and abs(first["end"] - 4.11) < .2
                assert abs(second["start"] - 5.96) < .15 and abs(second["end"] - 8.22) < .2
                shifted_audio = work / "shifted.wav"
                soundfile.write(shifted_audio, numpy.concatenate([numpy.zeros(sample_rate), samples]), sample_rate)
                alignment_project["duration"] += 1
                save_project(request, alignment_project)
                runner.run(alignment_command(shifted_audio, request, response), env=media_environment())
                shifted = json.loads(response.read_text(encoding="utf-8"))
                assert abs(shifted["cues"][0]["start"] - first["start"] - 1) < .15
                tap = TapTiming(2, alignment_project["duration"])
                for t in (2, 5, 9):
                    tap.next(t)
                assert tap.apply(alignment_project)["cues"][1]["end"] == 9
                report["alignment_inference"] = aligned["alignment"]
                report["checks"].append("Offline forced alignment: known speech, leading silence, one-second audio shift and one-play timing")
        report["ok"] = True
    except Exception as error:
        report["error"] = str(error)
        report["traceback"] = traceback.format_exc()
    finally:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
