import shutil
import tempfile
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf

from ..harmony.analyzer import validate_analysis
from ..harmony.service import HarmonyService
from ..lyrics.subtitles import save_project


def create_example(studio):
    def action(runner, progress, _):
        progress('生成离线练习示例…')
        with tempfile.TemporaryDirectory(prefix='.example-', dir=studio.output) as temporary:
            folder = Path(temporary)
            rate = 22050
            t = np.arange(rate * 4) / rate
            chords = [(0, [0, 4, 7]), (9, [0, 3, 7]), (5, [0, 4, 7]), (7, [0, 4, 7, 10])]
            chunks = []
            for root, intervals in chords:
                frequencies = 440 * 2 ** ((48 + root + np.array(intervals) - 69) / 12)
                signal = sum(np.sin(2 * np.pi * f * t) for f in frequencies) * .1
                signal[:220] *= np.linspace(0, 1, 220)
                signal[-220:] *= np.linspace(1, 0, 220)
                chunks.append(signal)
            sf.write(folder / 'audio.wav', np.concatenate(chunks), rate, subtype='PCM_16')
            shutil.copy2(folder / 'audio.wav', folder / 'review.wav')
            runner.ffmpeg('-f', 'lavfi', '-i', 'color=c=0x20333c:s=640x360:r=25:d=16', '-i', folder / 'audio.wav',
                          '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', folder / 'video.mp4')
            shutil.copy2(folder / 'video.mp4', folder / 'preview.mp4')
            analysis = validate_analysis({'version': 1, 'duration': 16., 'hop_seconds': .2, 'method': 'spectral-example',
                'key': {'root': 0, 'mode': 'major', 'confidence': 1., 'reviewed': True},
                'segments': [{'start': float(i * 4), 'end': float((i + 1) * 4), 'root': root,
                    'quality': quality, 'confidence': 1., 'reviewed': True} for i, ((root, _), quality) in enumerate(zip(chords, ('maj', 'min', 'maj', '7')))],
                'chroma': [], 'warnings': ['合成示例和弦由生成器定义，可修改练习。']})
            fingerprint = studio.source_fingerprint(folder / 'audio.wav')
            record = {'analysis': analysis, 'binding': {'selector': 'source', 'fingerprint': fingerprint}}
            (folder / 'harmony').mkdir()
            shutil.copy2(folder / 'audio.wav', folder / HarmonyService.audio_name(record))
            save_project(folder / 'project.json', {'version': 1, 'title': '离线练习示例', 'language': 'zh', 'duration': 16.,
                'key': 0, 'video': 'video.mp4', 'audio': 'audio.wav', 'stems': {'source': 'audio.wav'}, 'harmony': record,
                'practice_bookmarks': [{'id': 'example-loop', 'name': '第二句循环', 'start': 4., 'end': 8.,
                    'rate': 1., 'repeats': 3, 'count_in': 4, 'bpm': 120., 'rest': 1.}],
                'cues': [{'start': float(i * 4), 'end': float(i * 4 + 3), 'tokens': [{'text': text, 'ruby': ''}], 'reviewed': True}
                    for i, text in enumerate(('从这一句开始练习', '选中第二句循环试听', '保存歌词再检查和弦', '导出之后继续编辑'))]})
            runner.check()
            target = studio.output / ('example_' + uuid.uuid4().hex[:12])
            folder.rename(target)
        return studio.register(target / 'project.json', example_license='CC0-1.0')
    return studio.submit('离线练习示例', action, recipe={'operation': 'example'})
