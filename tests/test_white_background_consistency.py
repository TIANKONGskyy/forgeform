from backend.describer import _ensure_clean_background, _clean_image_prompt


def test_white_background_not_confused_with_isolation_or_dark_background():
    result = _ensure_clean_background("a red mug, isolated on a dark background")
    assert "red mug" in result and "pure white background" in result
    assert "dark background" not in result
    assert _ensure_clean_background(result) == result


def test_white_background_survives_prompt_length_limit():
    result = _clean_image_prompt("a detailed toy robot, " + "metal details, " * 100)
    assert len(result) <= 900
    assert result.endswith("isolated on a pure white background, evenly lit, shadowless lighting")


def test_clip_budget_keeps_white_background_in_window():
    """CLIP 77 token：长提示词不能把白底挤到窗口外（笔记本 #122）。"""
    result = _clean_image_prompt("a detailed robot arm, " + "cylindrical link, " * 40)
    words = result.split()
    assert len(words) <= 60
    white_at = len(result[:result.lower().find("pure white")].split())
    assert 0 < white_at < 60


def test_three_quarter_view_is_added_for_3d_reference():
    result = _clean_image_prompt("a gear with six teeth")
    assert result.startswith("three-quarter view from slightly above")
    # 已经写了视角就不重复加
    assert _clean_image_prompt("three-quarter view of a gear").count("three-quarter") == 1


def test_cloud_generation_gets_same_white_background(monkeypatch):
    from backend.pipeline import Pipeline
    pipe = object.__new__(Pipeline)
    pipe.config = {"models": {"image": {"cloud": {"cloud": True}}}}
    seen = []
    monkeypatch.setattr(pipe, "_generate_images_cloud", lambda prompt, *args: seen.append(prompt) or [])
    assert pipe.generate_images("a red mug, isolated on a dark background", model_key="cloud") == []
    assert "pure white background" in seen[0]
    assert "dark background" not in seen[0]


def test_transparent_image_composites_to_white_and_keeps_original(tmp_path):
    from PIL import Image
    from backend.white_background import composite_white
    path = tmp_path / "image.png"
    img = Image.new("RGBA", (100, 100), (20, 30, 40, 0))
    for x in range(25, 75):
        for y in range(25, 75):
            img.putpixel((x, y), (180, 30, 30, 255))
    img.save(path)
    ok, note = composite_white(str(path))
    assert ok and "原图已保留" in note
    with Image.open(path) as output:
        assert output.convert("RGB").getpixel((0, 0)) == (255, 255, 255)
        assert output.convert("RGB").getpixel((50, 50)) == (180, 30, 30)
    assert (tmp_path / "image_original.png").is_file()


def test_uncertain_segmentation_preserves_original(tmp_path, monkeypatch):
    from PIL import Image
    from backend import white_background
    image = tmp_path / "image.png"
    Image.new("RGB", (40, 40), (10, 20, 30)).save(image)
    original = image.read_bytes()
    monkeypatch.setenv("U2NET_HOME", str(tmp_path))
    monkeypatch.setattr(white_background, '_prepare_model_in_background', lambda: None)
    ok, note = white_background.composite_white(str(image))
    assert not ok and "保留原图" in note
    assert image.read_bytes() == original


def test_foreground_clipped_at_edge_keeps_original(tmp_path):
    from PIL import Image, ImageDraw
    from backend.white_background import composite_white
    path = tmp_path / 'clipped.png'
    img = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle((0, 35, 75, 65), fill=(200, 40, 30, 255))
    img.save(path)
    before = path.read_bytes()
    ok, note = composite_white(str(path))
    assert not ok and '边缘' in note
    assert path.read_bytes() == before


def test_detached_foreground_fragment_preserves_original(tmp_path):
    from PIL import Image, ImageDraw
    from backend.white_background import composite_white
    path = tmp_path / 'detached.png'
    img = Image.new('RGBA', (200, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((70, 40, 140, 160), fill=(20, 50, 200, 255))
    draw.rectangle((20, 120, 55, 130), fill=(20, 50, 200, 255))
    img.save(path)
    before = path.read_bytes()
    ok, note = composite_white(str(path))
    assert not ok and '分离' in note
    assert path.read_bytes() == before


def test_tiny_segmentation_speck_does_not_force_fallback(tmp_path):
    from PIL import Image, ImageDraw
    from backend.white_background import composite_white
    path = tmp_path / 'speck.png'
    img = Image.new('RGBA', (200, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((70, 40, 140, 160), fill=(20, 50, 200, 255))
    draw.point((20, 120), fill=(20, 50, 200, 255))
    img.save(path)
    ok, _ = composite_white(str(path))
    assert ok


def test_cpu_segmentation_prefers_installed_small_model(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from backend import preprocess
    (tmp_path / 'u2netp.onnx').touch()
    monkeypatch.setenv('U2NET_HOME', str(tmp_path))
    monkeypatch.setattr(preprocess, '_SESSION', None)
    seen = []
    monkeypatch.setitem(sys.modules, 'rembg', SimpleNamespace(new_session=lambda name, **kw: seen.append((name, kw)) or object()))
    preprocess._session()
    assert seen == [('u2netp', {'providers': ['CPUExecutionProvider']})]


def test_small_model_install_rejects_bad_existing_file(tmp_path):
    import pytest
    from tools.fetch_foreground import install
    existing = tmp_path / 'u2netp.onnx'
    existing.write_bytes(b'not a model')
    with pytest.raises(RuntimeError, match='校验失败'):
        install(tmp_path)
    assert existing.read_bytes() == b'not a model'


def test_manual_diagnostic_submission_is_not_in_user_interface():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    html = (root / 'ui' / 'studio.html').read_text(encoding='utf-8')
    js = (root / 'ui' / 'studio.js').read_text(encoding='utf-8')
    assert 'diagnostic-send' not in html
    assert 'diagnosticRefresh' not in js
    assert 'version-check' in html
