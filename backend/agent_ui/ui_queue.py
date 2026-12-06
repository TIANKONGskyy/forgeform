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
        region = ('settings' if command['action'] == 'settings.set_quality' else
                  'chat' if command['action'] == 'chat.new' else 'library')
        elem = {'settings.set_quality': 'quality_radio', 'menu.open': 'asset_drawer',
                'library.select': 'asset_gallery', 'chat.new': 'new_project_top'}[command['action']]
        label = {'settings.set_quality': '设置画质', 'menu.open': '展开作品库',
                 'library.select': '选择图片', 'chat.new': '新建对话'}[command['action']]
        event_project = (command.get('result_project') if command['action'] == 'chat.new'
                         and phase == 'completed' else None) or command['project_id']
        events.publish('action', phase=phase, actor=command['actor'], region=region,
                       action=command['action'], elem=elem, label=label,
                       session_id=command['session_id'], project_id=event_project,
                       command_id=command['id'], ok=phase == 'completed')
        if phase in ('completed', 'failed'):
            _log({'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'actor': command['actor'],
                  'region': region, 'action': command['action'], 'command_id': command['id'],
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
    if not session_id or project_id is None or action not in ('settings.set_quality', 'menu.open', 'library.select', 'chat.new'):
        raise ValueError('不支持该界面命令')
    if action == 'settings.set_quality':
        quality = args.get('quality')
        if quality not in ('快速', '标准', '高质量', '极致'):
            raise ValueError('画质选项无效')
        clean_args = {'quality': quality}
    elif action == 'menu.open':
        if args.get('region') != 'library':
            raise ValueError('菜单尚未接入')
        clean_args = {'region': 'library'}
    elif action == 'library.select':
        option_id = args.get('option_id')
        if not isinstance(option_id, str) or len(option_id) != 32 or any(c not in '0123456789abcdef' for c in option_id):
            raise ValueError('无效的作品选项')
        clean_args = {'option_id': option_id}
    else:
        clean_args = {}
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
                   'action': action, 'args': clean_args, 'actor': actor,
                   'expected_quality': expected_quality, 'status': 'queued',
                   'detail': '', 'created': now, 'updated': now}
        _COMMANDS[command['id']] = command
        return dict(command)


def claim(session_id, project_id):
    with _LOCK:
        now = time.time()
        _expire(now)
        if any(c['status'] == 'claimed' and c['session_id'] == session_id
               for c in _COMMANDS.values()):
            return None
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
        if command['action'] == 'chat.new' and success:
            return None  # New projects require a confirmed transition, not an old-view ack.
        command.update(status='completed' if success else 'failed',
                       detail=str(detail or '')[:240], updated=now)
        _record(command)
        return dict(command)


def status(command_id):
    with _LOCK:
        _expire(time.time())
        command = _COMMANDS.get(command_id)
        return dict(command) if command else None


def bind_result_project(command_id, session_id, old_project, new_project):
    """Trusted UI callback records the successful new-project transition."""
    if not new_project or new_project == old_project:
        return None
    with _LOCK:
        now = time.time()
        _expire(now)
        command = _COMMANDS.get(command_id)
        if (not command or command['status'] != 'claimed' or command['action'] != 'chat.new'
                or command['session_id'] != session_id or command['project_id'] != old_project
                or command.get('result_project')):
            return None
        command['result_project'] = new_project
        return dict(command)


def complete_transition(command_id, session_id, current_project, *, success, detail=''):
    """Acknowledge the new-project UI, without accepting a different session."""
    with _LOCK:
        now = time.time()
        _expire(now)
        command = _COMMANDS.get(command_id)
        if (not command or command['status'] != 'claimed' or command['action'] != 'chat.new'
                or command['session_id'] != session_id or not command.get('result_project')
                or command['result_project'] != current_project):
            return None
        command.update(status='completed' if success else 'failed',
                       detail=str(detail or '')[:240], updated=now)
        _record(command)
        return dict(command)
