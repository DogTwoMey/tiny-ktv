import argparse
import json
from pathlib import Path

import numpy as np


def chord_label(segment):
    if segment['root'] is None or segment['quality'] == 'N':
        return 'N'
    if segment['quality'] == 'other' and not segment.get('pitches'):
        if not segment.get('symbol'):
            raise ValueError('Extended chords require a symbol or pitch classes')
        return segment['symbol']
    root = int(segment['root'])
    label = ('C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B')[root]
    if segment['quality'] == 'other':
        degrees = ('1', 'b2', '2', 'b3', '3', '4', 'b5', '5', 'b6', '6', 'b7', '7')
        label += ':(' + ','.join(degrees[pitch] for pitch in sorted({(p-root)%12 for p in segment['pitches']})) + ')'
    else:
        label += ':' + segment['quality']
    if segment.get('bass') is not None:
        label += '/' + ('1', 'b2', '2', 'b3', '3', '4', 'b5', '5', 'b6', '6', 'b7', '7')[(segment['bass'] - root) % 12]
    return label


def evaluate_analysis(reference_intervals, reference_labels, analysis):
    import mir_eval
    reference_intervals = np.asarray(reference_intervals, dtype=float)
    if reference_intervals.size == 0:
        raise ValueError('Reference intervals must be nonempty')
    mir_eval.util.validate_intervals(reference_intervals)
    if (len(reference_intervals) != len(reference_labels) or not np.isfinite(reference_intervals).all()
            or np.any(reference_intervals[:, 1] <= reference_intervals[:, 0])
            or not np.allclose(reference_intervals[:-1, 1], reference_intervals[1:, 0], atol=1e-6, rtol=0)):
        raise ValueError('Reference intervals must be continuous, ordered, and nonempty')
    start, end = reference_intervals[0, 0], reference_intervals[-1, 1]
    intervals, labels = [], []
    previous = start
    for segment in analysis['segments']:
        left, right = max(start, segment['start']), min(end, segment['end'])
        if left >= right:
            continue
        if left < previous - 1e-6:
            raise ValueError('Estimated intervals overlap or are unordered')
        if left > previous + 1e-6:
            intervals.append([previous - start, left - start])
            labels.append('N')
        intervals.append([left - start, right - start])
        labels.append(chord_label(segment))
        previous = right
    if previous < end:
        intervals.append([previous - start, end - start])
        labels.append('N')
    intervals = np.asarray(intervals)
    scores = mir_eval.chord.evaluate(reference_intervals - start, reference_labels, intervals, labels)
    return {'start': float(start), 'end': float(end), 'duration_seconds': float(end - start),
            'metrics': {key: float(scores[key]) for key in ('root', 'triads', 'triads_inv', 'tetrads', 'overseg', 'underseg')},
            'no_chord_seconds': float(sum(b - a for (a, b), label in zip(intervals, labels) if label == 'N'))}


def main():
    parser = argparse.ArgumentParser(description='Evaluate saved harmony against a continuous time-aligned LAB reference.')
    parser.add_argument('reference', type=Path)
    parser.add_argument('analysis', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    import mir_eval
    intervals, labels = mir_eval.io.load_labeled_intervals(str(args.reference))
    bundle = json.loads(args.analysis.read_text(encoding='utf-8-sig'))
    records = bundle.get('analyses') or {'analysis': {'analysis': bundle.get('analysis', bundle)}}
    scores = {name: evaluate_analysis(intervals, labels, record['analysis']) for name, record in records.items()}
    report = json.dumps({'reference': args.reference.name, 'scores': scores}, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(report + '\n', encoding='utf-8')
    print(report)


if __name__ == '__main__':
    main()
