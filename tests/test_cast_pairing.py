import base64
import io
import xml.etree.ElementTree as ET
from urllib.parse import urlencode

import pytest
import qrcode
from fastapi.testclient import TestClient
from PIL import Image

from biliktv import casting
from biliktv.server import create_app


ORIGIN = 'http://192.168.1.23:49152'
REMOTE = 'http://conn.dolphinstar.cn/Remote?' + urlencode({
    'url': ORIGIN, 'token': 'test-room-token', 'name': 'Room A06', 'appid': 'test-app',
})
LINK = 'http://wx.chunk.cn/projection/login?' + urlencode({
    'projection_url': base64.b64encode(REMOTE.encode()).decode(), 'place_code': 'A06',
})


def image_bytes(text=LINK, format='PNG'):
    output = io.BytesIO()
    qrcode.make(text).convert('RGB').save(output, format=format)
    return output.getvalue()


def test_room_authentication_and_transport_use_host_connection(monkeypatch):
    calls = []

    def request(url, address, **kwargs):
        assert address == '192.168.1.23'
        envelope = ET.fromstring(kwargs['body'])
        action = list(envelope.find(f'{{{casting._SOAP}}}Body'))[0]
        name = action.tag.rsplit('}', 1)[-1]
        service = action.tag[1:].split('}')[0]
        calls.append((url, name, {item.tag: item.text for item in action}))
        return 200, f'<s:Envelope xmlns:s="{casting._SOAP}"><s:Body><u:{name}Response xmlns:u="{service}"/></s:Body></s:Envelope>'.encode()

    monkeypatch.setattr(casting, '_request', request)
    controller = casting.CastController()
    device = controller.connect(LINK)
    assert device['name'] == 'Room A06'
    assert device['address'] == '192.168.1.23'
    assert 'token' not in device and 'control_url' not in device
    assert calls[0] == (ORIGIN + '/_urn:schemas-upnp-org:service:ConnectionManager_control',
                        'SetAuthorization', {'Token': 'test-room-token', 'Enable': '1'})
    assert calls[1][1:] == ('GetTransportInfo', {'InstanceID': '0'})
    controller.control(device['id'], 'play')
    assert calls[-1][1:] == ('Play', {'InstanceID': '0', 'Speed': '1'})


@pytest.mark.parametrize('receiver', [
    'http://127.0.0.1', 'http://169.254.169.254', 'http://example.com',
    'http://user@192.168.1.23', 'https://192.168.1.23', 'http://192.168.1.23/path',
])
def test_pairing_rejects_unsafe_receiver_before_network(receiver, monkeypatch):
    link = 'http://conn.dolphinstar.cn/Remote?' + urlencode({'url': receiver, 'token': 'test-token'})
    monkeypatch.setattr(casting, '_request', lambda *a, **kw: pytest.fail('Unsafe network request'))
    with pytest.raises(casting.CastError):
        casting.CastController().connect(link)


def test_photo_decoding_and_http_upload_limits(tmp_path, monkeypatch):
    token = 'test-access-token-' + 'a' * 32
    app = create_app(tmp_path, token=token, public_url='http://192.168.1.10:8930')
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 50000),
                    headers={'Authorization': 'Bearer ' + token}) as client:
        for format in ('PNG', 'JPEG', 'WEBP'):
            result = client.post('/api/cast/qr', content=image_bytes(format=format),
                                 headers={'Content-Type': 'application/octet-stream'})
            assert result.status_code == 200, result.text
            assert result.json() == {'text': LINK, 'name': 'Room A06', 'address': '192.168.1.23'}
        assert client.post('/api/cast/qr', content=image_bytes(), headers={'Authorization': ''}).status_code == 401
        assert client.post('/api/cast/qr', content=b'not an image').status_code == 400
        assert client.post('/api/cast/qr', content=b'x' * (10 * 1024 * 1024 + 1)).status_code == 413
        assert client.post('/api/cast/qr', content=image_bytes('https://example.com/')).status_code == 400
        monkeypatch.setattr(app.state.caster, 'connect', lambda text: {'id': 'room', 'name': 'Room A06', 'address': '192.168.1.23', 'model': 'DolphinStar'})
        assert client.post('/api/cast/connect', json={'text': LINK}).json()['id'] == 'room'
        assert client.post('/api/cast/connect', json={'text': LINK, 'extra': True}).status_code == 422
        assert list(app.state.studio.uploads.iterdir()) == []


def test_authentication_fault_does_not_register_device(monkeypatch):
    monkeypatch.setattr(casting, '_request', lambda *a, **kw: (500,
        f'<s:Envelope xmlns:s="{casting._SOAP}"><s:Body><s:Fault/></s:Body></s:Envelope>'.encode()))
    controller = casting.CastController()
    with pytest.raises(casting.CastError):
        controller.connect(LINK)
    assert controller._devices == {}


def test_empty_and_ambiguous_images_require_clear_room_code():
    blank = io.BytesIO()
    Image.new('RGB', (400, 400), 'white').save(blank, format='PNG')
    with pytest.raises(casting.CastError):
        casting.read_cast_qr(blank.getvalue())
    codes = [qrcode.make(text).convert('RGB') for text in (LINK, REMOTE)]
    canvas = Image.new('RGB', (sum(code.width for code in codes), max(code.height for code in codes)), 'white')
    canvas.paste(codes[0], (0, 0))
    canvas.paste(codes[1], (codes[0].width, 0))
    output = io.BytesIO()
    canvas.save(output, format='PNG')
    with pytest.raises(casting.CastError, match='多个'):
        casting.read_cast_qr(output.getvalue())
