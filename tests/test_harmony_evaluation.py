import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec('mir_eval'), 'Requires the chord model environment')
class HarmonyEvaluationTests(unittest.TestCase):
    def test_clipped_reference_and_brief_wrong_chord_have_duration_weighted_scores(self):
        from scripts.evaluate_harmony import chord_label, evaluate_analysis

        segments = [{'start': 0., 'end': 2., 'root': 0, 'quality': 'maj'},
                    {'start': 2., 'end': 2.5, 'root': 7, 'quality': 'maj'},
                    {'start': 2.5, 'end': 4., 'root': 0, 'quality': 'maj'}]
        result = evaluate_analysis([[1., 3.]], ['C:maj'], {'segments': segments})
        assert result['duration_seconds'] == 2.
        assert result['metrics']['triads'] == .75
        assert result['metrics']['underseg'] == 1.
        assert result['metrics']['overseg'] < 1.
        assert chord_label({'root': 9, 'quality': 'min', 'bass': 0}) == 'A:min/b3'
        missing = evaluate_analysis([[1., 3.]], ['C:maj'], {'segments': []})
        assert missing['metrics']['triads'] == 0. and missing['no_chord_seconds'] == 2.
        with self.assertRaises(ValueError):
            evaluate_analysis([[1., 2.], [2.5, 3.]], ['C:maj', 'G:maj'], {'segments': segments})
        with self.assertRaises(ValueError):
            evaluate_analysis([], [], {'segments': segments})
