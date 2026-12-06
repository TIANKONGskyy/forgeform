"""Per-session, short-lived mapping from visible gallery cards to opaque IDs."""
from __future__ import annotations
import threading
import time
import uuid

_LOCK = threading.RLock()
_ASSETS = {}
_TTL = 20.0


def set_visible_assets(session_id, project_id, entries):
    """Trusted UI adapter supplies entries intersected with actual gallery value."""
    if not session_id or project_id is None or not isinstance(entries, list):
        raise ValueError('无效的界面作品列表')
    from .dispatch import ui_snapshot
    snap = ui_snapshot(session_id, project_id)
    if 'library' not in snap.get('open_menus', []) or 'asset_gallery' not in snap.get('elem_ids', []):
        entries = []
    with _LOCK:
        now = time.time()
        for key in list(_ASSETS):
            if now - _ASSETS[key]['ts'] > _TTL:
                _ASSETS.pop(key, None)
        old = _ASSETS.get(session_id, {})
        previous = {(x['index'], x['path']): x['option_id'] for x in old.get('items', [])} if old.get('project_id') == project_id else {}
        items, seen = [], set()
        for entry in entries[:100]:
            if not isinstance(entry, dict):
                continue
            index, path = entry.get('index'), entry.get('path')
            if type(index) is not int or index < 0 or not isinstance(path, str) or not path or index in seen:
                continue
            seen.add(index)
            items.append({'option_id': previous.get((index, path)) or uuid.uuid4().hex,
                          'index': index, 'path': path,
                          'label': str(entry.get('label') or '图片')[:160]})
        _ASSETS[session_id] = {'project_id': project_id, 'ts': now, 'items': items}


def visible_assets(session_id, project_id):
    from .dispatch import ui_snapshot
    snap = ui_snapshot(session_id, project_id)
    if 'library' not in snap.get('open_menus', []) or 'asset_gallery' not in snap.get('elem_ids', []):
        return []
    with _LOCK:
        data = _ASSETS.get(session_id) or {}
        if data.get('project_id') != project_id or time.time() - data.get('ts', 0) > _TTL:
            return []
        return [{k: item[k] for k in ('option_id', 'index', 'label')} for item in data['items']]


def resolve_visible_asset(session_id, project_id, option_id, current_entries):
    """UI-only: return index/path only if it still matches the current Gallery."""
    if option_id not in {x['option_id'] for x in visible_assets(session_id, project_id)}:
        return None
    with _LOCK:
        data = _ASSETS.get(session_id) or {}
        if data.get('project_id') != project_id or time.time() - data.get('ts', 0) > _TTL:
            return None
        item = next((x for x in data.get('items', []) if x['option_id'] == option_id), None)
        if not item:
            return None
        matches = [x for x in current_entries if isinstance(x, dict)
                   and x.get('index') == item['index'] and x.get('path') == item['path']]
        return {'index': item['index'], 'path': item['path']} if matches else None
