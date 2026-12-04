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
    ok, note = white_background.composite_white(str(image))
    assert not ok and "保留原图" in note
    assert image.read_bytes() == original


def test_manual_diagnostic_submission_is_not_in_user_interface():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    html = (root / 'ui' / 'studio.html').read_text(encoding='utf-8')
    js = (root / 'ui' / 'studio.js').read_text(encoding='utf-8')
    assert 'diagnostic-send' not in html
    assert 'diagnosticRefresh' not in js
    assert 'version-check' in html
