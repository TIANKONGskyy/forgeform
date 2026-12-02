"""Exercise the actual one-click preview against representative backend plans."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to evaluate the Studio preview")
@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        ([{"key": "partial", "name": "仅出图", "ok": True, "gb": 0, "stages": ["image"]},
          {"key": "ui-only", "name": "只开界面", "ok": True, "gb": 0, "stages": []}], "只打开界面"),
        ([{"key": "mesh", "name": "仅建模", "ok": True, "gb": 0, "stages": ["mesh"]},
          {"key": "full", "name": "完整方案", "ok": True, "gb": 12, "stages": ["image", "mesh"]}], "完整方案"),
        ([{"key": "bad", "name": "不可用方案", "ok": False, "gb": 0, "stages": ["image", "mesh"]},
          {"key": "good", "name": "可用方案", "ok": True, "gb": 0, "stages": ["image", "mesh"]}], "可用方案"),
    ],
)
def test_one_click_preview_matches_complete_route_selection(candidates, expected):
    script = r"""
const fs = require('fs');
const source = fs.readFileSync(process.argv[1], 'utf8');
const start = source.indexOf('async function refreshQuick()');
const end = source.indexOf("$('qs-go')?.addEventListener", start);
if (start < 0 || end < 0) throw Error('quick preview not found');
const elements = {'qs-stages': {innerHTML: ''}, 'qs-sub': {textContent: ''}};
const api = async () => ({stages: {}, candidates: JSON.parse(process.argv[2])});
const run = new Function('api', '$', 'esc', 'window', source.slice(start, end) + '; return refreshQuick();');
run(api, id => elements[id], x => x, {}).then(() => process.stdout.write(elements['qs-sub'].textContent));
"""
    result = subprocess.run(
        [shutil.which("node"), "-e", script,
         str(Path(__file__).resolve().parents[1] / "ui" / "studio.js"),
         json.dumps(candidates, ensure_ascii=False)],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    assert expected in result.stdout
