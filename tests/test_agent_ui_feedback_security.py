"""Activity text must not be interpreted as HTML from an agent response."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_untrusted_activity_is_rendered_as_text():
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    source = Path(__file__).resolve().parents[1] / 'ui' / 'agent_ui_feedback.js'
    program = r'''
const vm = require('vm');
const fs = require('fs');
const nodes = new Map();
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.style={}; this.classList={add(){},remove(){}}; }
  set id(value) { this._id=value; nodes.set(value,this); }
  get id() { return this._id; }
  set innerHTML(value) { throw Error('unsafe innerHTML'); }
  setAttribute() {}
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); }
  prepend(child) { this.children.unshift(child); }
  insertBefore(child) { this.children.push(child); }
  replaceChildren(...children) { this.children=children; }
}
const anchor = new Element('anchor'); anchor.parentElement = new Element('parent');
const malicious='<img src=x onerror=alert(1)>';
const eventNode={dataset:{ffEvents:JSON.stringify([{seq:1,kind:'action',phase:'after',actor:'agent',label:malicious,ok:true}])}};
const document = {head:new Element('head'), body:new Element('body'),
  createElement:t=>new Element(t), createTextNode:t=>({textContent:t}),
  getElementById:id=>nodes.get(id)||null,
  querySelector:s=>s==='.action-bar'?anchor:s==='#ff_ui_events [data-ff-events]'?eventNode:null,
  querySelectorAll:()=>[]};
const context={document, window:{}, clearTimeout(){}, setInterval(){},
  setTimeout(){ return 1; }, MutationObserver:class { observe(){} },
  getComputedStyle:()=>({visibility:'visible',display:'block'}), console};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),context);
setImmediate(()=>{
  const rows=nodes.get('ff-agent-activity').children[1].children;
  if(rows.length!==1 || !rows[0].textContent.includes(malicious)) process.exit(2);
  if(rows[0].children.some(x=>x.tag==='img' || x.tag==='svg')) process.exit(3);
  console.log('UNTRUSTED_ACTIVITY_TEXT_ONLY');
});
'''
    result = subprocess.run([node, '-e', program, str(source)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'UNTRUSTED_ACTIVITY_TEXT_ONLY' in result.stdout
