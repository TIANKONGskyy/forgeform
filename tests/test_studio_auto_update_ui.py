import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js required')
def test_background_update_and_offline_retry_preserve_notification():
    script = r'''
const src=require('fs').readFileSync(process.argv[1],'utf8');
const a=src.indexOf('let versionAvailable=false,versionChecking=false');
const b=src.indexOf("$('version-check')?.addEventListener",a);
const elements=Object.fromEntries(['version-check','version-message','update-badge','version-current','version-update'].map(x=>[x,{}]));
let fail=false, jobBusy=false;
const api=async()=>{if(fail)throw Error('offline');return {ok:true,current:'3.0',latest:'3.1',newer:true}};
const run=new Function('$','api','jobBusy',src.slice(a,b)+';return checkVersion;')(id=>elements[id],api,jobBusy);
(async()=>{
  await run(false);
  const first={badge:elements['update-badge'].hidden,disabled:elements['version-update'].disabled,message:elements['version-message'].textContent};
  fail=true; await run(false);
  process.stdout.write(JSON.stringify({first,after:elements['update-badge'].hidden,message:elements['version-message'].textContent}));
})();
'''
    path = Path(__file__).resolve().parents[1] / 'ui' / 'studio.js'
    result = subprocess.run([shutil.which('node'), '-e', script, str(path)], check=True,
                            capture_output=True, text=True, encoding='utf-8')
    data = json.loads(result.stdout)
    assert data['first']['badge'] is False
    assert data['first']['disabled'] is False
    assert '3.1' in data['first']['message']
    assert data['after'] is False
    assert data['message'] == data['first']['message']
