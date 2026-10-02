import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path

CATEGORIES = ('triads', 'inversions_extensions', 'meter_changes', 'tempo_changes', 'modulation', 'dense_accompaniment')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def evaluate_set(manifest_path):
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    if manifest.get('version') != 1 or not isinstance(manifest.get('songs'), list):
        raise ValueError('Expected a version 1 reference-set manifest')
    songs, identifiers = [], set()
    for sample in manifest['songs']:
        identifier = sample.get('id')
        if not isinstance(identifier, str) or not identifier or identifier in identifiers:
            raise ValueError('Song ids must be unique and nonempty')
        identifiers.add(identifier)
        if sample.get('split') not in ('calibration', 'acceptance') or not isinstance(sample.get('categories'), list) or set(sample['categories']) - set(CATEGORIES):
            raise ValueError('Invalid split or category')
        report = {'id': identifier, 'split': sample['split'], 'categories': sample['categories'], 'status': 'pending_material', 'models': {}}
        songs.append(report)
        if sample.get('rights') not in ('owned', 'licensed', 'public_domain'):
            report['status'] = 'pending_rights'
            continue
        def resolve(name):
            value = sample.get(name)
            return (manifest_path.parent / value).resolve() if isinstance(value, str) and value else None
        audio, reference, analysis_file = resolve('audio'), resolve('reference'), resolve('analysis')
        if not audio or not audio.is_file():
            continue
        report['audio_sha256'] = digest(audio)
        if sample.get('audio_sha256') != report['audio_sha256']:
            report['status'] = 'input_hash_mismatch'
            continue
        if not reference or not reference.is_file():
            report['status'] = 'pending_reference'
            continue
        report['reference_sha256'] = digest(reference)
        if not analysis_file or not analysis_file.is_file():
            report['status'] = 'pending_analysis'
            continue
        report['analysis_sha256'] = digest(analysis_file)
        try:
            import mir_eval
        except ImportError:
            report['status'] = 'unavailable_evaluator'
            continue
        try:
            from scripts.evaluate_harmony import evaluate_analysis
        except ModuleNotFoundError:
            from evaluate_harmony import evaluate_analysis
        intervals, labels = mir_eval.io.load_labeled_intervals(str(reference))
        bundle = json.loads(analysis_file.read_text(encoding='utf-8-sig'))
        records = bundle.get('analyses') or {'analysis': {'analysis': bundle.get('analysis', bundle)}}
        report['models'] = {name: {'status': 'unmeasured'} for name in manifest.get('models', [])}
        for name, record in records.items():
            analysis = record['analysis']
            try:
                scores = evaluate_analysis(intervals, labels, analysis)
            except (ValueError, KeyError) as error:
                report['models'][name] = {'status': 'invalid_annotation_or_analysis', 'reason': type(error).__name__}
                continue
            report['models'][name] = {'status': 'evaluated', **scores, 'method': analysis.get('method'),
                                      'backend': analysis.get('backend'), 'evidence': (analysis.get('structure') or {}).get('evidence'),
                                      'parameters': record.get('parameters'), 'elapsed_seconds': record.get('elapsed_seconds')}
        report['status'] = 'evaluated' if report['models'] and all(item['status'] == 'evaluated' for item in report['models'].values()) else 'incomplete_models'
    coverage = {split: {category: sum(category in song['categories'] and song['split'] == split and song['status'] == 'evaluated' for song in songs) for category in CATEGORIES} for split in ('calibration', 'acceptance')}
    versions = {}
    for name in ('mir_eval', 'numpy'):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    complete = 12 <= len(songs) <= 20 and all(song['status'] == 'evaluated' for song in songs) and all(count >= 2 for values in coverage.values() for count in values.values())
    return {'version': 1, 'manifest_sha256': digest(manifest_path), 'baseline_complete': complete,
            'thresholds': manifest.get('thresholds'), 'versions': versions, 'coverage': coverage, 'songs': songs}


def main():
    parser = argparse.ArgumentParser(description='Audit and evaluate a source-bound harmony reference set without running models.')
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    report = json.dumps(evaluate_set(args.manifest), ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(report + '\n', encoding='utf-8')
    print(report)


if __name__ == '__main__':
    main()
