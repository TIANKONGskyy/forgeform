from backend.capability_router import route


def test_new_subject_does_not_change_previous_model(tmp_path):
    mesh = tmp_path / 'existing.glb'
    mesh.write_bytes(b'glTF')
    state = {'glb_path': str(mesh)}
    assert route('生成一个有骨骼的机器人', state) is None
    assert route('做一个带贴图的角色', state) is None
    assert route('给当前模型生成贴图', state)['action'] == 'paint'
    assert route('做个走路动画', state)['action'] == 'motion'
