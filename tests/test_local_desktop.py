from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from backend.dimension_model import parse, build
from backend.backends.direct import _compact_image_settings, _experimental_weights_ready
from backend.plugins.spec import resolve


@pytest.mark.parametrize('command, size, volume', [
    ('收纳盒100×70×35mm 壁厚2mm',(100,70,35),35912),
    ('长方体1*2*3厘米',(10,20,30),6000),
    ('圆柱40x6mm',(40,40,6),7539.82),
    ('圆筒4×6cm 壁厚2毫米',(40,40,60),14325.66),
    ('球体 直径４０ｍｍ',(40,40,40),33510.32),
    ('圆锥 ４０Ｘ６０mm',(40,40,60),25132.74)
])
def test_dimension_model(command,size,volume):
    m=build(parse('尺寸建模 '+command))
    assert m.is_volume and m.is_watertight and m.body_count==1
    assert tuple(m.extents)==pytest.approx(size)
    assert m.bounds[0][2]==pytest.approx(0)
    assert m.volume==pytest.approx(volume,rel=.001)


@pytest.mark.parametrize('body',['收纳盒20x20x3mm 壁厚4mm','圆筒20x10mm 壁厚10mm','长方体1x2x3','圆柱2x4x5mm','圆柱-1x5mm','圆筒2×3mm','圆柱1001x2mm','球体40x50mm','圆锥40mm','球体40mm 壁厚2mm'])
def test_invalid(body):
    with pytest.raises(ValueError):
        parse('尺寸建模 '+body)
    assert parse('我想要'+body) is None


def test_dimension_flexible_punctuation():
    assert parse('尺寸建模：球体，直径 40 mm。')==('球体',(40.0,),0)
    assert parse('尺寸建模 收纳盒，100×70×35mm，壁厚2mm')==('收纳盒',(100.0,70.0,35.0),2.0)
    assert parse('精确建模：圆柱，40×60mm')==('圆柱',(40.0,60.0),0)
    with pytest.raises(ValueError, match='附加结构'):
        parse('尺寸建模 收纳盒 100×70×35mm 壁厚2mm 带盖子')


def test_agent_round_trip(tmp_path,monkeypatch):
    import trimesh
    from backend import project_manager as pm, agent
    from backend.conversation import ConversationManager
    monkeypatch.setattr(pm,'PROJECTS_DIR',tmp_path)
    previous=pm.create_project()
    manager=ConversationManager(project=previous)
    text='尺寸建模 收纳盒 100×70×35mm 壁厚 2mm'
    with patch.object(agent,'plan_stream',side_effect=AssertionError('LLM must not run')):
        out=next(manager.handle_agent_turn_stream(text))['result']
    st=pm.load_project(out['project']['folder'])
    assert previous['folder']!=st['folder'] and st['phase']=='stl'
    assert Path(st['glb_path']).is_file()
    assert Path(st['stl_path']).is_file()
    assert trimesh.load(st['stl_path']).is_volume
    assert tuple(trimesh.load(st['glb_path']).extents)==pytest.approx((.1,.035,.07))
    assert st['conversation'][0]['content']==text
    assert '水密' in st['conversation'][-1]['ai_reply']
    assert st['dimension_spec']=={'shape':'收纳盒','dimensions_mm':[100,70,35],'wall_mm':2}
    from ui.sidebar import build_sidebar
    from ui.workflow_rail import render
    sidebar=build_sidebar(st)
    assert '尺寸建模 · CPU' in sidebar and '100.0 × 70.0 × 35.0 mm' in sidebar
    assert '尺寸建模流程' in render(st)
    assert '生成备选图' not in render(st)


def test_image_preset_isolation():
    for k in ['tiny_sd','sd_turbo']:
        assert resolve('image',k).pipeline=='StableDiffusionPipeline'
    params=dict(width=1024,height=768,steps=25)
    assert _compact_image_settings('tiny_sd',params,{} )==(25,512,384,None)
    assert _compact_image_settings('sd_turbo',params,{})==(1,512,512,0.)
    assert _compact_image_settings('sd_turbo',dict(params,reference_image='img'),{})[0]==2
    assert _compact_image_settings('other',params,{})==(25,1024,768,None)


def test_studio_reuses_only_matching_workspaces(tmp_path):
    import json
    from io import BytesIO
    from backend.studio import Studio
    st=Studio(tmp_path)
    st.attached_workspace=True
    for root,tag,expected in [(tmp_path,'forge-local-1',True),(tmp_path,None,True),(tmp_path,'old',False),(tmp_path/'other','forge-local-1',False)]:
        payload=dict(root=str(root),kind='app')
        if tag is not None: payload['workspace_ui']=tag
        data=json.dumps(payload).encode()
        with patch('urllib.request.urlopen',return_value=BytesIO(data)):
            assert st.workspace_ready() is expected
        assert st.app is None


def test_offline_brand_assets():
    from ui.brand import brand_head
    head=brand_head()
    assert 'ff-stack' in head and 'prefers-reduced-motion' in head and 'ffFeedback' in head
    assert 'https://' not in head


def test_experimental_presets_need_local_weights(monkeypatch):
    assert _experimental_weights_ready('sd15', 'some/repo') is True
    monkeypatch.setattr('huggingface_hub.snapshot_download',
                        lambda *a, **k: (_ for _ in ()).throw(OSError('not cached')))
    assert _experimental_weights_ready('tiny_sd', 'segmind/tiny-sd') is False
    assert _experimental_weights_ready('sd_turbo', 'stabilityai/sd-turbo') is False


def test_launch_waits_for_another_studio_instead_of_spawning_twice(tmp_path, monkeypatch):
    from backend import studio as sm
    st=sm.Studio(tmp_path)
    st.attached_workspace=True
    ready=iter([False,False,True])
    monkeypatch.setattr(st,'workspace_ready',lambda: next(ready))
    monkeypatch.setattr(st,'_launch_now',lambda: (_ for _ in ()).throw(AssertionError('must not spawn')))
    monkeypatch.setattr(sm,'_installation_lock',
                        lambda root: (_ for _ in ()).throw(RuntimeError('另一窗口正在安装或修改配置，请等待完成后重试')))
    monkeypatch.setattr(sm.time,'sleep',lambda _s: None)
    monkeypatch.setattr(st,'log',lambda _s: None)
    assert st.launch() is None


def test_non_desktop_studio_reuses_running_workspace(tmp_path, monkeypatch):
    import io, json
    from backend import studio as sm, ports
    monkeypatch.setattr(ports,'who_is',lambda port: {'busy': True, 'ours': True, 'hint': 'app'})
    monkeypatch.setattr(sm.urllib.request,'urlopen',
                        lambda *a, **k: io.BytesIO(json.dumps({'kind':'app','root':str(tmp_path),'workspace_ui':'forge-local-1'}).encode()))
    st=sm.Studio(tmp_path)
    st.app_port=7860
    assert st.workspace_ready() is True
    called=[]
    monkeypatch.setattr(st,'_launch_now',lambda: called.append(1))
    st.launch()
    assert called==[]
