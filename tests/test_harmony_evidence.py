import copy

import numpy as np
import pytest

from biliktv.harmony.analyzer import validate_analysis
from biliktv.harmony.harmony_structure import acoustic_chords, chord_segments, make_bars, pitch_points


def evidence_analysis():
    chord = {'root': 0, 'quality': 'maj', 'confidence': .8, 'start': 0., 'end': 2.}
    bars = make_bars(np.array([0., 1., 2.]), [0., 2.])
    bars[0]['pattern'] = [0., 1., 0., 1.]
    return {'version': 1, 'duration': 2., 'hop_seconds': .2, 'key': None,
            'segments': [chord], 'chroma': [], 'method': 'structured', 'warnings': [],
            'structure': {'version': 1, 'beats': [0., 1., 2.], 'bars': bars,
                          'melody_source': 'vocals', 'melody_coverage': .5, 'method': 'test',
                          'raw_chords': [{**chord, 'end': .45}, {**chord, 'start': .45}],
                          'decoded_chords': [copy.deepcopy(chord)],
                          'pitch_trace': [{'time': .02, 'hz': 440., 'periodicity': .8, 'reliable': True},
                                          {'time': .04, 'hz': None, 'periodicity': .1, 'reliable': False}],
                          'evidence': {'device': 'cuda', 'models': [
                              {'name': name, 'device': 'cuda', 'method': 'test',
                               'weights': [{'name': 'model.pth', 'sha256': 'a' * 64}]}
                              for name in ('BeatThis', 'ChordFormer')],
                              'scores': [{'target': 'raw_chords', 'score_type': 'uncalibrated_acoustic_softmax'}],
                              'raw_chord_hop_seconds': 512 / 22050, 'raw_chord_sample_stride': 1,
                              'pitch_hop_seconds': .02, 'pitch_sample_stride': 1}}}


def test_old_structured_results_and_manual_edits_preserve_model_evidence():
    value = evidence_analysis()
    old = copy.deepcopy(value)
    for name in ('raw_chords', 'decoded_chords', 'pitch_trace', 'evidence'):
        old['structure'].pop(name)
    restored = validate_analysis(old)
    assert restored['structure']['raw_chords'] == []
    assert restored['structure']['evidence'] is None
    original = copy.deepcopy(value['structure'])
    value['segments'][0].update(root=7, start=.15, reviewed=True)
    saved = validate_analysis(value)
    assert saved['segments'][0]['root'] == 7
    assert saved['structure']['decoded_chords'][0]['root'] == 0
    assert saved['structure']['raw_chords'][0]['end'] == .45
    assert saved['structure']['pitch_trace'][1]['hz'] is None
    assert saved['structure']['evidence']['scores'][0]['is_probability'] is False
    assert value['structure'] == original


@pytest.mark.parametrize('change', [
    lambda s: s['raw_chords'][0].update(end=float('nan')),
    lambda s: s['raw_chords'][0].update(end=3.),
    lambda s: s['raw_chords'][0].update(reviewed=True),
    lambda s: s['raw_chords'][1].update(start=.2),
    lambda s: s['decoded_chords'][0].update(start=.2),
    lambda s: s['pitch_trace'][0].update(time=2.),
    lambda s: s['pitch_trace'][1].update(time=.02),
    lambda s: s['pitch_trace'][0].update(hz=float('inf')),
    lambda s: s['pitch_trace'][0].update(periodicity=1.1),
    lambda s: s['pitch_trace'][0].update(periodicity=.1),
    lambda s: s['pitch_trace'][1].update(reliable=True),
    lambda s: s.update(melody_source='unavailable'),
    lambda s: s.update(pitch_trace=s['pitch_trace'] * 2501),
    lambda s: s['evidence']['scores'][0].update(is_probability=True),
    lambda s: s['evidence']['models'][0]['weights'][0].update(sha256='missing'),
    lambda s: s['evidence']['models'][0]['weights'][0].update(name='C:/private/model.pth'),
])
def test_evidence_rejects_nonfinite_unordered_unbounded_or_misleading_values(change):
    value = evidence_analysis()
    change(value['structure'])
    with pytest.raises(ValueError):
        validate_analysis(value)


def test_raw_predictions_preserve_short_free_boundaries_and_actual_scores():
    candidates = [{'root': root, 'quality': 'maj', 'confidence': 0.} for root in (0, 7)]
    posterior = np.array([[.9, .1], [.8, .2], [.1, .9], [.7, .3]])
    raw, stride = acoustic_chords(posterior, .1, .35, candidates)
    assert stride == 1
    assert np.array([(s['start'], s['end']) for s in raw]) == pytest.approx(np.array([(0., .2), (.2, .3), (.3, .35)]))
    assert [s['root'] for s in raw] == [0, 7, 0]
    assert raw[0]['confidence'] == pytest.approx(.85)
    assert raw[0]['alternatives'][0]['confidence'] == pytest.approx(.15)
    decoded = chord_segments(np.array([0, 0]), np.array([[.9, .1], [.8, .2]]), [0., .175, .35], candidates)
    assert len(decoded) == 1 and decoded[0]['end'] == .35


def test_raw_predictions_record_sampling_only_when_run_count_exceeds_limit():
    candidates = [{'root': root, 'quality': 'maj', 'confidence': 0.} for root in (0, 7)]
    posterior = np.eye(2)[np.arange(40) % 2]
    raw, stride = acoustic_chords(posterior, .1, 4., candidates, max_segments=7)
    assert stride == 6 and len(raw) <= 7
    assert raw[0]['start'] == 0. and raw[-1]['end'] == 4.
    _, stride = acoustic_chords(np.tile([.9, .1], (40, 1)), .1, 4., candidates, max_segments=7)
    assert stride == 1


def test_pitch_trace_contains_observed_values_and_global_chunk_times():
    pitch = np.array([440., np.nan, 220., 0.])
    periodicity = np.array([.9, .8, .2, 0.])
    trace = pitch_points(pitch, periodicity, 1499, .02, 31., stride=1)
    assert [p['time'] for p in trace] == [29.98, 30., 30.02, 30.04]
    assert [p['reliable'] for p in trace] == [True, False, False, False]
    assert [p['hz'] for p in trace] == [440., None, 220., None]
    sampled = pitch_points(pitch, periodicity, 1499, .02, 31., stride=2)
    assert [p['time'] for p in sampled] == [30., 30.04]
    with pytest.raises(ValueError):
        pitch_points(pitch, np.array([.9, np.nan, .2, 0.]), 0, .02, 1.)