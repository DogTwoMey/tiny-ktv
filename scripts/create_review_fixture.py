"""Create an original synthetic project for reproducible Studio UI acceptance."""
import argparse
import json
import math
import struct
import wave
from pathlib import Path

from biliktv.core.config import Runner
from biliktv.media.sources import LocalSource
from biliktv.lyrics.subtitles import save_project


def create_fixture(folder):
    """Write short tones and original multilingual duet lyrics in a new folder."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    duration, rate = 12, 44100
    for name, frequency in (("source", 440), ("instrumental", 220), ("vocals", 440), ("male", 330), ("female", 550)):
        with wave.open(str(folder / f"{name}.wav"), "wb") as output:
            output.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            for second in range(duration):
                data = bytearray()
                for sample in range(rate):
                    t = second + sample / rate
                    value = int(3500 * math.sin(2 * math.pi * frequency * t) * (.5 + .5 * math.sin(2 * math.pi * 2 * t)))
                    data += struct.pack("<hh", value, value)
                output.writeframes(data)
    runner = Runner()
    source = LocalSource(folder / "source.wav", runner=runner).acquire(folder)
    runner.ffmpeg("-i", source["video"], "-i", folder / "instrumental.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-shortest", folder / "preview.mp4")
    runner.ffmpeg("-i", folder / "source.wav", "-ac", "1", "-ar", "22050", folder / "review.wav")
    cues = []
    for start, end, role, text, ruby in ((1, 4, "male", "春风轻轻吹", ""), (2, 5, "female", "Sing together", ""), (6, 9, "duet", "未来へ", "みらいへ")):
        cues.append({"start": start, "end": end, "role": role, "reviewed": True,
                     "tokens": [{"text": text, "ruby": ruby}], "words": [{"text": text, "start": start + .2, "end": end - .2}]})
    project = {"version": 1, "title": "Studio 合成验收 · Duet", "language": "ja", "key": 0,
               "duration": duration, "video": "source-video.mp4", "audio": "instrumental.wav", "cues": cues,
               "stems": {name: f"{name}.wav" for name in ("source", "instrumental", "vocals", "male", "female")},
               "subtitle_style": {"mode": "karaoke", "font_size": 48, "color": "#FFD54F", "bottom": 110, "next_line": True, "countdown": True}}
    save_project(folder / "subtitles.json", project)
    print(json.dumps({"project": str(folder / "subtitles.json"), "duration": duration}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    create_fixture(parser.parse_args().directory)
