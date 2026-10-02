import hashlib
import json
import os
import shutil
import stat
import time
import uuid
from pathlib import Path

from .studio import Conflict

_REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)

def files_inside(directory, unreadable=None):
    root = Path(directory).resolve()
    unreadable = unreadable if unreadable is not None else []
    if not root.is_dir():
        return
    for folder, directories, files in os.walk(root, followlinks=False, onerror=lambda error: unreadable.append(error.filename)):
        for name in directories[:]:
            try:
                metadata = (Path(folder) / name).lstat()
                if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, 'st_file_attributes', 0) & _REPARSE_POINT:
                    directories.remove(name)
            except OSError:
                directories.remove(name)
                unreadable.append(str(Path(folder) / name))
        for name in files:
            path = Path(folder) / name
            try:
                metadata = path.lstat()
                if not stat.S_ISLNK(metadata.st_mode) and not getattr(metadata, 'st_file_attributes', 0) & _REPARSE_POINT and path.resolve().is_relative_to(root):
                    yield path
            except OSError:
                unreadable.append(str(path))


def referenced_files(studio):
    from .subtitles import load_project
    protected = set()
    for asset in studio.records('asset'):
        path = Path(asset['path']).resolve()
        protected.add(path)
        if asset['kind'] == 'project':
            try:
                project = load_project(path)
                for relative in studio.bundle_names(project):
                    protected.add((path.parent / relative).resolve())
                protected.add(path.with_suffix('.backup.json'))
            except (ValueError, OSError):
                protected.update(p.resolve() for p in files_inside(path.parent))
    protected.update(Path(upload['path']).resolve() for upload in studio.records('upload'))
    for entry in studio.records('recipe'):
        if entry.get('path'):
            protected.add(Path(entry['path']).resolve())
    return protected


def storage_snapshot(studio):
    from .runtime import MODEL_ROOT
    paths = {'library': studio.output, 'uploads': studio.uploads, 'recordings': studio.root / 'recordings', 'recovery': studio.root / 'recovery',
             'models': MODEL_ROOT}
    sizes, unreadable = {}, {}
    for name, directory in paths.items():
        skipped = []
        sizes[name] = 0
        for path in files_inside(directory, skipped):
            try:
                sizes[name] += path.stat().st_size
            except OSError:
                skipped.append(str(path))
        unreadable[name] = len(skipped)
    active = any(j['status'] in ('queued', 'running') for j in studio.records('job'))
    candidates = []
    if not active:
        protected = referenced_files(studio)
        for path in files_inside(studio.output):
            temporary = any(p.name.startswith(('.mix-', '.daw-')) for p in path.parents if p != studio.output)
            orphan_output = path.parent == studio.output and path.suffix.lower() in ('.mp4', '.wav', '.zip')
            if (temporary or orphan_output) and path.resolve() not in protected:
                try:
                    metadata = path.stat()
                except OSError:
                    continue
                candidates.append({'path': str(path.relative_to(studio.output)), 'bytes': metadata.st_size, 'modified_ns': metadata.st_mtime_ns})
                if len(candidates) == 500:
                    break
    digest = hashlib.sha256(json.dumps(candidates, sort_keys=True).encode()).hexdigest()
    return {'version': 1, 'directories': {name: str(path.resolve()) for name, path in paths.items()}, 'free_bytes': shutil.disk_usage(studio.root).free,
            'bytes': sizes, 'unreadable': unreadable, 'busy': active, 'cleanup_revision': digest, 'candidates': candidates,
            'recoveries': [{k: r[k] for k in ('id', 'created_at', 'status')} for r in studio.records('cleanup') if r['status'] != 'restored']}


def clean_files(studio, revision, selected):
    if not isinstance(selected, list) or not selected or len(selected) > 500 or any(not isinstance(value, str) for value in selected) or len(set(selected)) != len(selected):
        raise ValueError('请从预览中选择文件')
    with studio.lock:
        snapshot = storage_snapshot(studio)
        if snapshot['busy'] or snapshot['cleanup_revision'] != revision:
            raise Conflict('存储状态已变化，请重新预览')
        available = {c['path']: c for c in snapshot['candidates']}
        if any(name not in available for name in selected):
            raise ValueError('清理范围必须来自当前未引用文件预览')
        identifier = uuid.uuid4().hex
        recovery = studio.root / 'recovery' / identifier
        recovery.mkdir(parents=True)
        record = {'id': identifier, 'created_at': time.time(), 'status': 'moving',
                  'files': [{'original': name, 'saved': str(index)} for index, name in enumerate(selected)]}
        studio.put('cleanup', record)
        try:
            for item in record['files']:
                source = (studio.output / item['original']).resolve()
                if not source.is_relative_to(studio.output.resolve()):
                    raise ValueError('清理文件超出资源目录')
                source.rename(recovery / item['saved'])
            record['status'] = 'recoverable'
            studio.put('cleanup', record)
        except BaseException:
            restore_files(studio, identifier)
            raise
        return {'id': identifier, 'status': record['status']}


def restore_files(studio, identifier):
    with studio.lock:
        record = studio.get('cleanup', identifier)
        recovery = (studio.root / 'recovery' / record['id']).resolve()
        if not recovery.is_relative_to((studio.root / 'recovery').resolve()):
            raise ValueError('恢复目录无效')
        pairs = []
        for item in record['files']:
            source = (recovery / item['saved']).resolve()
            target = (studio.output / item['original']).resolve()
            if not source.is_relative_to(recovery) or not target.is_relative_to(studio.output.resolve()):
                raise ValueError('恢复文件范围无效')
            if source.exists() and target.exists():
                raise Conflict('原位置已有文件，请先保留该文件后重试恢复')
            if source.exists():
                pairs.append((source, target))
        for source, target in pairs:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        record['status'] = 'restored'
        studio.put('cleanup', record)
        return {'id': identifier, 'status': 'restored'}
