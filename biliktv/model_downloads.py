"""Explicit model preparation and verified, portable offline model packs."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import zipfile

from .model_catalog import CATALOG, model_path
from .model_registry import harmony_entries, metadata
from .models import ensure_file, model_lock, sha256
from .runtime import Cancelled


class DownloadBusy(RuntimeError):
    pass


def file_signature(path):
    """Invalidate verification when a cached file changes."""
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class ModelDownloads:
    """Own one cancellable transfer without loading optional AI dependencies."""

    def __init__(self):
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.thread = None
        self.active = None
        self.closed = False
        self.states = {}
        self.verified = {}

    def snapshot(self):
        """Return bounded catalog state without local paths or credentials."""
        with self.lock:
            models, cached = [], {}
            for identifier, spec in CATALOG.items():
                signatures = tuple(file_signature(model_path(name)) for name, *_ in spec['files'])
                size = sum(signature[0] for signature in signatures if signature)
                downloadable = bool(spec['files']) and not spec.get('download_unavailable')
                complete = bool(spec['files']) and all(signature and signature[0] == item[2] for signature, item in zip(signatures, spec['files']))
                verified = complete and self.verified.get(identifier) == signatures
                partial = sum(min(item[2], path.stat().st_size) for item in spec['files']
                              if (path := model_path(item[0]).with_suffix(Path(item[0]).suffix + '.part')).is_file())
                for (name, *_), signature in zip(spec['files'], signatures):
                    cached[name] = signature[0] if signature else 0
                state = dict(self.states.get(identifier, {}))
                if not state or state['status'] == 'ready':
                    state = {'status': 'ready' if verified else 'cached' if complete else 'missing' if downloadable else 'unavailable',
                             'completed_bytes': size, 'stage': 'ready' if verified else 'idle'}
                models.append({'id': identifier, 'label': spec['label'], 'source': spec['source'],
                               'description': spec['description'], 'bytes': size,
                               'group': spec.get('group'), 'runtime_status': spec.get('runtime_status', 'integrated'),
                               'validation_status': spec.get('validation_status'), 'license': spec.get('license'),
                               'limitations': spec.get('limitations'), 'download_available': bool(downloadable),
                               'download_unavailable': spec.get('download_unavailable'),
                               'expected_bytes': sum(item[2] for item in spec['files']),
                               'partial_bytes': partial, 'installed': complete, 'verified': verified,
                               **metadata(identifier, spec), **state})
            models.extend(harmony_entries())
            return {'models': models, 'model_bytes': sum(cached.values()), 'active': self.active}

    def start(self, identifier):
        """Start or resume a catalog entry; duplicate active requests are idempotent."""
        spec = CATALOG[identifier]
        if not spec['files'] or spec.get('download_unavailable'):
            raise ValueError(spec.get('download_unavailable') or '模型下载清单尚未准备')
        with self.lock:
            if self.closed:
                raise DownloadBusy('工作室正在停止')
            if self.active == identifier:
                return self.snapshot()
            if self.active is not None:
                raise DownloadBusy('请等待当前模型下载完成，或先取消下载')
            self.cancelled.clear()
            self.active = identifier
            self.states[identifier] = {'status': 'running', 'stage': 'waiting', 'completed_bytes': 0}
            self.thread = threading.Thread(target=self._run, args=(identifier, spec), name='ktv-models', daemon=True)
            self.thread.start()
            return self.snapshot()

    def cancel(self, identifier):
        """Stop a transfer while retaining its resumable partial file."""
        if identifier not in CATALOG:
            raise KeyError(identifier)
        with self.lock:
            if self.active == identifier:
                self.cancelled.set()
                self.states[identifier]['stage'] = 'cancelling'
            return self.snapshot()

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def _run(self, identifier, spec):
        done = 0
        try:
            for name, url, size, digest in spec['files']:
                self._check()

                def progress(count, total, stage):
                    with self.lock:
                        self.states[identifier].update(completed_bytes=done + count,
                            stage='cancelling' if self.cancelled.is_set() else stage)

                ensure_file(model_path(name), url, size, digest, check=self._check, progress=progress)
                done += size
            self._check()
            with self.lock:
                self.verified[identifier] = tuple(file_signature(model_path(name)) for name, *_ in spec['files'])
                self.states[identifier].update(status='ready', stage='ready', completed_bytes=done)
        except Cancelled:
            with self.lock:
                self.states[identifier].update(status='cancelled', stage='cancelled')
        except Exception:
            with self.lock:
                self.states[identifier].update(status='failed', stage='failed',
                    error='模型准备失败，请检查主机网络、可用磁盘和目录权限后重试。已完成的下载会复用。')
        finally:
            with self.lock:
                self.active = None

    def close(self):
        """Cancel before the server releases its worker lease."""
        with self.lock:
            self.closed = True
            self.cancelled.set()
            thread = self.thread
        if thread:
            thread.join(timeout=25)


def pack_model(identifier, destination):
    """Export cached, verified model files and their source manifest without downloading."""
    spec = CATALOG[identifier]
    if not spec['files']:
        raise ValueError('模型下载清单尚未准备')
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = {'format': 1, 'model': identifier,
                'files': [{'path': name, 'url': url, 'size': size, 'sha256': digest}
                          for name, url, size, digest in spec['files']]}
    # NOTE: Exclusive creation keeps previous exports intact on a failed retry.
    with destination.open('xb') as target:
        try:
            with zipfile.ZipFile(target, 'w', zipfile.ZIP_STORED, allowZip64=True) as archive:
                archive.writestr('MODEL_PACK.json', json.dumps(manifest, indent=2) + '\n')
                for name, _, size, digest in spec['files']:
                    path = model_path(name)
                    with model_lock(path):
                        if not path.is_file() or path.stat().st_size != size or sha256(path) != digest:
                            raise ValueError('模型尚未准备完整，请先在设置中下载并校验')
                        archive.write(path, '.models/' + name)
        except BaseException:
            target.close()
            destination.unlink(missing_ok=True)
            raise
    checksum = destination.with_name(destination.name + '.sha256')
    checksum.write_text(f'{sha256(destination)}  {destination.name}\n', encoding='ascii')
    return destination


def unpack_model(source):
    """Validate an entire allowlisted pack before installing any of its model files."""
    with zipfile.ZipFile(source) as archive:
        info = archive.getinfo('MODEL_PACK.json')
        if info.file_size > 32768:
            raise ValueError('模型包清单过大')
        manifest = json.loads(archive.read(info))
        if (not isinstance(manifest, dict) or type(manifest.get('format')) is not int or manifest['format'] != 1
                or not isinstance(manifest.get('model'), str) or manifest['model'] not in CATALOG):
            raise ValueError('不支持的模型包')
        identifier = manifest['model']
        files = CATALOG[identifier]['files']
        expected = {'.models/' + name: (size, digest) for name, _, size, digest in files}
        names = archive.namelist()
        if len(names) != len(expected) + 1 or set(names) != set(expected) | {'MODEL_PACK.json'}:
            raise ValueError('模型包包含未知或重复文件')
        with tempfile.TemporaryDirectory(prefix='biliktv-model-pack-') as folder:
            staging = Path(folder)
            for name, (size, digest) in expected.items():
                info = archive.getinfo(name)
                if info.file_size != size or (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError('模型包文件大小或类型无效')
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as entry, target.open('xb') as output:
                    while chunk := entry.read(1024 * 1024):
                        written += len(chunk)
                        if written > size:
                            raise ValueError('模型包文件超出预期大小')
                        output.write(chunk)
                if written != size or sha256(target) != digest:
                    raise ValueError('模型包完整性校验失败')
            for name, _, size, digest in files:
                target = model_path(name)
                with model_lock(target):
                    if target.is_file() and target.stat().st_size == size and sha256(target) == digest:
                        continue
                    partial = target.with_suffix(target.suffix + '.part')
                    shutil.copyfile(staging / '.models' / name, partial)
                    os.replace(partial, target)
    return identifier


def main():
    """Prepare models or transfer a verified cache between offline workers."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    download = sub.add_parser('download')
    download.add_argument('model', choices=CATALOG)
    pack = sub.add_parser('pack')
    pack.add_argument('model', choices=CATALOG)
    pack.add_argument('destination', type=Path)
    unpack = sub.add_parser('unpack')
    unpack.add_argument('source', type=Path)
    args = parser.parse_args()
    if args.command == 'download':
        from .model_catalog import prepare
        prepare(args.model)
        print('Model verified:', args.model)
    elif args.command == 'pack':
        print(pack_model(args.model, args.destination))
    else:
        print('Model installed:', unpack_model(args.source))


if __name__ == '__main__':
    main()
