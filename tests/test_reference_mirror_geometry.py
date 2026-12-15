"""Regression coverage for false waterlines on real object silhouettes."""
import numpy as np
import pytest
from PIL import Image, ImageDraw

from backend.preprocess import _fade_mirror, _tight_crop
from backend.reference_qc import check_reference


def _subject(name):
    image = Image.new("RGBA", (300, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    paint = (72, 91, 130, 255)
    if name == "mushroom":
        draw.ellipse((43, 30, 257, 169), fill=paint)
        draw.polygon([(94, 137), (206, 137), (182, 215), (192, 285),
                      (108, 285), (118, 215)], fill=paint)
    elif name == "cup":
        draw.ellipse((176, 95, 272, 230), outline=paint, width=19)
        draw.polygon([(53, 70), (213, 70), (191, 276), (80, 276)], fill=paint)
    elif name == "stand":
        draw.rounded_rectangle((34, 40, 265, 175), 25, fill=paint)
        draw.rectangle((130, 170, 170, 258), fill=paint)
        draw.rounded_rectangle((73, 251, 227, 277), 10, fill=paint)
    elif name == "person":
        draw.ellipse((101, 30, 199, 128), fill=paint)
        draw.rounded_rectangle((78, 118, 222, 218), 29, fill=paint)
        for x in (89, 167):
            draw.rounded_rectangle((x, 191, x + 42, 288), 16, fill=paint)
    elif name == "sphere":
        draw.ellipse((38, 48, 262, 272), fill=paint)
    return image


@pytest.mark.parametrize("name", ["mushroom", "cup", "stand", "person", "sphere", "empty"])
def test_object_is_not_its_own_reflection(name, tmp_path):
    image = _subject(name)
    original = image.tobytes()
    out, hit = _fade_mirror(image)
    assert not hit and out.tobytes() == original
    assert _tight_crop(out).size == _tight_crop(image).size
    for mode in ("RGBA", "RGB"):
        path = tmp_path / f"{name}-{mode}.png"
        if mode == "RGB":
            image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image).convert(mode)
        image.save(path)
        report = check_reference(str(path))
        assert not report["metrics"]["waterline"]
        assert not any("倒影" in item for item in report["issues"])


@pytest.mark.parametrize("gap,opacity", [(0, 112), (8, 255)])
def test_floor_reflection_removed_but_original_untouched(tmp_path, gap, opacity):
    img = Image.new("RGBA", (300, 340))
    draw = ImageDraw.Draw(img)
    draw.polygon([(49, 40), (251, 40), (214, 108), (173, 162),
                  (127, 162), (86, 108)], fill="#405080")
    upper = img.crop((0, 0, 300, 163))
    lower = upper.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    lower.putalpha(lower.getchannel("A").point(lambda x: x * opacity // 255))
    img.paste(lower, (0, 163 + gap))
    out, info = _fade_mirror(img)
    assert info and abs(info["axis"] - (163 + gap // 2)) <= 1
    np.testing.assert_array_equal(np.asarray(img)[:163], np.asarray(out)[:163])
    assert np.asarray(out)[170:, :, 3].max() == 0
    for mode in ("RGBA", "RGB"):
        path = tmp_path / f"mirror-{mode}.png"
        if mode == "RGB":
            img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img).convert(mode)
        img.save(path)
        assert check_reference(str(path))["metrics"]["waterline"]


def test_displaced_similar_shape_is_another_object():
    img = Image.new("RGBA", (400, 340))
    draw = ImageDraw.Draw(img)
    draw.polygon([(20, 24), (160, 24), (90, 160)], fill="red")
    img.paste(img.crop((0, 0, 200, 170)).transpose(Image.Transpose.FLIP_TOP_BOTTOM), (200, 170))
    assert _fade_mirror(img)[1] is None


def test_partial_white_background_segmentation_retains_stem(tmp_path, monkeypatch):
    from backend import preprocess
    source = Image.new("RGB", (240, 280), "white")
    mask = Image.new("RGBA", source.size)
    draw = ImageDraw.Draw(source)
    draw.rectangle((92, 130, 148, 249), fill=(220, 218, 215))
    draw.ellipse((35, 35, 204, 158), fill=(236, 234, 230))
    cut = ImageDraw.Draw(mask)
    cut.rectangle((92, 130, 148, 249), fill=(13, 12, 12, 15))
    cut.ellipse((35, 35, 204, 158), fill=(236, 234, 230, 255))
    src = tmp_path / "white.png"
    source.save(src)
    monkeypatch.setattr(preprocess, "_remove_bg", lambda image: mask)
    result = preprocess.prepare(str(src), size=280, do_sharpen=False, do_enhance=False)
    assert result["ok"]
    assert any("恢复白底" in step for step in result["steps"])
    alpha = np.asarray(Image.open(result["path"]))[:, :, 3]
    assert (alpha[100:220, 140] > 180).all()
    assert alpha[0].max() == 0


def test_do_not_restore_background_or_user_supplied_alpha():
    from backend.preprocess import _recover_bright_subject
    source = Image.new("RGBA", (240, 280), "white")
    draw = ImageDraw.Draw(source)
    draw.rectangle((40, 40, 195, 247), fill=(222, 218, 215))
    mask = Image.new("RGBA", source.size)
    ImageDraw.Draw(mask).rectangle((40, 40, 195, 127), fill=(220, 220, 220, 255))
    # No mask support at all for the lower half. Do not invent a foreground.
    result, changed = _recover_bright_subject(source, mask)
    assert not changed and result.tobytes() == mask.tobytes()
