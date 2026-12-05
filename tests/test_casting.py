import socket
import threading
import time
import xml.etree.ElementTree as ET

import pytest

from biliktv.room import casting


ADDRESS = '192.168.1.23'
LOCATION = f'http://{ADDRESS}:1400/device.xml'
MEDIA = 'http://192.168.1.10:8765/api/cast/media/abcdefghijklmnopqrstuv'
SERVICE = 'urn:schemas-upnp-org:service:AVTransport:1'


def descriptor(control='/transport', base=''):
    return f'''<?xml version="1.0"?>
    <root xmlns="urn:schemas-upnp-org:device-1-0">
      {f'<URLBase>{base}</URLBase>' if base else ''}
      <device><deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
        <friendlyName>Living room</friendlyName><modelName>Test TV</modelName><UDN>uuid:tv</UDN>
        <serviceList><service><serviceType>{SERVICE}</serviceType>
          <controlURL>{control}</controlURL>
        </service></serviceList>
      </device>
    </root>'''.encode()


def response(action, content=''):
    return f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><u:{action}Response xmlns:u="{SERVICE}">{content}</u:{action}Response></s:Body></s:Envelope>'.encode()


def controller():
    value = casting.CastController()
    device = value._describe(descriptor(), LOCATION, ADDRESS)
    value._devices[device['id']] = device
    return value, device['id']


def test_discovery_handles_invalid_and_duplicate_responses(monkeypatch):
    valid = f'HTTP/1.1 200 OK\r\nST: {casting._RENDERER}\r\nLOCATION: {LOCATION}\r\n\r\n'.encode()
    packets = iter([
        (valid, ('8.8.8.8', 1900)),
        (valid.replace(ADDRESS.encode(), b'127.0.0.1'), (ADDRESS, 1900)),
        (valid.replace(ADDRESS.encode(), b'192.168.1.55'), (ADDRESS, 1900)),
        (valid, (ADDRESS, 1900)),
        (valid, (ADDRESS, 1900)),
    ])
    requests = []

    class Datagram:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def setsockopt(self, *args): assert args[-1] == 1
        def bind(self, address): assert address == ('', 0)
        def settimeout(self, timeout): assert 0 < timeout <= 2
        def sendto(self, payload, address):
            assert address == ('239.255.255.250', 1900)
            assert b'M-SEARCH * HTTP/1.1' in payload
        def recvfrom(self, size):
            try:
                return next(packets)
            except StopIteration:
                raise socket.timeout

    def fetch(url, address, **kwargs):
        requests.append((url, address))
        return 200, descriptor()

    monkeypatch.setattr(casting.socket, 'socket', lambda *args: Datagram())
    monkeypatch.setattr(casting, '_request', fetch)
    value = casting.CastController()
    devices = value.discover()
    assert len(devices) == 1
    assert devices[0]['name'] == 'Living room'
    assert len(devices[0]['id']) == 24
    assert 'control_url' not in devices[0]
    assert requests == [(LOCATION, ADDRESS)]
    assert value._device(devices[0]['id'])['control_url'] == f'http://{ADDRESS}:1400/transport'


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/device.xml', 'http://169.254.169.254/latest/meta-data/',
    'http://8.8.8.8/device.xml', 'http://localhost/device.xml',
    'http://user:password@192.168.1.23/device.xml', 'https://192.168.1.23/device.xml',
    'http://[::1]/device.xml', 'http://192.168.1.23:0/device.xml',
    'http://192.168.1.23/device.xml#secret', 'http://192.168.1.23\n/device.xml',
])
def test_reject_non_lan_or_ambiguous_urls(url):
    with pytest.raises(casting.CastError):
        casting._private_url(url)


@pytest.mark.parametrize('control,base', [
    ('http://192.168.1.55/control', ''), ('//169.254.169.254/control', ''),
    ('/control', 'http://192.168.1.55/'), ('/control', 'http://evil.invalid/'),
    ('http://user@192.168.1.23/control', ''),
])
def test_descriptor_cannot_redirect_controller(control, base):
    with pytest.raises(casting.CastError):
        casting.CastController()._describe(descriptor(control, base), LOCATION, ADDRESS)


def test_xml_payload_limits_and_entities():
    for payload in (b'x' * (casting._MAX_XML + 1), b'<!DOCTYPE x [<!ENTITY a "aaa">]><x>&a;</x>', '<x/>'.encode('utf-16')):
        with pytest.raises(casting.CastError):
            casting._xml(payload)


def test_cast_and_controls_are_escaped_soap_and_state_is_authoritative(monkeypatch):
    value, device_id = controller()
    calls = []

    def send(url, address, **kwargs):
        assert url == f'http://{ADDRESS}:1400/transport'
        assert address == ADDRESS
        assert kwargs['method'] == 'POST'
        envelope = ET.fromstring(kwargs['body'])
        action = list(envelope.find(f'{{{casting._SOAP}}}Body'))[0]
        name = action.tag.rsplit('}', 1)[-1]
        assert kwargs['headers']['SOAPACTION'] == f'"{SERVICE}#{name}"'
        arguments = {item.tag: item.text for item in action}
        assert arguments['InstanceID'] == '0'
        calls.append((name, arguments))
        content = '<CurrentTransportState>PAUSED_PLAYBACK</CurrentTransportState>' if name == 'GetTransportInfo' else ''
        return 200, response(name, content)

    monkeypatch.setattr(casting, '_request', send)
    assert value.cast(device_id, MEDIA, 'Song <A> & "B"')['action'] == 'play'
    assert calls[0][0] == 'SetAVTransportURI'
    assert calls[0][1]['CurrentURI'] == MEDIA
    metadata = ET.fromstring(calls[0][1]['CurrentURIMetaData'])
    assert metadata.find('.//{http://purl.org/dc/elements/1.1/}title').text == 'Song <A> & "B"'
    assert calls[1] == ('Play', {'InstanceID': '0', 'Speed': '1'})
    value.control(device_id, 'pause')
    value.control(device_id, 'stop')
    assert value.control(device_id, 'state')['CurrentTransportState'] == 'PAUSED_PLAYBACK'


def test_control_requires_recent_discovery_and_scoped_media(monkeypatch):
    value, device_id = controller()
    assert value.device_address(device_id) == ADDRESS
    monkeypatch.setattr(casting, '_request', lambda *args, **kwargs: pytest.fail('Network request was not authorized'))
    with pytest.raises(casting.CastError, match='discover'):
        value.control('unknown', 'play')
    with pytest.raises(casting.CastError, match='Unsupported'):
        value.control(device_id, 'Seek')
    for media in ('http://192.168.1.10/private', MEDIA + '?token=arbitrary', 'http://127.0.0.1/api/cast/media/abcdefghijklmnop'):
        with pytest.raises(casting.CastError):
            value.cast(device_id, media)
    value._devices[device_id]['expires'] = 0
    with pytest.raises(casting.CastError, match='discover'):
        value.control(device_id, 'stop')
    with pytest.raises(casting.CastError, match='discover'):
        value.device_address(device_id)


def test_soap_fault_does_not_claim_playback(monkeypatch):
    value, device_id = controller()
    calls = []

    def fail(*args, **kwargs):
        calls.append(kwargs['headers']['SOAPACTION'])
        return 500, b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault><detail><errorDescription>Unsupported format</errorDescription></detail></s:Fault></s:Body></s:Envelope>'

    monkeypatch.setattr(casting, '_request', fail)
    with pytest.raises(casting.CastError, match='Unsupported format'):
        value.cast(device_id, MEDIA)
    assert len(calls) == 1


@pytest.mark.parametrize('status,headers,data,message', [
    (302, {'Location': 'http://127.0.0.1/private'}, b'', 'redirects'),
    (200, {'Content-Length': str(casting._MAX_XML + 1)}, b'', 'too large'),
    (200, {'Content-Encoding': 'gzip'}, b'', 'Compressed'),
    (200, {}, b'x' * (casting._MAX_XML + 1), 'too large'),
], ids=['redirect', 'content-length', 'compression', 'stream-limit'])
def test_http_response_safety(monkeypatch, status, headers, data, message):
    closed = []
    remaining = bytearray(data)

    class Response:
        def __init__(self): self.status = status
        def getheader(self, name, default=None): return headers.get(name, default)
        def read1(self, length):
            value = bytes(remaining[:length])
            del remaining[:length]
            return value
        def close(self): pass

    class Connection:
        sock = None
        def __init__(self, address, port, timeout):
            assert address == ADDRESS
            assert port == 1400
            assert timeout == 2.0
        def request(self, method, path, **kwargs): assert path == '/device.xml'
        def connect(self): pass
        def getresponse(self): return Response()
        def close(self): closed.append(True)

    monkeypatch.setattr(casting.http.client, 'HTTPConnection', Connection)
    with pytest.raises(casting.CastError, match=message):
        casting._request(LOCATION, ADDRESS)
    assert closed == [True]


@pytest.mark.parametrize('timeout', [0, 6, True, float('nan'), float('inf'), '2'])
def test_discovery_timeout_bound(timeout):
    with pytest.raises(casting.CastError):
        casting.CastController().discover(timeout)


def test_http_header_deadline_interrupts_incomplete_response(monkeypatch):
    client, server = socket.socketpair()
    original = casting.http.client.HTTPConnection
    stop = threading.Event()

    class Connection(original):
        def connect(self):
            self.sock = client
            self.sock.settimeout(self.timeout)

    def drip():
        try:
            server.sendall(b'HTTP/1.1 200 OK\r\nX-Test: ')
            for _ in range(100):
                if stop.wait(0.02):
                    break
                server.sendall(b'x')
        except OSError:
            pass

    monkeypatch.setattr(casting.http.client, 'HTTPConnection', Connection)
    sender = threading.Thread(target=drip, daemon=True)
    sender.start()
    try:
        start = time.monotonic()
        with pytest.raises(casting.CastError):
            casting._request(LOCATION, ADDRESS, timeout=0.08)
        assert time.monotonic() - start < 0.8
    finally:
        stop.set()
        client.close()
        server.close()
        sender.join(1)
