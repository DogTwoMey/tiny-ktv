import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build(sdk, java_home, output):
    sdk, java_home, output = map(Path, (sdk, java_home, output))
    tools = sdk / 'build-tools/35.0.0'
    platform = sdk / 'platforms/android-35/android.jar'
    suffix = '.exe' if os.name == 'nt' else ''
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    if not npm:
        raise FileNotFoundError('Install Node.js and npm to build the Android guest frontend')
    environment = {**os.environ, 'JAVA_HOME': str(java_home), 'PATH': str(java_home / 'bin') + os.pathsep + os.environ['PATH']}
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    archive = output / f'BiliKTV-Guest-{version}-android.apk'
    if archive.exists():
        raise FileExistsError(archive)
    keystore = os.environ['BILIKTV_ANDROID_KEYSTORE']
    password = os.environ['BILIKTV_ANDROID_KEYSTORE_PASSWORD']
    environment['BILIKTV_ANDROID_KEYSTORE_PASSWORD'] = password
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.android-build-', dir=output) as temporary:
        work = Path(temporary)
        classes, dex = work / 'classes', work / 'dex'
        classes.mkdir()
        dex.mkdir()
        sources = [str(p) for p in (ROOT / 'android/src').rglob('*.java')]
        run = lambda command: subprocess.run(list(map(str, command)), cwd=ROOT, env=environment, check=True)
        guest = work / 'guest'
        run([npm, '--prefix', ROOT / 'web', 'ci'])
        run([npm, '--prefix', ROOT / 'web', 'run', 'build:android', '--', '--outDir', guest.resolve()])
        if not (guest / 'guest.html').is_file():
            raise ValueError('The Android guest frontend entry is missing')
        run([java_home / ('bin/javac' + suffix), '-encoding', 'UTF-8', '-source', '8', '-target', '8',
             '-classpath', platform, '-d', classes, *sources, ROOT / 'android/tests/GuestLinkCheck.java'])
        run([java_home / ('bin/java' + suffix), '-cp', classes, 'GuestLinkCheck'])
        class_files = [p for p in classes.rglob('*.class') if p.name != 'GuestLinkCheck.class']
        run([java_home / ('bin/java' + suffix), '-cp', tools / 'lib/d8.jar', 'com.android.tools.r8.D8',
             '--release', '--min-api', '26', '--lib', platform, '--output', dex, *class_files])
        unsigned = work / 'unsigned.apk'
        major, minor, patch = map(int, version.split('.'))
        run([tools / ('aapt2' + suffix), 'link', '-o', unsigned, '--manifest', ROOT / 'android/AndroidManifest.xml',
             '-I', platform, '--version-name', version, '--version-code', major * 1000000 + minor * 1000 + patch])
        with zipfile.ZipFile(unsigned, 'a', zipfile.ZIP_DEFLATED) as handle:
            handle.write(dex / 'classes.dex', 'classes.dex')
            for path in sorted(guest.rglob('*')):
                if path.is_file():
                    handle.write(path, 'assets/guest/' + path.relative_to(guest).as_posix())
            for package in ('react', 'react-dom', 'scheduler'):
                handle.write(ROOT / 'web/node_modules' / package / 'LICENSE', f'assets/guest/licenses/{package}.txt')
        aligned = work / 'aligned.apk'
        run([tools / ('zipalign' + suffix), '-f', '4', unsigned, aligned])
        signer = [java_home / ('bin/java' + suffix), '-jar', tools / 'lib/apksigner.jar']
        run([*signer, 'sign', '--ks', keystore, '--ks-key-alias', 'biliktv-guest', '--ks-pass',
             'env:BILIKTV_ANDROID_KEYSTORE_PASSWORD', '--out', archive, aligned])
        run([*signer, 'verify', '--verbose', '--print-certs', archive])
        run([tools / ('aapt2' + suffix), 'dump', 'badging', archive])
    with zipfile.ZipFile(archive) as handle:
        if handle.testzip() is not None or 'assets/guest/guest.html' not in handle.namelist():
            raise ValueError('The signed APK guest frontend is incomplete')
    with archive.open('rb') as handle:
        digest = hashlib.file_digest(handle, 'sha256').hexdigest()
    archive.with_suffix('.apk.sha256').write_text(f'{digest}  {archive.name}\n', encoding='ascii')
    return archive


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--sdk', default=os.environ.get('ANDROID_HOME'), required=not os.environ.get('ANDROID_HOME'))
    parser.add_argument('--java-home', default=os.environ.get('JAVA_HOME'), required=not os.environ.get('JAVA_HOME'))
    parser.add_argument('--output-dir', default=ROOT / 'dist/android', type=Path)
    args = parser.parse_args()
    print(build(args.sdk, args.java_home, args.output_dir))
