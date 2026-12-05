import numpy as np
import pytest

from biliktv.harmony.harmony_structure import cadence_evidence, decode_beats, make_bars, estimate_keys
from biliktv.harmony.analyzer import validate_meter_sections
from biliktv.harmony.analyzer import validate_meter_sections


def test_beats_remove_frame_flicker_but_keep_supported_borrowed_chord():
    candidates = [{"root": 0, "quality": "maj", "pitches": [0, 4, 7]},
                  {"root": 10, "quality": "maj", "pitches": [10, 2, 5]}]
    scores = np.full((40, 2), -6.)
    scores[:, 0] = 0.
    scores[4, :] = [-6, 0]
    scores[20:30, :] = [-6, 0]
    edges = np.arange(5.)
    bars = make_bars(edges, np.array([0., 3.]))
    for bar in bars:
        bar['key'] = {'root': 0, 'mode': 'major', 'confidence': 1., 'reviewed': False}
    path, _ = decode_beats(scores, .1, edges, bars, candidates)
    assert path.tolist() == [0, 0, 1, 0]


def test_variable_meter_and_local_key_changes():
    edges = np.arange(0., 49.)
    bars = make_bars(edges, np.array([0., 3., 6., 9., 12., 15., 18., 23., 28., 33., 38., 43., 48.]))
    assert [b['beats'] for b in bars[:7]] == [3, 3, 3, 3, 3, 3, 5]
    melody = np.zeros((480, 12))
    melody[:180, [0, 2, 4, 5, 7, 9, 11]] = [6.35, 3.48, 4.38, 4.09, 5.19, 3.66, 2.88]
    melody[180:, [2, 4, 6, 7, 9, 11, 1]] = [6.35, 3.48, 4.38, 4.09, 5.19, 3.66, 2.88]
    keys = estimate_keys(bars, melody, .1, melody, .1)
    assert keys[0]['root'] == 0 and keys[-1]['root'] == 2
    assert estimate_keys(bars, np.zeros_like(melody), .1, np.zeros_like(melody), .1) == [None] * len(bars)


def test_invalid_grid_is_rejected():
    with pytest.raises(ValueError):
        make_bars(np.array([0., 1., 1., 2.]), np.array([0.]))


def test_meter_sections_preserve_five_four_intro_then_three_four_despite_false_downbeats():
    edges = np.arange(35., dtype=float)
    sections = [{'start': 1., 'numerator': 5, 'denominator': 4},
                {'start': 21., 'numerator': 3, 'denominator': 4}]
    bars = make_bars(edges, [1., 4., 7., 10., 13., 16., 21., 24., 25., 30., 33.], sections)
    complete = [bar for bar in bars if bar['complete']]
    assert [bar['beats'] for bar in complete] == [5] * 4 + [3] * 4
    assert [bar['quarter_beats_per_bar'] for bar in complete] == [5] * 4 + [3] * 4
    assert not bars[0]['complete'] and not bars[-1]['complete']
    assert bars[-1]['quarter_beats_per_bar'] == 3 and bars[-1]['beats'] == 1


@pytest.mark.parametrize('sections', [
    [{'start': 4., 'numerator': 5}, {'start': 1., 'numerator': 3}],
    [{'start': 1., 'numerator': 0}], [{'start': float('nan'), 'numerator': 3}],
    [{'start': 1., 'numerator': 3, 'denominator': 8}], [{'start': 8., 'numerator': 3}],
])
def test_invalid_meter_sections_are_rejected(sections):
    with pytest.raises(ValueError):
        validate_meter_sections(sections, 8.)


@pytest.mark.parametrize('sections', [
    [{'start': 4., 'numerator': 5}, {'start': 1., 'numerator': 3}],
    [{'start': 1., 'numerator': 0}], [{'start': float('nan'), 'numerator': 3}],
    [{'start': 1., 'numerator': 3, 'denominator': 8}], [{'start': 8., 'numerator': 3}],
])
def test_invalid_meter_sections_are_rejected(sections):
    with pytest.raises(ValueError):
        validate_meter_sections(sections, 8.)


def test_dominant_resolution_disambiguates_relative_keys():
    bars = make_bars(np.arange(13.), np.arange(0., 13., 3.))
    candidates = [{'root': 4, 'quality': '7'}, {'root': 9, 'quality': 'min'}]
    posterior = np.repeat(np.eye(2)[[0, 1, 0, 1]], 30, axis=0)
    melody = np.zeros((120, 12))
    melody[:, [0, 4, 9]] = 1.
    evidence = cadence_evidence(bars, posterior, .1, candidates)
    keys = estimate_keys(bars, melody, .1, melody, .1, evidence)
    assert all(key['root'] == 9 and key['mode'] == 'minor' for key in keys)
