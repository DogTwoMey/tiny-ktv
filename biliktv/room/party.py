import copy
import hashlib
import json
import secrets
import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..media.production import MixSettings
from ..core.store import Conflict


class GuestAccessDenied(PermissionError):
    pass


class SingingEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    asset_id: str = Field(min_length=1, max_length=128)
    singer: str = Field(default='', max_length=80)
    key: int = Field(default=0, ge=-12, le=12)
    rate: float = Field(default=1., ge=.5, le=1.5, allow_inf_nan=False)
    gains: dict[str, float] = Field(default_factory=dict, max_length=20)

    @field_validator('singer')
    @classmethod
    def plain_name(cls, value):
        if any(ord(char) < 32 for char in value):
            raise ValueError('演唱者名称不能含控制字符')
        return value.strip()

    @field_validator('gains')
    @classmethod
    def valid_gains(cls, value):
        if value:
            MixSettings(gains=value)
        return value


class QueueCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    operation: Literal['add', 'update', 'start', 'finish', 'skip', 'previous', 'switch', 'clear_history', 'remove', 'reorder', 'approve', 'reject', 'migrate']
    revision: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=8, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    entry_id: str | None = Field(default=None, max_length=64)
    entry: SingingEntry | None = None
    order: list[str] = Field(default_factory=list, max_length=500)
    legacy_assets: list[str] = Field(default_factory=list, max_length=500)
    advance: bool = False


class GuestRequest(SingingEntry):
    request_id: str = Field(min_length=8, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')


class GuestRender(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    asset_id: str = Field(min_length=1, max_length=128)


class PartyClock(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    entry_id: str = Field(min_length=1, max_length=64)
    time: float = Field(ge=0, le=7200, allow_inf_nan=False)
    rate: float = Field(ge=.5, le=1.5, allow_inf_nan=False)
    playing: bool


class PartyQueue:
    def __init__(self, studio):
        self.studio = studio

    def load(self):
        try:
            return self.studio.get('party', 'queue')
        except KeyError:
            state = {'id': 'queue', 'version': 1, 'revision': uuid.uuid4().hex,
                     'migrated': False, 'entries': [], 'receipts': []}
            self.studio.put('party', state)
            return state

    def publish(self, state):
        state['revision'] = uuid.uuid4().hex
        self.studio.put('party', state)

    def playable(self, asset_id):
        asset = self.studio.get('asset', asset_id)
        if asset['kind'] not in ('audio', 'video', 'project'):
            raise ValueError('此资源不能加入演唱队列')
        self.studio.media(asset_id)
        return asset

    def snapshot(self):
        with self.studio.lock:
            state = self.load()
            changed = False
            for entry in state['entries']:
                if entry['status'] == 'preparing':
                    try:
                        job = self.studio.get('job', entry['preparation_job_id'])
                    except KeyError:
                        job = {'status': 'failed'}
                    if job['status'] == 'completed':
                        try:
                            project = self.studio.project(entry['asset_id'])
                            self.playable(job['asset_id'])
                            matches = project['revision'] == entry.get('source_revision') and project['source_fingerprint'] == entry.get('source_fingerprint')
                        except (KeyError, ValueError, OSError):
                            matches = False
                        if matches:
                            entry.update(status='current', prepared_asset_id=job['asset_id'])
                        else:
                            entry.update(status='queued', preparation_failed=True)
                        changed = True
                    elif job['status'] in ('failed', 'cancelled'):
                        entry.update(status='queued', preparation_failed=True)
                        changed = True
            if changed:
                self.publish(state)
            result = {key: state[key] for key in ('version', 'revision', 'migrated', 'entries')}
            result = copy.deepcopy(result)
            for entry in result['entries']:
                entry.pop('guest_id', None)
                entry.pop('session_id', None)
                try:
                    self.playable(entry['asset_id'])
                    if entry['status'] == 'current' and entry.get('prepared_asset_id'):
                        self.playable(entry['prepared_asset_id'])
                    entry['available'] = True
                except (KeyError, ValueError, OSError):
                    entry['available'] = False
            return result

    def append(self, state, value, status='queued', **owner):
        if len(state['entries']) >= 500:
            raise ValueError('队列最多保留 500 条，请先移除已完成项目')
        self.playable(value['asset_id'])
        entry = {**value, 'id': uuid.uuid4().hex, 'status': status, 'created_at': time.time(), **owner}
        state['entries'].append(entry)
        return entry

    def start(self, state, entry):
        if any(e['status'] in ('current', 'preparing') for e in state['entries']):
            raise Conflict('请先完成或跳过当前演唱')
        if entry['status'] != 'queued':
            raise ValueError('只能开始已排队的条目')
        asset = self.playable(entry['asset_id'])
        entry.pop('prepared_asset_id', None)
        if entry['key'] or entry['gains']:
            if asset['kind'] != 'project':
                raise ValueError('升降调与伴唱配方需要歌曲工程')
            project = self.studio.project(asset['id'])
            job = self.studio.produce(asset['id'], {'format': 'video', 'revision': project['revision'],
                'mix': {'key': entry['key'], 'tempo': 1., 'quality': 'standard', 'gains': entry['gains'] or {'processed': 0.}},
                'burn_subtitles': False})
            entry.update(status='preparing', preparation_job_id=job['id'], preparation_failed=False,
                         source_revision=project['revision'], source_fingerprint=project['source_fingerprint'])
        else:
            entry['status'] = 'current'

    def command(self, request):
        request = QueueCommand.model_validate(request).model_dump()
        digest = hashlib.sha256(json.dumps({k: v for k, v in request.items() if k != 'revision'}, sort_keys=True).encode()).hexdigest()
        with self.studio.lock:
            state = self.load()
            receipt = next((r for r in state['receipts'] if r['id'] == request['request_id']), None)
            if receipt:
                if receipt['digest'] != digest:
                    raise Conflict('重复请求的内容已改变')
                return self.snapshot()
            if request['revision'] != state['revision']:
                raise Conflict('共享队列已更新，请刷新后再操作')
            operation = request['operation']
            entry = next((e for e in state['entries'] if e['id'] == request['entry_id']), None)
            if operation == 'add':
                if not request['entry']:
                    raise ValueError('缺少演唱条目')
                self.append(state, request['entry'])
            elif operation == 'migrate':
                if not state['migrated']:
                    for asset_id in request['legacy_assets']:
                        try:
                            self.append(state, SingingEntry(asset_id=asset_id).model_dump())
                        except (KeyError, OSError, ValueError):
                            continue
                    state['migrated'] = True
            elif operation == 'reorder':
                order = request['order']
                if len(order) != len(set(order)) or set(order) != {e['id'] for e in state['entries']}:
                    raise ValueError('排序必须完整且没有重复条目')
                by_id = {e['id']: e for e in state['entries']}
                state['entries'] = [by_id[identifier] for identifier in order]
            elif operation == 'previous':
                current_index = next((i for i, e in enumerate(state['entries']) if e['status'] in ('current', 'preparing')), None)
                candidates = [e for e in reversed(state['entries'][:current_index]) if e['status'] in ('completed', 'skipped')] if current_index is not None else [e for e in reversed(state['entries']) if e['status'] in ('completed', 'skipped')]
                if not candidates and current_index is not None:
                    candidates = [e for e in reversed(state['entries']) if e['status'] in ('completed', 'skipped')]
                target = None
                for candidate in candidates:
                    try:
                        self.playable(candidate['asset_id'])
                    except (KeyError, ValueError, OSError):
                        continue
                    target = candidate
                    break
                if not target:
                    raise ValueError('没有可返回的上一首歌曲')
                if current_index is not None:
                    active = state['entries'][current_index]
                    if active['status'] == 'preparing':
                        self.studio.cancel(active['preparation_job_id'])
                    active['status'] = 'queued'
                target['status'] = 'queued'
                self.start(state, target)
            elif operation == 'clear_history':
                state['entries'] = [e for e in state['entries'] if e['status'] not in ('completed', 'skipped', 'rejected')]
            else:
                if not entry:
                    raise KeyError(request['entry_id'])
                if operation == 'start':
                    self.start(state, entry)
                elif operation == 'switch':
                    if entry['status'] in ('current', 'preparing'):
                        raise ValueError('该歌曲已在演唱中')
                    if entry['status'] == 'pending':
                        raise ValueError('请先接收该点歌请求')
                    self.playable(entry['asset_id'])
                    for active in state['entries']:
                        if active['status'] in ('current', 'preparing'):
                            if active['status'] == 'preparing':
                                self.studio.cancel(active['preparation_job_id'])
                            active['status'] = 'skipped'
                    entry['status'] = 'queued'
                    self.start(state, entry)
                elif operation in ('finish', 'skip'):
                    if entry['status'] not in ('current', 'preparing', 'queued'):
                        raise ValueError('该条目已经结束')
                    if entry['status'] == 'preparing':
                        self.studio.cancel(entry['preparation_job_id'])
                    entry['status'] = 'completed' if operation == 'finish' else 'skipped'
                    if request['advance']:
                        for following in (e for e in state['entries'] if e['status'] == 'queued'):
                            try:
                                self.playable(following['asset_id'])
                            except (KeyError, ValueError, OSError):
                                continue
                            try:
                                self.start(state, following)
                            except (KeyError, ValueError, OSError):
                                following['preparation_failed'] = True
                                continue
                            break
                elif operation == 'update':
                    if entry['status'] not in ('queued', 'pending', 'current', 'preparing') or not request['entry']:
                        raise ValueError('只可修改尚未结束的演唱条目')
                    self.playable(request['entry']['asset_id'])
                    if entry['status'] in ('current', 'preparing'):
                        mix_changed = (
                            entry['asset_id'] != request['entry']['asset_id']
                            or entry['key'] != request['entry']['key']
                            or entry['gains'] != request['entry']['gains']
                        )
                        if mix_changed:
                            if entry['status'] == 'preparing':
                                self.studio.cancel(entry['preparation_job_id'])
                            entry.update(request['entry'])
                            entry['status'] = 'queued'
                            self.start(state, entry)
                        else:
                            entry.update(request['entry'])
                    else:
                        entry.update(request['entry'])
                elif operation in ('approve', 'reject'):
                    if entry['status'] != 'pending':
                        raise ValueError('该点歌请求已经处理')
                    entry['status'] = 'queued' if operation == 'approve' else 'rejected'
                elif operation == 'remove':
                    if entry['status'] in ('current', 'preparing'):
                        raise ValueError('请先完成或跳过当前演唱')
                    state['entries'].remove(entry)
            state['receipts'] = [*state['receipts'][-199:], {'id': request['request_id'], 'digest': digest}]
            self.publish(state)
            return self.snapshot()

    def create_session(self):
        with self.studio.lock:
            sessions = self.studio.records('party_session')
            if sum(s['expires'] > time.time() and not s.get('revoked') for s in sessions) >= 32:
                raise ValueError('来宾会话已达上限，请结束不用的会话')
            token = secrets.token_urlsafe(32)
            session = {'id': uuid.uuid4().hex, 'token_hash': hashlib.sha256(token.encode()).hexdigest(),
                       'created_at': time.time(), 'expires': time.time() + 12 * 3600, 'revoked': False}
            self.studio.put('party_session', session)
            return {k: session[k] for k in ('id', 'expires')}, token

    def session(self, token):
        if not token or len(token) > 128:
            raise GuestAccessDenied('点歌会话已结束或过期')
        digest = hashlib.sha256(token.encode()).hexdigest()
        session = next((s for s in self.studio.records('party_session') if secrets.compare_digest(s['token_hash'], digest)), None)
        if not session or session['expires'] <= time.time() or session['revoked']:
            raise GuestAccessDenied('点歌会话已结束或过期')
        return session

    def guest(self, token, client_id):
        if not client_id or len(client_id) > 128 or len(client_id) < 24:
            raise GuestAccessDenied('来宾标识无效')
        return self.session(token), hashlib.sha256(client_id.encode()).hexdigest()

    def request_song(self, token, client_id, value):
        value = GuestRequest.model_validate(value).model_dump()
        with self.studio.lock:
            session, guest_id = self.guest(token, client_id)
            state = self.load()
            previous = next((e for e in state['entries'] if e.get('guest_id') == guest_id and e.get('session_id') == session['id'] and e.get('request_id') == value['request_id']), None)
            if previous:
                if any(previous[k] != v for k, v in value.items()):
                    raise Conflict('重复请求的内容已改变')
                return {'id': previous['id'], 'status': previous['status']}
            mine = [e for e in state['entries'] if e.get('guest_id') == guest_id and e.get('session_id') == session['id']]
            if sum(e['status'] in ('pending', 'queued') for e in mine) >= 6 or mine and time.time() - mine[-1]['created_at'] < 5:
                raise ValueError('点歌过于频繁，请等待主持处理')
            entry = self.append(state, value, 'pending', guest_id=guest_id, session_id=session['id'])
            self.publish(state)
            return {'id': entry['id'], 'status': entry['status']}

    def guest_state(self, token, client_id):
        with self.studio.lock:
            session, guest_id = self.guest(token, client_id)
            self.snapshot()
            entries = self.load()['entries']
            current = next((e for e in entries if e['status'] in ('current', 'preparing')), None)
            mine = [e for e in entries if e.get('guest_id') == guest_id and e.get('session_id') == session['id']]
            requests = []
            for entry in mine:
                waiting = 0.
                for preceding in entries:
                    if preceding['id'] == entry['id']:
                        break
                    if preceding['status'] not in ('current', 'preparing', 'queued'):
                        continue
                    try:
                        project = self.studio.project(preceding['asset_id'])
                        remaining = project['duration']
                        rate = preceding['rate']
                        if preceding['status'] == 'current':
                            try:
                                clock = self.studio.get('party_clock', 'current')
                                if clock['entry_id'] == preceding['id']:
                                    elapsed = min(10., max(0., time.time() - clock['updated_at'])) if clock['playing'] else 0.
                                    remaining = max(0., remaining - clock['time'] - elapsed * clock['rate'])
                                    rate = clock['rate']
                            except KeyError:
                                pass
                        waiting += remaining / rate
                    except (KeyError, ValueError, OSError):
                        waiting = None
                        break
                requests.append({**{k: entry[k] for k in ('id', 'asset_id', 'singer', 'status')},
                                 'wait_seconds': waiting if entry['status'] == 'queued' else None})
            return {'expires': session['expires'], 'current': {'singer': current['singer']} if current else None, 'requests': requests}

    def catalog(self):
        catalog = []
        for asset in self.studio.records('asset'):
            if asset.get('practice_recording_id') or self.studio.project_id(asset['id']) != asset['id']:
                continue
            try:
                self.playable(asset['id'])
                catalog.append({k: asset[k] for k in ('id', 'title', 'kind')})
            except (KeyError, ValueError, OSError):
                continue
        return catalog

    def public_job(self, job):
        labels = {'generate': '歌曲制作', 'produce': '视频预渲染 / 导出', 'preview_mix': '混音试听',
                  'lyrics': '歌词处理', 'align': '歌词对齐', 'singers': '演唱者分析',
                  'separate': '人声分离', 'stem': '音轨处理', 'harmony': '和声分析',
                  'export': '工程导出', 'import': '工程导入', 'workspace': '工程处理'}
        operation = labels.get(job.get('operation'), '主机任务')
        title = operation
        try:
            asset = self.studio.get('asset', job.get('source_asset_id') or job.get('asset_id'))
            if not asset.get('practice_recording_id'):
                title = asset['title']
        except KeyError:
            pass
        stages = {'queued': '等待主机处理', 'running': '正在主机处理', 'review': '等待主机复核',
                  'completed': '已完成', 'failed': '处理失败，请在主机查看详情', 'cancelled': '已取消'}
        return {**{k: job[k] for k in ('id', 'status', 'created_at')},
                'title': title, 'operation': operation, 'stage': stages.get(job['status'], '处理中')}

    def guest_jobs(self, token, client_id):
        self.guest(token, client_id)
        jobs = self.studio.records('job')
        active = [job for job in jobs if job['status'] in ('queued', 'running')]
        history = [job for job in jobs if job['status'] not in ('queued', 'running')][:20]
        return [self.public_job(job) for job in active + history]

    def prerender(self, token, client_id, value):
        value = GuestRender.model_validate(value)
        with self.studio.lock:
            session, _ = self.guest(token, client_id)
            identifier = value.asset_id
            if not any(asset['id'] == identifier and asset['kind'] == 'project' for asset in self.catalog()):
                raise ValueError('请选择曲库中可用的歌曲工程进行预渲染')
            project = self.studio.project(identifier)
            cache_id = hashlib.sha256((identifier + project['revision'] + str(project['source_fingerprint'])).encode()).hexdigest()
            renders = self.studio.records('party_render')
            previous = next((render for render in renders if render['id'] == cache_id), None)
            if previous:
                try:
                    job = self.studio.get('job', previous['job_id'])
                    if job['status'] in ('queued', 'running'):
                        return self.public_job(job)
                    if job['status'] == 'completed':
                        self.playable(job['asset_id'])
                        return self.public_job(job)
                except (KeyError, ValueError, OSError):
                    pass
            if time.time() - session.get('last_render_at', 0) < 5:
                raise ValueError('预渲染过于频繁，请稍后再试')
            active = 0
            for render in renders:
                try:
                    active += self.studio.get('job', render['job_id'])['status'] in ('queued', 'running')
                except KeyError:
                    pass
            if active >= 4:
                raise Conflict('主机已有多个预渲染任务，请等待完成')
            job = self.studio.produce(identifier, {'format': 'video', 'revision': project['revision'],
                'mix': {'key': 0, 'tempo': 1., 'quality': 'standard', 'gains': {'processed': 0.}},
                'burn_subtitles': False})
            self.studio.put('party_render', {'id': cache_id, 'job_id': job['id'], 'created_at': time.time()})
            session['last_render_at'] = time.time()
            self.studio.put('party_session', session)
            return self.public_job(job)

    def update_clock(self, value):
        value = PartyClock.model_validate(value).model_dump()
        with self.studio.lock:
            current = next((e for e in self.load()['entries'] if e['status'] == 'current'), None)
            if not current or current['id'] != value['entry_id']:
                raise Conflict('当前演唱已经变化')
            self.studio.put('party_clock', {'id': 'current', **value, 'updated_at': time.time()})
