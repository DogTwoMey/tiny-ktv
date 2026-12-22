import json
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from biliktv.core import config as runtime, credentials
from biliktv.lyrics import lyrics_api
from biliktv.media import downkyi


class MemoryKeyring:
    priority = 1

    def __init__(self): self.values = {}
    def get_password(self, service, account): return self.values.get((service, account))
    def set_password(self, service, account, value): self.values[(service, account)] = value
    def delete_password(self, service, account): del self.values[(service, account)]


@pytest.mark.parametrize('platform,module', [('darwin', 'keyring.backends.macOS'), ('linux', 'keyring.backends.SecretService')])
def test_explicit_native_backend_selection(monkeypatch, platform, module):
    backend = MemoryKeyring()
    imports = []

    def load(name):
        imports.append(name)
        return SimpleNamespace(Keyring=lambda: backend)

    monkeypatch.setattr(credentials, '_PLATFORM', platform)
    monkeypatch.setattr(credentials.importlib, 'import_module', load)
    assert credentials._backend() is backend
    assert imports == [module]


def test_secret_roundtrip_scopes_and_delete_without_files(tmp_path, monkeypatch):
    backend = MemoryKeyring()
    monkeypatch.setattr(credentials, '_backend', lambda: backend)
    path = tmp_path / 'session.dat'
    other = tmp_path / 'other/session.dat'
    assert credentials.secret('get', 'cookies', path) == ''
    credentials.secret('set', 'cookies', path, 'synthetic-cookie')
    assert credentials.secret('get', 'cookies', path) == 'synthetic-cookie'
    assert credentials.secret('get', 'cookies', other) == ''
    assert credentials.secret('get', 'lyrics-api', path) == ''
    assert not path.exists()
    assert str(path) not in repr(backend.values)
    credentials.secret('delete', 'cookies', path)
    credentials.secret('delete', 'cookies', path)
    assert not backend.values


def test_locked_native_store_has_no_plaintext_fallback(tmp_path, monkeypatch):
    class Locked(MemoryKeyring):
        def set_password(self, *args): raise RuntimeError('secret-bearing-backend-diagnostic')

    monkeypatch.setattr(credentials, '_backend', lambda: Locked())
    path = tmp_path / 'session.dat'
    with pytest.raises(credentials.CredentialStoreError) as error:
        credentials.secret('set', 'cookies', path, 'synthetic-secret')
    assert 'secret-bearing' not in str(error.value)
    assert not list(tmp_path.iterdir())


def test_lyrics_config_uses_native_store_on_non_windows(tmp_path, monkeypatch):
    backend = MemoryKeyring()
    monkeypatch.setattr(credentials, '_backend', lambda: backend)
    monkeypatch.setattr(lyrics_api, '_WINDOWS', False)
    path = tmp_path / 'lyrics-api.dat'
    config = lyrics_api.default_config()
    config['providers']['Qwen']['api-token'] = 'synthetic-secret'
    lyrics_api.save_config(config, path)
    assert lyrics_api.load_config(path) == config
    assert not path.exists()
    assert lyrics_api.load_config(tmp_path / 'other.dat') == lyrics_api.default_config()


def test_lyrics_upgrades_only_original_presets_before_first_save(tmp_path, monkeypatch):
    backend = MemoryKeyring()
    monkeypatch.setattr(credentials, '_backend', lambda: backend)
    monkeypatch.setattr(lyrics_api, '_WINDOWS', False)
    path = tmp_path / 'lyrics-api.dat'
    config = lyrics_api.default_config()
    config.update(provider="DeepSeek", search_provider="Gemini")
    settings = config["providers"]
    del settings["Grok"]
    for name, (model, endpoint) in lyrics_api.LEGACY_DEFAULTS.items():
        settings[name].update({"model": model, "endpoint": endpoint, "api-token": name})
    original = json.dumps(config)
    credentials.secret('set', 'lyrics-api', path, original)
    upgraded = lyrics_api.load_config(path)
    assert credentials.secret('get', 'lyrics-api', path) == original
    assert (upgraded["provider"], upgraded["search_provider"]) == ("DeepSeek", "Gemini")
    for name, expected in lyrics_api.default_config()["providers"].items():
        assert upgraded["providers"][name] == {**expected, "api-token": "" if name == "Grok" else name}

    settings["OpenAI"]["endpoint"] = "https://example.org/v1/responses"
    settings["Qwen"]["model"] = "custom"
    credentials.secret('set', 'lyrics-api', path, json.dumps(config))
    upgraded = lyrics_api.load_config(path)
    for name in ("OpenAI", "Qwen"):
        assert upgraded["providers"][name] == settings[name]
    upgraded["providers"]["Gemini"] = settings["Gemini"]
    lyrics_api.save_config(upgraded, path)
    assert lyrics_api.load_config(path) == upgraded


def test_helper_uses_private_pipes_and_sanitizes_errors(tmp_path, monkeypatch):
    backend = MemoryKeyring()
    monkeypatch.setattr(credentials, '_backend', lambda: backend)
    path = str(tmp_path / 'session.dat')
    stdout, stderr = BytesIO(), StringIO()
    pipe = SimpleNamespace(argv=['helper', 'set', 'cookies', path],
                           stdin=SimpleNamespace(buffer=BytesIO(b'synthetic-secret')),
                           stdout=SimpleNamespace(buffer=stdout), stderr=stderr)
    monkeypatch.setattr(credentials, 'sys', pipe)
    assert credentials.main() == 0
    assert stdout.getvalue() == b''
    pipe.argv[1] = 'get'
    assert credentials.main() == 0
    assert stdout.getvalue() == b'synthetic-secret'
    pipe.argv[1] = 'invalid'
    assert credentials.main() == 1
    assert stderr.getvalue() == 'Secure credential storage is unavailable.\n'


def test_portable_bridge_command_prefers_native_then_dotnet(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, 'ROOT', tmp_path)
    monkeypatch.setattr(runtime, 'PACKAGED', False)
    monkeypatch.setattr(runtime, '_WINDOWS', False)
    monkeypatch.setattr(downkyi.shutil, 'which', lambda name: '/usr/bin/dotnet')
    directory = tmp_path / '.build'
    directory.mkdir()
    assembly = directory / 'BiliKtv.Bridge.dll'
    assembly.touch()
    assert downkyi.bridge_command(tmp_path) == ['/usr/bin/dotnet', str(assembly)]
    apphost = directory / 'BiliKtv.Bridge'
    apphost.touch()
    apphost.chmod(0o755)
    assert downkyi.bridge_command(tmp_path) == [str(apphost)]
    apphost.unlink()
    assembly.unlink()
    with pytest.raises(downkyi.BridgeError, match='dotnet publish'):
        downkyi.bridge_command(tmp_path)
