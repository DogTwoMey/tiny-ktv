import importlib.util
import unittest

import numpy as np


@unittest.skipUnless(importlib.util.find_spec('madmom'), 'Requires the chord model environment')
class BeatDecodingTests(unittest.TestCase):
    def test_extra_peak_is_removed_missing_peak_recovered_and_tempo_can_change(self):
        from biliktv.harmony.harmony_structure import track_beats

        steady = np.arange(1., 16., .6)
        expected = np.r_[steady, steady[-1] + np.cumsum(np.linspace(.6, .4, 40))]
        frames = np.rint(expected * 50).astype(int)
        expected = frames / 50
        activation = np.full(frames[-1] + 51, .01)
        activation[frames] = .98
        activation[frames[10]] = .1
        extra = frames[14] + 10
        activation[extra] = .9
        actual = track_beats(activation, 50)
        assert len(actual) == len(expected), (len(actual), len(expected))
        assert np.max(abs(actual - expected)) <= .04
        assert not np.any(abs(actual - extra / 50) < .08)
        assert np.median(np.diff(actual[-10:])) < np.median(np.diff(actual[:10])) - .12
        assert len(track_beats(np.zeros(100), 50)) == 0
        with self.assertRaises(ValueError):
            track_beats(np.array([.5, np.nan]), 50)
