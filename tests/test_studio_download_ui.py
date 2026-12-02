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


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js is needed to run Studio formatting')
@pytest.mark.parametrize(('job', 'expected'), [
    ({'download_active':['model/a','model/b'], 'download_completed':1, 'download_total':5, 'download_failed':0, 'download_preparing':0}, '已完成 1 / 5 个文件 · 正在处理 2 个文件'),
    ({'download_active':['model/a'], 'download_completed':1, 'download_total':3, 'download_failed':1, 'download_preparing':2}, '已完成 1 / 已知 3 个文件 · 失败 1 个文件 · 正在处理 1 个文件 · 正在读取 2 个模型清单，文件总数可能增加'),
    ({'file':'legacy.bin'}, 'null'),
    ({'download_active':[], 'download_completed':0, 'download_total':0, 'download_failed':0, 'download_preparing':0}, 'null'),
])
def test_parallel_file_counts_do_not_claim_byte_progress(job, expected):
    js = r"""
const src=require('fs').readFileSync(process.argv[1],'utf8');
const a=src.indexOf('function parallelDownloadInfo(j)');
const b=src.indexOf('function renderDownload(j)',a);
if(a<0||b<0) throw Error('parallel formatter not found');
const fn=new Function(src.slice(a,b)+';return parallelDownloadInfo;')();
const result=fn(JSON.parse(process.argv[2]));
process.stdout.write(result ? result.summary : 'null');
"""
    result = subprocess.run([shutil.which('node'), '-e', js,
        str(Path(__file__).resolve().parents[1] / 'ui' / 'studio.js'), json.dumps(job)],
        check=True, capture_output=True, text=True, encoding='utf-8')
    assert result.stdout == expected
def test_install_tasks_are_visible_and_rendered_as_text():
    import json
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    if not shutil.which('node'):
        pytest.skip('Node.js required')
    script = r'''
const src=require('fs').readFileSync(process.argv[1],'utf8');
const a=src.indexOf('function renderInstallTasks(j)');
const b=src.indexOf('function renderDownload(j)',a);
const box={hidden:true,replaceChildren(...x){this.children=x}};
const doc={createElement(){return {children:[],append(...x){this.children.push(...x)}}}};
const render=new Function('$','document',src.slice(a,b)+';return renderInstallTasks;')(()=>box,doc);
render({install_tasks:[{label:'<模型>',state:'running'},{label:'环境',state:'done'}]});
process.stdout.write(JSON.stringify({hidden:box.hidden,rows:box.children.map(x=>x.children.map(y=>y.textContent))}));
'''
    path = Path(__file__).resolve().parents[1] / 'ui' / 'studio.js'
    result = subprocess.run([shutil.which('node'), '-e', script, str(path)], capture_output=True, text=True, encoding='utf-8', check=True)
    assert json.loads(result.stdout) == {'hidden': False, 'rows': [['<模型>', '进行中'], ['环境', '已完成']]}
