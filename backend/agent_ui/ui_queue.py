"""Bounded in-process UI commands. Only the matching live UI can claim/ack."""
from __future__ import annotations

import threading
import time
import uuid

_LOCK = threading.RLock()
_COMMANDS = {}
_MAX = 128
_LEASE = 60.0


def _record(command):
    """Publish observed lifecycle states without treating a claim as success."""
    try:
        from . import events
        from .dispatch import _log
        phase = command['status']
        events.publish('action', phase=phase, actor=command['actor'], region='settings',
                       action=command['action'], elem='quality_radio', label='设置画质',
                       session_id=command['session_id'], project_id=command['project_id'],
                       command_id=command['id'], ok=phase == 'completed')
        if phase in ('completed', 'failed'):
            _log({'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'actor': command['actor'],
                  'region': 'settings', 'action': command['action'], 'command_id': command['id'],
                  'project': command['project_id'], 'result': 'ok' if phase == 'completed' else 'error',
                  'args': dict(command['args']), 'error': command['detail']})
    except Exception:
        pass


def _expire(now):
    for command in _COMMANDS.values():
        if command['status'] in ('queued', 'claimed') and now - command['updated'] > _LEASE:
            command.update(status='failed', detail='界面未及时确认', updated=now)
            _record(command)


def enqueue(session_id, project_id, action, args, *, expected_quality=None, actor='agent'):
    if not session_id or project_id is None or action != 'settings.set_quality':
        raise ValueError('不支持该界面命令')
    quality = args.get('quality')
    if quality not in ('快速', '标准', '高质量', '极致'):
        raise ValueError('画质选项无效')
    with _LOCK:
        now = time.time()
        _expire(now)
        if len(_COMMANDS) >= _MAX:
            finished = sorted((c for c in _COMMANDS.values() if c['status'] in ('completed', 'failed')),
                              key=lambda c: c['updated'])
            for c in finished:
                if len(_COMMANDS) < _MAX:
                    break
                _COMMANDS.pop(c['id'], None)
        if len(_COMMANDS) >= _MAX:
            raise OverflowError('界面命令队列已满')
        command = {'id': uuid.uuid4().hex, 'session_id': session_id, 'project_id': project_id,
                   'action': action, 'args': {'quality': quality}, 'actor': actor,
                   'expected_quality': expected_quality, 'status': 'queued',
                   'detail': '', 'created': now, 'updated': now}
        _COMMANDS[command['id']] = command
        return dict(command)


def claim(session_id, project_id):
    with _LOCK:
        now = time.time()
        _expire(now)
        for command in _COMMANDS.values():
            if (command['status'] == 'queued' and command['session_id'] == session_id
                    and command['project_id'] == project_id):
                command.update(status='claimed', updated=now)
                _record(command)
                return dict(command)
    return None


def complete(command_id, session_id, project_id, *, success, detail=''):
    with _LOCK:
        now = time.time()
        _expire(now)
        command = _COMMANDS.get(command_id)
        if (not command or command['status'] != 'claimed' or command['session_id'] != session_id
                or command['project_id'] != project_id):
            return None
        command.update(status='completed' if success else 'failed',
                       detail=str(detail or '')[:240], updated=now)
        _record(command)
        return dict(command)


def status(command_id):
    with _LOCK:
        _expire(time.time())
        command = _COMMANDS.get(command_id)
        return dict(command) if command else None
