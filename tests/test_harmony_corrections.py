import copy
import json
import zipfile

import pytest

from biliktv.harmony.analyzer import validate_analysis
from biliktv.harmony.harmony_structure import effective_structure
from biliktv.media.production import MixSettings, click_events, export_daw_bundle
from test_harmony_evidence import evidence_analysis
from test_production import fixture_project


def corrected_analysis():
    analysis = evidence_analysis()
    analysis['structure_correction'] = {'beats': [0., .3, .6, .9, 1.2, 1.5, 1.8, 2.],
        'meter_sections': [{'start': .3, 'numerator': 5, 'denominator': 4},
                           {'start': 1.8, 'numerator': 3, 'denominator': 4}],
        'local_keys': [{'start': .3, 'end': 1.8, 'key': {'root': 9, 'mode': 'minor', 'confidence': 1., 'reviewed': True}}],
        'confirmed': True}
    return validate_analysis(analysis)


def test_correction_preserves_all_raw_evidence_chords_and_partial_bars():
    original = validate_analysis(evidence_analysis())
    corrected = corrected_analysis()
    assert corrected['structure'] == original['structure']
    assert corrected['segments'] == original['segments']
    timeline = effective_structure(corrected, require_confirmed=True)
    assert [b['beats'] for b in timeline['bars']] == [1, 5, 1]
    assert [b['complete'] for b in timeline['bars']] == [False, True, False]
    assert timeline['bars'][1]['key']['root'] == 9
    assert timeline['bars'][1]['key']['reviewed']
    assert timeline['bars'][1]['pattern'] == []
    assert validate_analysis(corrected) == corrected


@pytest.mark.parametrize('change', [
    lambda c: c['beats'].insert(1, 0.),
    lambda c: c['beats'].__setitem__(1, float('nan')),
    lambda c: c['meter_sections'][0].update(start=.31),
    lambda c: c['local_keys'][0].update(end=1.5),
    lambda c: c['beats'].__setitem__(-1, 2.1),
])
def test_invalid_corrected_timelines_are_rejected(change):
    analysis = corrected_analysis()
    change(analysis['structure_correction'])
    with pytest.raises(ValueError):
        validate_analysis(analysis)


def test_pending_correction_requires_confirmation_and_click_uses_original_seconds():
    analysis = corrected_analysis()
    project = {'harmony': {'analysis': analysis}}
    settings = MixSettings(quality='standard', tempo=.5, click=True, click_source='structure')
    events = click_events(project, settings, .3, 1.5)
    assert events[0] == (0., True)
    assert events[1] == pytest.approx((.6, False))
    assert len(events) == 5
    analysis['structure_correction']['confirmed'] = False
    with pytest.raises(ValueError, match='确认'):
        click_events(project, settings, 0, 2)


def test_daw_csv_and_wav_use_the_same_variable_timeline(tmp_path):
    project = fixture_project(tmp_path)
    project['harmony'] = {'analysis': corrected_analysis()}
    settings = MixSettings(quality='standard', tempo=.5, click=True, click_source='structure')
    target = export_daw_bundle(project, tmp_path, tmp_path / 'variable.zip', settings)
    with zipfile.ZipFile(target) as archive:
        assert '0.3,0.6' in archive.read('beats.csv').decode('utf-8-sig')
        manifest = json.loads(archive.read('session.json'))
        assert manifest['timeline']['output_scale'] == 2
        assert manifest['timeline']['source'] == 'manual_correction'
        assert manifest['timeline']['structure']['bars'][1]['quarter_beats_per_bar'] == 5
