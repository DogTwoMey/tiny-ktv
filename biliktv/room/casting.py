"""LAN-only UPnP AVTransport controller; renderers must support HTTP MP4 playback.

Protocol: https://www.upnp.org/specs/av/UPnP-av-AVTransport-v3-Service.pdf
Discovery: https://www.upnp.org/specs/arch/UPnP-arch-DeviceArchitecture-v1.1.pdf
"""

import base64
import binascii
import hashlib
import http.client
import io
import ipaddress
import math
import re
import socket
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urljoin, urlsplit


_RENDERER = 'urn:schemas-upnp-org:device:MediaRenderer:1'
_SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
_PRIVATE = tuple(ipaddress.ip_network(value) for value in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
_MAX_XML = 128 * 1024
_MAX_DEVICES = 16
_MAX_RESPONSES = 128
_CACHE_SECONDS = 300
MAX_QR_UPLOAD = 10 * 1024 * 1024


class CastError(ValueError):
    """A renderer or casting request could not be used safely."""


# region QR pairing

def parse_cast_link(text: str) -> dict:
    if (not isinstance(text, str) or not text.strip() or len(text) > 4096
            or any(ord(char) < 32 for char in text) or '\\' in text):
        raise CastError('请提供完整的包厢二维码链接')
    link = text.strip()
    for _ in range(2):
        try:
            parsed = urlsplit(link)
            port = parsed.port
            query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
        except ValueError as exc:
            raise CastError('包厢二维码链接无效') from exc
        if (parsed.scheme not in ('http', 'https') or parsed.username is not None
                or parsed.password is not None or parsed.fragment or port not in (None, 80, 443)
                or any(len(values) != 1 for values in query.values())):
            raise CastError('包厢二维码链接无效')
        if parsed.hostname == 'wx.chunk.cn' and parsed.path == '/projection/login':
            try:
                link = base64.b64decode(query['projection_url'][0], validate=True).decode('utf-8')
            except (KeyError, ValueError, binascii.Error, UnicodeError) as exc:
                raise CastError('纯 K 二维码缺少有效投屏地址，请重新扫码') from exc
            continue
        if parsed.hostname == 'conn.dolphinstar.cn' and parsed.path == '/Remote':
            receiver = query.get('url', [''])[0]
            target = _private_url(receiver)
            if target.path not in ('', '/') or target.query:
                raise CastError('二维码接收地址必须是局域网 HTTP 来源')
            token = query.get('token', [''])[0]
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', token):
                raise CastError('二维码缺少有效认证令牌，请使用包厢当前二维码')
            name = query.get('name', [''])[0]
            name = ''.join(char for char in name if ord(char) >= 32)[:128]
            return {'origin': target._replace(path='').geturl(), 'address': target.hostname,
                    'name': name or target.hostname, 'token': token}
        break
    raise CastError('请上传或粘贴纯 K / 海豚星空的包厢投屏二维码')


def read_cast_qr(data: bytes) -> dict:
    if not data or len(data) > MAX_QR_UPLOAD:
        raise CastError('二维码图片须为 10 MB 以内的 PNG、JPEG 或 WebP')
    import zxingcpp
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ('PNG', 'JPEG', 'WEBP') or image.width * image.height > 50_000_000:
                raise CastError('请选择 PNG、JPEG 或 WebP 图片，像素不超过 5000 万')
            image = ImageOps.exif_transpose(image)
            image.thumbnail((4096, 4096))
            codes = zxingcpp.read_barcodes(image.convert('RGB'), formats=zxingcpp.BarcodeFormat.QRCode)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        if isinstance(exc, CastError):
            raise
        raise CastError('无法读取图片，请选择 PNG、JPEG 或 WebP 截图或照片') from exc
    links = set()
    for code in codes:
        try:
            parse_cast_link(code.text)
        except CastError:
            continue
        links.add(code.text)
    if len(links) != 1:
        raise CastError('图片中有多个包厢二维码，请裁剪后重试' if links else
                        '未识别到包厢投屏二维码，请上传清晰图片或粘贴扫码链接')
    text = links.pop()
    target = parse_cast_link(text)
    return {'text': text, 'name': target['name'], 'address': target['address']}

# endregion


# Accept literal LAN IPv4 addresses without DNS or metadata-address ambiguity.
def _private_address(value: str) -> str:
    try:
        address = ipaddress.IPv4Address(value)
    except (ValueError, TypeError) as exc:
        raise CastError('Casting requires a literal private IPv4 address') from exc
    if not any(address in network for network in _PRIVATE):
        raise CastError('Casting is restricted to private IPv4 networks')
    return str(address)


# Pin descriptions and control URLs to the address that answered discovery.
def _private_url(value: str, address: str | None = None):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(char) <= 32 for char in value) or '\\' in value:
        raise CastError('Invalid casting URL')
    try:
        parsed = urlsplit(value)
        host = _private_address(parsed.hostname)
        port = parsed.port
    except ValueError as exc:
        raise CastError('Invalid casting URL') from exc
    if parsed.scheme != 'http' or parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise CastError('Casting requires an HTTP URL without credentials or fragments')
    if (port is not None and port == 0) or (address is not None and host != address):
        raise CastError('Casting URL must match the discovered renderer address')
    return parsed


# Bound and reject XML declarations capable of defining entity expansions.
def _xml(data: bytes) -> ET.Element:
    if len(data) > _MAX_XML:
        raise CastError('Renderer response is too large')
    try:
        content = data.decode('utf-8-sig')
        if '<!DOCTYPE' in content.upper() or '<!ENTITY' in content.upper():
            raise CastError('Renderer XML declarations are unsupported')
        return ET.fromstring(content)
    except (UnicodeError, ET.ParseError) as exc:
        raise CastError('Renderer returned invalid UTF-8 XML') from exc


# Read only direct children so embedded devices cannot supply a sibling service.
def _child_text(element: ET.Element, name: str) -> str:
    child = next((child for child in element if child.tag.rsplit('}', 1)[-1] == name), None)
    return (child.text or '').strip() if child is not None else ''


# Interrupt slow-drip headers or bodies at the overall request deadline.
def _shutdown(transport):
    try:
        transport.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


# Use direct HTTP connections: proxies and redirects must never change the target.
def _request(url: str, address: str, method='GET', body=None, headers=None, timeout=2.0):
    parsed = _private_url(url, address)
    connection = http.client.HTTPConnection(address, parsed.port or 80, timeout=timeout)
    deadline = time.monotonic() + timeout
    timer, response = None, None
    try:
        connection.connect()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CastError('Renderer response timed out')
        timer = threading.Timer(remaining, _shutdown, args=(connection.sock,))
        timer.daemon = True
        timer.start()
        path = parsed.path or '/'
        if parsed.query:
            path += '?' + parsed.query
        connection.request(method, path, body=body, headers={'Connection': 'close', **(headers or {})})
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise CastError('Renderer redirects are unsupported')
        if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
            raise CastError('Compressed renderer responses are unsupported')
        length = response.getheader('Content-Length')
        if length and (not length.isdigit() or len(length) > 9 or int(length) > _MAX_XML):
            raise CastError('Renderer response is too large')
        chunks = bytearray()
        while len(chunks) <= _MAX_XML:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CastError('Renderer response timed out')
            if connection.sock is not None:
                connection.sock.settimeout(remaining)
            chunk = response.read1(min(8192, _MAX_XML + 1 - len(chunks)))
            if not chunk:
                return response.status, bytes(chunks)
            chunks.extend(chunk)
        raise CastError('Renderer response is too large')
    except (OSError, http.client.HTTPException) as exc:
        raise CastError('Cannot communicate with the renderer') from exc
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        connection.close()


# Extract one well-formed SSDP response and reject duplicate location headers.
def _location(packet: bytes, address: str) -> str:
    lines = packet.decode('ascii', errors='strict').split('\r\n')
    if len(lines[0].split()) < 2 or lines[0].split()[:2] not in (['HTTP/1.1', '200'], ['HTTP/1.0', '200']):
        raise CastError('Invalid SSDP response')
    headers = {}
    for line in lines[1:]:
        if not line:
            break
        name, separator, value = line.partition(':')
        if not separator or name.lower() in headers:
            raise CastError('Invalid SSDP headers')
        headers[name.lower()] = value.strip()
    if headers.get('st') != _RENDERER or not headers.get('location'):
        raise CastError('SSDP response is not a media renderer')
    location = headers['location']
    _private_url(location, address)
    return location


class CastController:
    """Discover and control selected LAN renderers; no network I/O on construction."""

    def __init__(self):
        self._devices = {}
        self._lock = threading.RLock()

    def connect(self, text: str) -> dict:
        target = parse_cast_link(text)
        origin, address = target['origin'], target['address']
        auth = {'address': address,
                'control_url': origin + '/_urn:schemas-upnp-org:service:ConnectionManager_control',
                'service_type': 'urn:schemas-upnp-org:service:ConnectionManager:1'}
        device = {'id': hashlib.sha256(origin.encode()).hexdigest()[:24],
                  'name': target['name'], 'address': address, 'model': 'DolphinStar',
                  'paired': True,
                  'control_url': origin + '/_urn:schemas-upnp-org:service:AVTransport_control',
                  'service_type': 'urn:schemas-upnp-org:service:AVTransport:1'}
        with self._lock:
            if len(self._devices) >= _MAX_DEVICES and device['id'] not in self._devices:
                raise CastError('接收设备数量已达上限，请重新搜索设备')
            try:
                # NOTE: http://conn.dolphinstar.cn/pages/tele/simple/dest/app.min.js defines token authorization without InstanceID.
                self._action(auth, 'SetAuthorization', {'Token': target['token'], 'Enable': '1'}, instance_id=False)
                self._action(device, 'GetTransportInfo', {})
            except CastError as exc:
                raise CastError('包厢连接失败，请确认运行 tiny-ktv 的主机已接入包厢 Wi-Fi，并使用当前二维码重试') from exc
            device['expires'] = time.monotonic() + _CACHE_SECONDS
            self._devices[device['id']] = device
            return self._public(device)

    # Return a fresh, bounded list of renderers with opaque selection IDs.
    def discover(self, timeout: float = 2.0) -> list[dict]:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0.1 <= timeout <= 5:
            raise CastError('Discovery timeout must be between 0.1 and 5 seconds')
        request = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
                   'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ' + _RENDERER + '\r\n\r\n').encode('ascii')
        with self._lock:
            devices = {key: device for key, device in self._devices.items() if device.get('paired')}
            seen = set()
            deadline = time.monotonic() + timeout
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                    sock.bind(('', 0))
                    sock.sendto(request, ('239.255.255.250', 1900))
                    for _ in range(_MAX_RESPONSES):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or len(devices) >= _MAX_DEVICES:
                            break
                        sock.settimeout(remaining)
                        try:
                            packet, sender = sock.recvfrom(8192)
                        except socket.timeout:
                            break
                        try:
                            address = _private_address(sender[0])
                            location = _location(packet, address)
                            if location in seen or len(seen) >= _MAX_DEVICES:
                                continue
                            seen.add(location)
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            status, payload = _request(location, address, timeout=min(remaining, 1.0))
                            if status != 200:
                                continue
                            device = self._describe(payload, location, address)
                            devices[device['id']] = device
                        except (CastError, UnicodeError):
                            continue
            except OSError as exc:
                raise CastError('LAN discovery failed; check the network and firewall') from exc
            self._devices = devices
            return [self._public(device) for device in devices.values()]

    # Validate the device descriptor before retaining any control endpoint.
    def _describe(self, payload: bytes, location: str, address: str) -> dict:
        root = _xml(payload)
        base = _child_text(root, 'URLBase') or location
        _private_url(base, address)
        for device in root.iter():
            if device.tag.rsplit('}', 1)[-1] != 'device':
                continue
            if not re.fullmatch(r'urn:schemas-upnp-org:device:MediaRenderer:\d+', _child_text(device, 'deviceType')):
                continue
            for child in device:
                if child.tag.rsplit('}', 1)[-1] != 'serviceList':
                    continue
                for service in child:
                    service_type = _child_text(service, 'serviceType')
                    if not re.fullmatch(r'urn:schemas-upnp-org:service:AVTransport:\d+', service_type):
                        continue
                    control = _child_text(service, 'controlURL')
                    if not control:
                        continue
                    endpoint = urljoin(base, control)
                    _private_url(endpoint, address)
                    identity = address + '\n' + (_child_text(device, 'UDN') or location) + '\n' + service_type
                    name = _child_text(device, 'friendlyName') or address
                    return {
                        'id': hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24],
                        'name': ''.join(char for char in name if ord(char) >= 32)[:128],
                        'address': address,
                        'model': _child_text(device, 'modelName')[:128],
                        'control_url': endpoint,
                        'service_type': service_type,
                        'expires': time.monotonic() + _CACHE_SECONDS,
                    }
        raise CastError('Renderer has no AVTransport service')

    # Expose selection metadata without giving clients arbitrary control URLs.
    @staticmethod
    def _public(device: dict) -> dict:
        return {key: device[key] for key in ('id', 'name', 'address', 'model')}

    def _device(self, device_id: str) -> dict:
        if not isinstance(device_id, str):
            raise CastError('Invalid renderer ID')
        device = self._devices.get(device_id)
        if device is None or (not device.get('paired') and device['expires'] < time.monotonic()):
            raise CastError('Renderer is unavailable; discover devices again')
        return device

    # Bind scoped media tickets to the selected, recently discovered renderer.
    def device_address(self, device_id: str) -> str:
        with self._lock:
            return self._device(device_id)['address']

    # Send a SOAP action and propagate protocol faults without HTTP redirects.
    def _action(self, device: dict, name: str, arguments: dict, *, instance_id=True) -> dict:
        envelope = ET.Element(f'{{{_SOAP}}}Envelope', {f'{{{_SOAP}}}encodingStyle': 'http://schemas.xmlsoap.org/soap/encoding/'})
        body = ET.SubElement(envelope, f'{{{_SOAP}}}Body')
        action = ET.SubElement(body, f"{{{device['service_type']}}}{name}")
        for key, value in {**({'InstanceID': '0'} if instance_id else {}), **arguments}.items():
            ET.SubElement(action, key).text = str(value)
        status, payload = _request(
            device['control_url'], device['address'], method='POST',
            body=ET.tostring(envelope, encoding='utf-8', xml_declaration=True),
            headers={'Content-Type': 'text/xml; charset="utf-8"', 'SOAPACTION': f'"{device["service_type"]}#{name}"'},
        )
        root = _xml(payload)
        fault = next((item for item in root.iter() if item.tag.rsplit('}', 1)[-1] == 'Fault'), None)
        if fault is not None:
            detail = next((item.text for item in fault.iter() if item.tag.rsplit('}', 1)[-1] == 'errorDescription'), 'UPnP fault')
            raise CastError(f'Renderer rejected {name}: {str(detail)[:160]}')
        response = root.find(f'.//{{{device["service_type"]}}}{name}Response')
        if status != 200 or response is None:
            raise CastError(f'Renderer returned an invalid {name} response')
        return {item.tag.rsplit('}', 1)[-1]: (item.text or '')[:512] for item in response}

    # Cast only worker-generated, scoped media URLs supplied by the server layer.
    def cast(self, device_id: str, media_url: str, title: str = '') -> dict:
        parsed = _private_url(media_url)
        if not re.fullmatch(r'/api/cast/media/[A-Za-z0-9_-]{16,128}', parsed.path) or parsed.query:
            raise CastError('Casting requires a scoped media URL generated by this worker')
        if not isinstance(title, str) or len(title) > 512 or any(ord(char) < 32 for char in title):
            raise CastError('Invalid media title')
        metadata = ET.Element('DIDL-Lite', {'xmlns': 'urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/',
                                          'xmlns:dc': 'http://purl.org/dc/elements/1.1/',
                                          'xmlns:upnp': 'urn:schemas-upnp-org:metadata-1-0/upnp/'})
        item = ET.SubElement(metadata, 'item', {'id': '0', 'parentID': '-1', 'restricted': '1'})
        ET.SubElement(item, 'dc:title').text = title or 'KTV'
        ET.SubElement(item, 'upnp:class').text = 'object.item.videoItem'
        ET.SubElement(item, 'res', {'protocolInfo': 'http-get:*:video/mp4:*'}).text = media_url
        with self._lock:
            device = self._device(device_id)
            self._action(device, 'SetAVTransportURI', {'CurrentURI': media_url, 'CurrentURIMetaData': ET.tostring(metadata, encoding='unicode')})
            self._action(device, 'Play', {'Speed': '1'})
            return {'device_id': device_id, 'action': 'play'}

    # Operate the selected device or query its authoritative transport state.
    def control(self, device_id: str, action: str) -> dict:
        actions = {'play': ('Play', {'Speed': '1'}), 'pause': ('Pause', {}), 'stop': ('Stop', {}), 'state': ('GetTransportInfo', {})}
        if not isinstance(action, str) or action not in actions:
            raise CastError('Unsupported renderer action')
        with self._lock:
            device = self._device(device_id)
            name, arguments = actions[action]
            result = self._action(device, name, arguments)
            return {'device_id': device_id, 'action': action, **result}
