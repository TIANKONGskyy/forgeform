from backend import model_command, project_manager as pm, gallery
def test_z_image_short_alias():
    rows=[dict(kind="image",key="z_image",name="Z-Image Turbo 6B · local",installed=True)]
    assert model_command.resolve("切换到 Z-Image Turbo",rows)["key"]=="z_image"
def test_candidate_extension(tmp_path):
    from pathlib import Path
    from PIL import Image
    from io import BytesIO
    buf=BytesIO()
    Image.new("RGB",(8,8)).save(buf,"PNG")
    p=Path(pm.save_candidate_image(tmp_path,buf.getvalue(),1))
    assert p.suffix==".png" and Image.open(p).format=="PNG"
    assert gallery._size(p).endswith(" B")
def test_count_roundtrip(tmp_path,monkeypatch):
    monkeypatch.setattr(pm,"PROJECTS_DIR",tmp_path)
    st=pm.create_project()
    st["preview_candidates"]=6
    pm.save_project(st)
    assert pm.load_project(st["folder"])["preview_candidates"]==6
