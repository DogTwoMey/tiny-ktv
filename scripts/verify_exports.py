import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

import av
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def positive_number(value, name, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or not allow_zero and value == 0:
        raise ValueError(f'Invalid {name}')
    return value


# region Media validation
def audio_metrics(source):
    samples, peak, duration = 0, 0.0, 0.0
    with av.open(source) as media:
        if not media.streams.audio:
            raise ValueError('missing_audio_stream')
        stream = media.streams.audio[0]
        resampler = av.AudioResampler(format='fltp', layout=stream.layout.name, rate=stream.rate)
        for frame in media.decode(stream):
            for converted in resampler.resample(frame):
                values = converted.to_ndarray()
                if not np.isfinite(values).all():
                    raise ValueError('nonfinite_audio')
                samples += converted.samples
                duration += converted.samples / converted.sample_rate
                peak = max(peak, float(np.abs(values).max(initial=0)))
        for converted in resampler.resample(None):
            values = converted.to_ndarray()
            if not np.isfinite(values).all():
                raise ValueError('nonfinite_audio')
            samples += converted.samples
            duration += converted.samples / converted.sample_rate
            peak = max(peak, float(np.abs(values).max(initial=0)))
    if not samples:
        raise ValueError('empty_audio')
    return {'samples': samples, 'audio_seconds': duration, 'peak': peak}


def archive_references(path, format):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if not names or len(names) != len(set(names)):
            raise ValueError('invalid_archive_entries')
        if any(PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or ':' in name or '\\' in name for name in names):
            raise ValueError('unsafe_archive_path')
        if archive.testzip() is not None:
            raise ValueError('archive_crc_failed')
        if format == 'project' and 'project.json' in names:
            from biliktv.core.studio import Studio
            from biliktv.lyrics.subtitles import validate
            project = json.loads(archive.read('project.json'))
            validate(project)
            required = Studio.bundle_names(project)
        elif format == 'stems' and 'session.json' in names:
            session = json.loads(archive.read('session.json'))
            if session.get('version') != 1:
                raise ValueError('invalid_stem_manifest_version')
            stems = session.get('stems')
            if not isinstance(stems, list) or any(not isinstance(stem, str) or not stem or '/' in stem or '\\' in stem or ':' in stem or '..' in stem for stem in stems):
                raise ValueError('invalid_stem_manifest')
            required = {'mix.wav', *(f'{stem}.wav' for stem in stems)}
            if session.get('settings', {}).get('click'):
                required.add('click.wav')
        else:
            raise ValueError('missing_archive_manifest')
        if not required.issubset(names):
            raise ValueError('missing_archive_media')
        return {'archive_entries': len(names), 'referenced_files': len(required)}
# endregion


# region Manifest verification
def verify_exports(manifest_path):
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    if not isinstance(manifest, dict):
        raise ValueError('Expected a manifest object')
    entries = manifest.get('exports')
    if manifest.get('version') != 1 or not isinstance(entries, list) or not 1 <= len(entries) <= 500:
        raise ValueError('Expected a version 1 manifest with 1–500 exports')
    options = manifest.get('checks', {})
    if not isinstance(options, dict):
        raise ValueError('Expected a checks object')
    absolute_tolerance = positive_number(options.get('duration_tolerance_seconds', .15), 'duration tolerance', True)
    relative_tolerance = positive_number(options.get('duration_tolerance_ratio', .001), 'duration ratio', True)
    peak_floor = positive_number(options.get('peak_floor', .00001), 'peak floor')
    results = []
    for entry in entries:
        result = {'file': entry.get('file') if isinstance(entry, dict) else None, 'ok': False, 'errors': []}
        results.append(result)
        try:
            if not isinstance(entry, dict) or not isinstance(entry.get('file'), str):
                raise ValueError('invalid_export_entry')
            relative = Path(entry['file'])
            path = (manifest_path.parent / relative).resolve()
            if relative.is_absolute() or not path.is_relative_to(manifest_path.parent) or path == manifest_path:
                raise ValueError('file_outside_manifest_directory')
            format = entry.get('format')
            suffix = {'video': '.mp4', 'audio': '.wav', 'project': '.zip', 'stems': '.zip'}.get(format)
            if suffix is None or path.suffix.lower() != suffix:
                raise ValueError('invalid_export_format')
            if not path.is_file() or not path.stat().st_size:
                raise ValueError('missing_or_empty_file')
            with path.open('rb') as source:
                result['sha256'] = hashlib.file_digest(source, 'sha256').hexdigest()
            result['bytes'] = path.stat().st_size
            result['binding'] = {key: entry[key] for key in ('revision', 'source_sha256', 'mix') if key in entry}
            if format in ('project', 'stems'):
                result.update(archive_references(path, format))
            else:
                original = positive_number(entry.get('original_seconds'), 'original seconds')
                tempo = positive_number(entry.get('tempo', 1), 'tempo')
                if not isinstance(entry.get('has_sound'), bool):
                    raise ValueError('has_sound_required')
                expected = original / tempo
                tolerance = max(absolute_tolerance, expected * relative_tolerance)
                result.update(audio_metrics(str(path)), expected_seconds=expected, tolerance_seconds=tolerance)
                if abs(result['audio_seconds'] - expected) > tolerance:
                    result['errors'].append('audio_duration_mismatch')
                if entry['has_sound'] and result['peak'] < peak_floor:
                    result['errors'].append('unexpected_silence')
                if format == 'video':
                    from biliktv.core.config import Runner
                    try:
                        Runner().ffmpeg('-xerror', '-err_detect', 'explode', '-i', path, '-map', '0:v:0', '-an', '-f', 'null', '-')
                    except (RuntimeError, OSError):
                        raise ValueError('video_decode_failed') from None
                    with av.open(str(path)) as media:
                        if not media.streams.video:
                            raise ValueError('missing_video_stream')
                        frames, video_end = 0, 0.0
                        stream = media.streams.video[0]
                        for frame in media.decode(stream):
                            frames += 1
                            if frame.time is None:
                                raise ValueError('missing_video_timestamp')
                            duration = float(frame.duration * stream.time_base) if frame.duration else 1 / float(stream.average_rate) if stream.average_rate else 0
                            video_end = max(video_end, frame.time + duration)
                        result.update(video_frames=frames, video_seconds=video_end)
                        if not frames:
                            result['errors'].append('empty_video')
                        if abs(video_end - expected) > tolerance:
                            result['errors'].append('video_duration_mismatch')
            result['ok'] = not result['errors']
        except (ValueError, OSError, KeyError, TypeError, av.FFmpegError, zipfile.BadZipFile) as error:
            result['errors'].append(str(error) if isinstance(error, ValueError) else type(error).__name__)
    ffmpeg_version = None
    if any(isinstance(entry, dict) and entry.get('format') == 'video' for entry in entries):
        from biliktv.core.config import CREATE_NO_WINDOW, ffmpeg_path
        try:
            ffmpeg_version = subprocess.check_output([ffmpeg_path(), '-version'], text=True, timeout=10,
                                                    creationflags=CREATE_NO_WINDOW).splitlines()[0]
        except (OSError, RuntimeError, ImportError, subprocess.SubprocessError):
            pass
    return {'version': 1, 'manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            'tools': {'python': sys.version.split()[0], 'pyav': av.__version__, 'numpy': np.__version__, 'ffmpeg': ffmpeg_version},
            'checks': {'duration_tolerance_seconds': absolute_tolerance, 'duration_tolerance_ratio': relative_tolerance, 'peak_floor': peak_floor},
            'total': len(results), 'passed': sum(item['ok'] for item in results),
            'ok': all(item['ok'] for item in results), 'exports': results}
# endregion


# region CLI
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', type=Path)
    options = parser.parse_args()
    report = verify_exports(options.manifest)
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if options.output:
        with options.output.open('x', encoding='utf-8') as output:
            output.write(text)
    else:
        print(text, end='')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
# endregion
