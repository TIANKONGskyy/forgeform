import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js required for Studio JS')
def test_quick_download_waits_until_cancellation_finishes():
    js = r"""
const src=require('fs').readFileSync(process.argv[1],'utf8');
const a=src.indexOf('let _qsTimer = null;');
const b=src.indexOf('refreshQuick();', a);
if(a<0||b<0) throw Error('quick download code not found');
let callback, cleared=0, state='cancelling';
const elements={'qs-msg':{textContent:''},'qs-go':{disabled:true}};
const make=new Function('$','api','setInterval','clearInterval','downloadProgress','parallelDownloadInfo',
 src.slice(a,b)+';return pollQuickDownload;');
const run=make(id=>elements[id],async()=>({job:{status:state}}),fn=>{callback=fn;return 42},()=>{cleared++},()=>null,()=>null);
run();
(async()=>{
 await callback();
 const pending={message:elements['qs-msg'].textContent,disabled:elements['qs-go'].disabled,cleared};
 state='cancelled'; await callback();
 process.stdout.write(JSON.stringify({pending,done:{message:elements['qs-msg'].textContent,disabled:elements['qs-go'].disabled,cleared}}));
})();
"""
    result=subprocess.run([shutil.which('node'),'-e',js,str(Path(__file__).resolve().parents[1]/'ui/studio.js')],check=True,capture_output=True,text=True,encoding='utf-8')
    data=json.loads(result.stdout)
    assert '正在取消' in data['pending']['message']
    assert data['pending']['disabled'] is True
    assert data['pending']['cleared'] == 1  # Initial cleanup, no stop while cancelling.
    assert data['done']['message'] == '下载已取消'
    assert data['done']['disabled'] is False
    assert data['done']['cleared'] == 2
