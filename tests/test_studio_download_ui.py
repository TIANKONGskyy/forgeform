"""Tests for Studio download telemetry without starting downloads."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js is needed to run Studio formatting')
@pytest.mark.parametrize(('job', 'expected'), [
    ({'file':'model.bin','size_mb':100,'downloaded_mb':60,'percent':60,'speed_mbps':2,'eta_sec':20}, '60.0'),
    ({'file':'model.bin','size_mb':100,'downloaded_mb':60,'percent':200,'speed_mbps':2}, '100.0'),
    ({'file':'','size_mb':0,'downloaded_mb':0,'percent':0}, 'null'),
])
def test_download_progress_describes_only_a_real_file(job, expected):
    js = r"""
const src=require('fs').readFileSync(process.argv[1],'utf8');
const a=src.indexOf('function downloadProgress(j)');
const b=src.indexOf('async function poll()',a);
if(a<0||b<0) throw Error('download formatter not found');
const fn=new Function(src.slice(a,b)+';return downloadProgress;')();
const result=fn(JSON.parse(process.argv[2]));
process.stdout.write(result ? result.percent.toFixed(1)+' '+result.detail : 'null');
"""
    result = subprocess.run([shutil.which('node'), '-e', js,
        str(Path(__file__).resolve().parents[1] / 'ui' / 'studio.js'), json.dumps(job)],
        check=True, capture_output=True, text=True, encoding='utf-8')
    assert expected in result.stdout
    if result.stdout != 'null':
        assert '最近报告文件' in result.stdout
