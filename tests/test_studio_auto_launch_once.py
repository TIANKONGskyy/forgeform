import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js required')
def test_automatic_launch_waits_for_install_and_posts_once():
    js = r'''
const source=require('fs').readFileSync(process.argv[1],'utf8');
const start=source.indexOf('/* 2026-12-06：双击快捷方式');
if(start<0)throw Error('automatic launch code not found');
const calls=[],timers=[]; let busy=true;
const fetch=async(path)=>{
  calls.push(path);
  if(path==='/api/status')return {ok:true,json:async()=>({ready:false,runtime_ready:!busy,job:{status:busy?'running':'done'}})};
  return {ok:true,status:200};
};
const window={STUDIO_TOKEN:'test'};
const schedule=fn=>timers.push(fn);
const run=new Function('window','fetch','setTimeout','jobIsBusy',source.slice(start));
run(window,fetch,schedule,s=>s==='running');
run(window,fetch,schedule,s=>s==='running');
(async()=>{await timers.shift()();busy=false;await timers.shift()();
 process.stdout.write(JSON.stringify(calls));})();
'''
    path = Path(__file__).resolve().parents[1] / 'ui' / 'studio.js'
    out = subprocess.run([shutil.which('node'), '-e', js, str(path)], check=True,
                         capture_output=True, text=True, encoding='utf-8')
    assert json.loads(out.stdout) == ['/api/status', '/api/status', '/api/launch']
