"""All system changes mocked, including queue unload. No desktop interaction."""
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import http.client
import pytest
from backend import extreme_mode as xm
from backend.studio import Studio, make_server


@pytest.fixture
def fixture(monkeypatch):
    win = {(88, 7.0, 'Editor.exe'): {'windows': {10}, 'name': 'Editor.exe', 'rss': 1024}}
    monkeypatch.setattr(xm, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(xm, '_windows', lambda desktop: win)
    monkeypatch.setattr(xm, '_available', lambda: 100)
    monkeypatch.setattr(xm, 'time', SimpleNamespace(monotonic=lambda: 123, sleep=lambda _: None))
    for name in ['_close','_trim_self','_effect','_release','_trim_background']:
        monkeypatch.setattr(xm, name, Mock(return_value=True))
    monkeypatch.setattr(xm, '_background', lambda: {(18,3):'Widgets.exe'})
    monkeypatch.setattr(xm.services, 'candidates', lambda: {'WSearch':42})
    monkeypatch.setattr(xm.services, '_elevate', Mock(return_value={'WSearch'}))
    monkeypatch.setattr(xm.services, '_wait', lambda names,target:set())
    monkeypatch.setattr(xm.services, '_state', lambda name:'stopped')
    mode = xm.ExtremeMode(SimpleNamespace(job={},config=lambda:{}))
    preview = mode.preview()
    data = dict(confirm=True, ticket=preview['ticket'], apps=[preview['apps'][0]['id']],
                effects=True, cache=True, services=["WSearch"], background=True)
    return mode, win, data


def test_only_after_confirmation_and_once(fixture):
    mode, _, data = fixture
    for invalid in [{'confirm':1}, {'confirm':False}, {'ticket':'invalid'}, {'apps':['bad']}]:
        with pytest.raises(ValueError):
            mode.apply(dict(data, **invalid))
    xm._close.assert_not_called()
    xm.services._elevate.assert_not_called()
    assert mode.apply(data)['active']
    xm._close.assert_called_once_with(10,(88,7.0,'Editor.exe'))
    xm.services._elevate.assert_called_once_with({'WSearch':42},False)
    xm._trim_background.assert_called_once()
    with pytest.raises(ValueError):
        mode.apply(data)
    assert not mode.restore()['active']
    xm.services._elevate.assert_called_with({'WSearch':42},True)
    assert not mode.changed
    mode.restore()
    assert xm.services._elevate.call_count == 2


def test_new_windows_ignored(fixture):
    mode, win, data = fixture
    next(iter(win.values()))['windows'].add(11)
    assert mode.apply(data)['result']['skipped'] == ['Editor.exe']
    xm._close.assert_not_called()


def test_reused_pid_ignored(fixture):
    mode, win, data = fixture
    win[(88, 8.0, 'Editor.exe')] = win.popitem()[1]
    mode.apply(data)
    xm._close.assert_not_called()


def test_cancel_and_opt_out(fixture):
    mode, _, data = fixture
    mode.restore()
    with pytest.raises(ValueError):
        mode.apply(data)
    data.update(ticket=mode.preview()['ticket'], apps=[], services=[], cache=False, effects=False, background=False)
    mode.apply(data)
    for fn in (xm.services._elevate, xm._release, xm._trim_background, xm._close):
        fn.assert_not_called()
    assert not mode.changed


def test_busy_expired_and_restore_retry(fixture, monkeypatch):
    mode, _, data = fixture
    mode.studio.job['status']='running'
    with pytest.raises(RuntimeError):
        mode.apply(data)
    mode.studio.job.clear()
    xm.time.monotonic=lambda:250
    with pytest.raises(ValueError):
        mode.apply(data)
    mode.apply(dict(data, ticket=mode.preview()['ticket'], apps=[]))
    monkeypatch.setattr(xm.services, '_wait', lambda names,target:set(names))
    with pytest.raises(RuntimeError):
        mode.restore()
    assert mode.stopped and mode.status()['active']
    monkeypatch.setattr(xm.services, '_wait', lambda names,target:set())
    mode.restore()
    assert not mode.status()['active']


def test_protected():
    for app in ['explorer','msedgewebview2','comfyui','powershell','ForgeForm','python','chrome',
                'CodeX','ChatGPT','DeepSeek Harness']:
        assert not xm._eligible(app+'.exe','apps/'+app+'.exe',False)
    assert not xm._eligible('foo.exe','C:/Windows/System32/foo.exe',True)
    assert xm._eligible('editor.exe','apps/editor.exe',True)


def test_only_idle_model_queue(monkeypatch):
    from backend import resource_policy, idle_watchdog
    monkeypatch.setattr(resource_policy,'allow_shared_release',lambda:True)
    monkeypatch.setattr(resource_policy,'comfy_queue_idle',lambda p:p==8188)
    free=Mock(return_value=True)
    monkeypatch.setattr(idle_watchdog,'_free',free)
    xm._release({'comfyui_ports':{'image':8188,'media':8189}})
    free.assert_called_once_with(8188,timeout=3)


def test_rejects_anonymous_control(tmp_path):
    studio=Studio(tmp_path)
    server=make_server(studio,0)
    t=threading.Thread(target=server.serve_forever,daemon=True)
    t.start()
    try:
        for endpoint in ('preview','apply','restore','status'):
            c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            c.request('POST','/api/extreme/'+endpoint)
            assert c.getresponse().status==403
            c.close()
    finally:
        server.shutdown()
        server.server_close()


def test_studio_confirmation_cycle(tmp_path, fixture):
    import json
    studio = Studio(tmp_path)
    studio.extreme = fixture[0]
    server = make_server(studio, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def post(endpoint, body):
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            conn.request('POST','/api/extreme/'+endpoint,json.dumps(body),
                         headers={'X-Studio-Token':studio.token,'Content-Type':'application/json'})
            response = conn.getresponse()
            assert response.status == 200
            return json.loads(response.read())
        finally:
            conn.close()
    try:
        plan = post('preview', {})
        xm._close.assert_not_called()
        assert post('apply', {'ticket':plan['ticket'], 'confirm':True,
                              'apps':[plan['apps'][0]['id']], 'effects':True})['active']
        assert post('status', {})['result']['sent'] == ['Editor.exe']
        assert studio.status()['extreme_active']
        assert not post('restore', {})['active']
        assert not studio.status()['extreme_active']
        xm._close.assert_called_once()
    finally:
        server.shutdown()
        server.server_close()


def test_uac_cancel_precedes_every_change(fixture):
    mode, _, data = fixture
    xm.services._elevate.side_effect = RuntimeError('取消授权')
    with pytest.raises(RuntimeError, match='取消授权'):
        mode.apply(data)
    assert not mode.status()['active']
    for fn in [xm._close, xm._trim_background, xm._release, xm._trim_self]:
        fn.assert_not_called()
    assert not mode.changed


def test_unknown_or_stale_service_does_not_elevate(fixture, monkeypatch):
    mode, _, data = fixture
    for value in ('WSearch', ['not-in-plan'], [1], ['TrkWks'], [None]):
        with pytest.raises(ValueError):
            mode.apply(dict(data, services=value))
    monkeypatch.setattr(xm.services, 'candidates', lambda:{'WSearch':48})
    result = mode.apply(data)['result']
    assert result['unchanged']==['WSearch'] and not result['services']
    xm.services._elevate.assert_not_called()


def test_partial_service_acceptance_and_recovery(fixture,monkeypatch):
    svc = xm.services
    snapshot = {'WSearch':42,'SysMain':43,'TrkWks':44}
    monkeypatch.setattr(svc,'candidates',lambda:snapshot)
    svc._elevate.return_value = {'WSearch','TrkWks'}
    monkeypatch.setattr(svc,'_wait',lambda names,target:{'TrkWks'} if target=='stopped' else set())
    saved, pending = svc.pause(snapshot)
    assert saved=={'WSearch':42,'TrkWks':44} and pending==['TrkWks']
    monkeypatch.setattr(svc,'_state',lambda n:'running' if n=='TrkWks' else 'stopped')
    assert not svc.resume(saved)
    svc._elevate.assert_called_with({'WSearch':42},True)


def test_only_constant_service_names_and_integer_pids():
    for invalid in [{'WSearch;':42}, {'WSearch':'42'}, {'WSearch':True}, {'WSearch':0}, {}]:
        with pytest.raises(ValueError):
            xm.services._script(invalid,False)
    stop=xm.services._script({'WSearch':42},False)
    assert 'StopService()' in stop and 'StartService()' not in stop
    assert 'StartService()' in xm.services._script({'WSearch':42},True)
    assert 'ChangeStartMode' not in stop


@pytest.mark.parametrize('name,exe,desktop,cls,visible,expected', [
    ('ChatGPT.exe','C:/Program Files/WindowsApps/ChatGPT/app/ChatGPT.exe', True,'Chrome_WidgetWin_1',True,None),
    ('DeepSeek Harness.exe','D:/apps/DeepSeek Harness.exe',True,'Chrome_WidgetWin_1',True,None),
    ('QQ.exe','D:/QQ/QQ.exe',True,'Chrome_WidgetWin_1',False,'tray'),
    ('QQ.exe','D:/QQ/QQ.exe',True,'IME',False,None),
    ('explorer.exe','C:/Windows/explorer.exe',True,'CabinetWClass',True,'folder'),
    ('explorer.exe','C:/Windows/explorer.exe',True,'Shell_TrayWnd',True,None),
    ('CrossDesk.exe','D:/apps/CrossDesk.exe',True,'Window Class',True,None),
    ('msedge.exe','C:/apps/msedge.exe',False,'Chrome_WidgetWin_1',True,None),
    ('msedge.exe','C:/apps/msedge.exe',True,'Chrome_WidgetWin_1',True,'window'),
    ('SearchHost.exe','C:/Windows/SystemApps/SearchHost.exe',True,'Search',True,None),
])
def test_window_kinds(name,exe,desktop,cls,visible,expected):
    assert xm._window_kind(name,exe,desktop,cls,visible)==expected


@pytest.mark.parametrize('confirmed', [True, False, 1])
def test_tray_opt_in_only(fixture,monkeypatch,confirmed):
    mode, win, data=fixture
    win.clear()
    key=(321, 17.3,'QQ.exe')
    # Real tray apps often keep hidden HWNDs; they must not get SC_CLOSE
    # unless quit_tray is explicitly on.
    win[key]=dict(name='QQ.exe',rss=200,windows={501},kind='tray')
    plan=mode.preview()
    assert plan['apps'][0]['can_quit_tray']
    quit_fn=Mock(return_value=True)
    monkeypatch.setattr(xm,'_quit_tray',quit_fn)
    monkeypatch.setattr(xm,'_still_running',lambda k:False)
    result=mode.apply(dict(data, ticket=plan['ticket'],apps=[plan['apps'][0]['id']],quit_tray=confirmed))['result']
    if confirmed is True:
        quit_fn.assert_called_once()
        assert result['closed']==['QQ.exe']
    else:
        quit_fn.assert_not_called()
        assert result['skipped']==['QQ.exe']
    xm._close.assert_not_called()


def test_visible_tray_window_has_no_direct_quit_option(fixture):
    mode, win, data=fixture
    win.clear()
    win[(322, 18.1, 'QQ.exe')]=dict(name='QQ.exe',rss=200,windows={502},kind='window')
    plan=mode.preview()
    assert plan['apps'][0]['kind']=='window'
    assert plan['apps'][0]['can_quit_tray'] is False


def test_no_tray_exit_for_visible_reopened_or_unlisted():
    old={'windows':{1}}
    assert not xm._quit_tray((7,8,'QQ.exe'),old,{'kind':'window','windows':{1}})
    assert not xm._quit_tray((7,8,'QQ.exe'),old,{'kind':'tray','windows':{2}})
    assert not xm._quit_tray((7,8,'Editor.exe'),old,{'kind':'tray','windows':{1}})


def test_service_results_cover_every_allowlisted_service():
    svc=xm.services
    snapshot={name:10+i for i,name in enumerate(svc.CATALOG)}
    mask=sum(1<<i for i in range(len(snapshot)))
    assert mask & svc._RESULT_TAG == 0 and mask <= svc._RESULT_MASK
    script=svc._script(snapshot,False)
    assert all(f'b={1<<i}}}' in script for i in range(len(snapshot)))
    assert 'ChangeStartMode' not in script and 'StopService()' in script
