"""Exact, CPU-only dimensions for simple objects. Never interpret input as code."""
import math
from pathlib import Path
import re
import unicodedata

_NUMBER = r'[0-9]{1,4}(?:\.[0-9]{1,3})?'
_UNIT = r'(?:mm|毫米|cm|厘米)'
_COMMAND = re.compile(
    rf'(?:尺寸建模|精确建模)[:：,，]?(?:请|帮我)?(?:做|生成|建|创建)?(?:一个|个)?'
    rf'(收纳盒|长方体|圆柱体|圆柱|圆筒|球体|圆锥)[:：,，]?(?:直径)?'
    rf'({_NUMBER})(?:[x×*]({_NUMBER}))?(?:[x×*]({_NUMBER}))?({_UNIT})'
    rf'(?:[,，;；]?壁厚({_NUMBER})({_UNIT}))?(.*)', re.I)
HELP = ('请写明尺寸和单位，例如「尺寸建模 收纳盒 100×70×35mm 壁厚 2mm」'
        '「尺寸建模：球体，直径 40mm」「尺寸建模 圆柱 40×60mm」。'
        '圆柱、圆筒和圆锥按直径 × 高度输入；目前不支持带盖等附加结构。')


def parse(text):
    raw = ''.join(unicodedata.normalize('NFKC', text or '').split())
    if not raw.startswith(('尺寸建模', '精确建模')):
        return None
    match = _COMMAND.fullmatch(raw)
    if not match:
        raise ValueError(HELP)
    name, a, b, c, unit, wall, wu, tail = match.groups()
    tail = (tail or '').strip('。！!，,；; ')
    if tail:
        raise ValueError('目前只支持基础形体与尺寸/壁厚；不支持附加结构：' + tail[:30])
    def mm(value, u):
        return round(float(value)*(10 if u.lower() in ('cm','厘米') else 1), 4)
    dims = tuple(mm(x,unit) for x in (a,b,c) if x)
    if len(dims) != (3 if name in ('长方体','收纳盒') else 1 if name=='球体' else 2):
        raise ValueError(HELP)
    if not all(0.5 <= x <= 1000 for x in dims):
        raise ValueError('每个尺寸应在 0.5 到 1000 毫米之间。')
    if name in ('收纳盒','圆筒'):
        if not wall:
            raise ValueError('请指定壁厚。收纳盒底厚与壁厚相同，圆筒两端贯通。')
        t = mm(wall, wu)
        if t < 0.2 or t*2 >= min(dims[:-1]) or (name=='收纳盒' and t>=dims[-1]):
            raise ValueError('壁厚须至少 0.2 毫米，并为内部留出空间。请检查外尺寸。')
    else:
        if wall:
            raise ValueError('实心模型不需要壁厚。空心模型请用收纳盒或圆筒。')
        t = 0
    return name, dims, t


def build(spec):
    import trimesh
    name, dims, t = spec
    h = dims[-1]
    if name == '收纳盒':
        x,y = dims[0]/2,dims[1]/2
        def ring(a,b,z):
            return [(-a,-b,z),(a,-b,z),(a,b,z),(-a,b,z)]
        vertices = ring(x,y,0)+ring(x,y,h)+ring(x-t,y-t,h)+ring(x-t,y-t,t)
        faces=[(0,2,1),(0,3,2),(12,13,14),(12,14,15)]
        for base in (0,4,8):
            for i in range(4):
                a,b=base+i,base+(i+1)%4
                faces.extend([(a,b,b+4),(a,b+4,a+4)])
        mesh=trimesh.Trimesh(vertices,faces)
    else:
        if name == '长方体':
            mesh=trimesh.creation.box(extents=dims)
        elif name == '圆筒':
            mesh=trimesh.creation.annulus(r_min=dims[0]/2-t,r_max=dims[0]/2,height=h,sections=128)
        elif name == '球体':
            mesh=trimesh.creation.icosphere(subdivisions=5,radius=dims[0]/2)
        elif name == '圆锥':
            mesh=trimesh.creation.cone(radius=dims[0]/2,height=h,sections=128)
        else:
            mesh=trimesh.creation.cylinder(radius=dims[0]/2,height=h,sections=128)
        mesh.apply_translation([0,0,-mesh.bounds[0,2]])
    if not mesh.is_volume or mesh.body_count != 1:
        raise ValueError('几何检查未通过，请调整尺寸。')
    return mesh


def execute(manager, text):
    try:
        spec = parse(text)
    except ValueError as exc:
        return {'reply':str(exc),'project':manager.current_project,'dimension_error':True}
    if spec is None:
        return None
    from . import project_manager as pm
    from .render3d import render_mesh_preview
    mesh = build(spec)
    name, dims, wall = spec
    # Mesh is Z-up in mm for printing. glTF is Y-up in metres.
    scene = mesh.copy()
    scene.apply_scale(.001)
    from trimesh.transformations import rotation_matrix
    scene.apply_transform(rotation_matrix(-math.pi/2,[1,0,0]))
    scene.visual.face_colors = [93,190,176,255]
    glb, stl = scene.export(file_type='glb'), mesh.export(file_type='stl')
    project = pm.create_project()
    folder=Path(project['path'])
    g=pm.save_glb(folder,glb)
    s=pm.save_stl(folder,stl)
    try:
        image=render_mesh_preview(s, str(folder/'preview.png'), px=360)
    except Exception:
        image=''
    project.update(mode='Agent',phase='stl',user_prompt=text,base_prompt=text,glb_path=g,
                   dimension_spec={'shape':name,'dimensions_mm':list(dims),'wall_mm':wall},
                   stl_path=s,stl_size=max(dims),pending_rotate=True)
    sizes=' × '.join(f'{d:g}' for d in dims)
    label='直径' if len(dims)==1 else '直径 × 高度' if len(dims)==2 else '长 × 宽 × 高'
    detail = f'壁厚 {wall:g} mm。' if wall else ''
    reply=f'已在本机生成{name}，{label}为 {sizes} mm。{detail}模型单连通、水密，已导出 GLB 和 STL。'
    manager._append_conversation(project,'user',text)
    manager._append_conversation(project,'assistant','',reply,images=[image] if image else [])
    pm.save_project(project)
    manager.current_project=project
    return dict(project=project,glb=g,stl_path=s,reply=reply,preview=image)
