def test_skin_retains_embedded_texture(tmp_path):
    import numpy as np
    import trimesh
    from PIL import Image
    from pygltflib import GLTF2
    from tools.skeleton_skin import build
    mesh=trimesh.creation.box()
    mesh.visual=trimesh.visual.TextureVisuals(uv=np.zeros((len(mesh.vertices),2)),image=Image.new('RGB',(16,16),'red'))
    source=tmp_path/'source.glb'
    mesh.export(source)
    target=tmp_path/'skinned.glb'
    result=build(source,target,template='humanoid',max_faces=0,wave=True)
    gltf=GLTF2().load(str(target))
    assert result['textured'] and gltf.skins and gltf.animations
    assert gltf.meshes[0].primitives[0].attributes.TEXCOORD_0 is not None
    view=gltf.bufferViews[gltf.images[0].bufferView]
    assert gltf.binary_blob()[view.byteOffset:view.byteOffset+8]==b'\x89PNG\r\n\x1a\n'
    for acc in gltf.accessors:
        assert 0<=acc.bufferView<len(gltf.bufferViews)
        v = gltf.bufferViews[acc.bufferView]
        assert v.byteOffset + v.byteLength <= len(gltf.binary_blob())
    sampler = gltf.animations[0].samplers[0]
    v = gltf.bufferViews[gltf.accessors[sampler.input].bufferView]
    assert np.frombuffer(gltf.binary_blob(), '<f4', 3, v.byteOffset).tolist() == [0, .5, 1]
