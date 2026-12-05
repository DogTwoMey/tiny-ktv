import importlib.metadata
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from biliktv.harmony.harmony_structure import track_beats


def main():
    expected = np.arange(1., 11., .5)
    probabilities = np.full(600, .01)
    probabilities[(expected * 50).astype(int)] = .98
    actual = track_beats(probabilities, 50)
    if len(actual) != len(expected) or np.max(abs(actual - expected)) > .04:
        raise RuntimeError('节拍解码器校验失败')
    receipt = {'decoder': 'madmom-BeatDBN', 'version': importlib.metadata.version('madmom'),
               'source': json.loads(importlib.metadata.distribution('madmom').read_text('direct_url.json') or '{}'),
               'fps': 50, 'min_bpm': 55, 'max_bpm': 215, 'transition_lambda': 100, 'threshold': .5}
    target = Path(sys.prefix).parent / 'structure' / 'beat-dbn.json'
    if not (target.parent / 'ready.json').is_file():
        raise RuntimeError('请在已准备的 ChordFormer 环境运行本检查')
    target.write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
