/* Same-session UI observations and scoped Agent feedback; no Agent token in page. */
(() => {
  if (window.__ffAgentHooked) return;
  window.__ffAgentHooked = true;
  const allowed = ['chatbox','chat_input','send_btn','history_dd','new_project_top',
    'btn_gen','btn_model','btn_stl','btn_edit','btn_refine','btn_new',
    'quality_radio','img_model_dd','model_3d_dd','glb_viewer','stl_file',
    'asset_drawer','asset_gallery','asset_pick','setup_hint','hw_panel'];
  const allowSet = new Set(allowed);
  const style = document.createElement('style');
  style.textContent = `
    .ff-agent-pulse {outline:3px solid var(--ff-accent,#22d3ee)!important;outline-offset:3px!important}
    #ff-agent-banner {position:fixed;right:20px;bottom:20px;z-index:9999;max-width:min(420px,90vw);
      background:var(--ff-panel,#141a27);color:var(--ff-text,#edf1fa);border:1px solid var(--ff-accent,#22d3ee);
      border-radius:12px;padding:9px 14px;font:13px/1.5 system-ui,sans-serif;display:none}
    #ff-agent-activity{margin-top:10px;border:1px solid var(--ff-line,#273042);border-radius:12px;
      background:var(--ff-panel,#141a27);padding:10px 14px;font:12px/1.6 system-ui,sans-serif;
      color:var(--ff-text,#edf1fa);max-height:160px;overflow:auto}
  `;
  document.head.appendChild(style);
  const banner = document.createElement('div');
  banner.id = 'ff-agent-banner';
  banner.setAttribute('role','status');
  banner.setAttribute('aria-live','polite');
  document.body.appendChild(banner);
  let hideTimer = null;
  function showBanner(text, ok) {
    banner.textContent = text;
    banner.style.borderColor = ok === false ? '#e87a7a' : 'var(--ff-accent,#22d3ee)';
    banner.style.display = 'block';
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => { banner.style.display = 'none'; }, 4500);
  }
  function visible(el, viewport = false) {
    if (!el || !el.getClientRects().length) return false;
    for (let node = el; node; node = node.parentElement) {
      const css = getComputedStyle(node);
      if (css.display === 'none' || css.visibility === 'hidden' || Number(css.opacity) === 0) return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && (!viewport ||
      (rect.bottom > 0 && rect.top < innerHeight && rect.right > 0 && rect.left < innerWidth));
  }
  function pulse(id) {
    const el = allowSet.has(id) ? document.getElementById(id) : null;
    if (!visible(el, true)) return false;
    const active = document.activeElement;
    if (active && active.matches('input,textarea,[contenteditable="true"]') && !el.contains(active)) return false;
    el.classList.add('ff-agent-pulse');
    setTimeout(() => el.classList.remove('ff-agent-pulse'), 2600);
    return true;
  }
  const panel = document.createElement('div');
  panel.id = 'ff-agent-activity';
  panel.hidden = true;
  const heading = document.createElement('strong');
  heading.textContent = '最近操作';
  const activityList = document.createElement('div');
  panel.append(heading, activityList);
  function mountPanel() {
    if (panel.isConnected) return;
    const anchor = document.querySelector('.action-bar') || document.querySelector('#chatbox');
    if (anchor && anchor.parentElement) anchor.parentElement.insertBefore(panel, anchor.nextSibling);
  }
  function appendActivity(ev) {
    mountPanel();
    const row = document.createElement('div');
    const who = ev.actor === 'human' ? '你' : 'Agent';
    const action = String(ev.label || ev.action || '操作');
    const duration = Number(ev.duration_s);
    const status = ({queued:'已排队',claimed:'处理中',completed:'完成',failed:'失败',before:'开始'})[ev.phase]
      || (ev.phase === 'after' ? (ev.ok ? '完成' : '失败') : '处理中');
    row.textContent = `${who} · ${action} · ${status}` +
      (Number.isFinite(duration) && duration > 0 ? ` · ${duration}s` : '');
    activityList.prepend(row);
    while (activityList.children.length > 12) activityList.lastChild.remove();
    panel.hidden = false;
  }
  let lastSeq = 0;
  function consumeEvents() {
    const el = document.querySelector('#ff_ui_events [data-ff-events]');
    if (!el) return;
    let events;
    try { events = JSON.parse(el.dataset.ffEvents); } catch (_) { return; }
    if (!Array.isArray(events)) return;
    for (const ev of events) {
      if (!ev || !Number.isSafeInteger(ev.seq) || ev.seq <= lastSeq) continue;
      lastSeq = ev.seq;
      if (ev.kind !== 'action') continue;
      appendActivity(ev);
      if (ev.phase === 'before' || ev.phase === 'claimed') {
        const highlighted = pulse(String(ev.elem || ''));
        showBanner(highlighted ? `正在执行：${String(ev.label || ev.action || '操作')}` : '操作正在进行', true);
      } else if (['after','completed','failed'].includes(ev.phase)) {
        showBanner(`${String(ev.label || ev.action || '操作')}${ev.ok ? ' · 完成' : ' · 失败'}`, ev.ok === true);
      }
    }
  }
  function setSnapshot(value) {
    const root = document.getElementById('ff_ui_snapshot');
    const input = root && (root.matches('textarea,input') ? root : root.querySelector('textarea,input'));
    if (!input) return;
    root.setAttribute('aria-hidden','true'); input.tabIndex = -1;
    const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto,'value').set.call(input,value);
    input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  function reportSnapshot() {
    if (document.visibilityState === 'hidden') return;
    const ids = allowed.filter(id => visible(document.getElementById(id), true));
    const drawer = document.getElementById('asset_drawer');
    const trigger = drawer && drawer.querySelector(':scope > button.label-wrap');
    const content = trigger && trigger.nextElementSibling;
    const libraryOpen = ids.includes('asset_drawer') && visible(content);
    let qualityAck = null;
    const marker = document.querySelector('#ff_ui_command [data-ff-command]');
    const radioRoot = document.getElementById('quality_radio');
    if (marker && ids.includes('quality_radio') && radioRoot) {
      try {
        const command = JSON.parse(marker.dataset.ffCommand);
        const selected = radioRoot.querySelector('input[type="radio"]:checked');
        if (selected && selected.value === command.quality && typeof command.id === 'string')
          qualityAck = {id:command.id,quality:command.quality};
      } catch (_) { /* wait for a valid command */ }
    }
    setSnapshot(JSON.stringify({elem_ids:ids,library_open:libraryOpen,quality_ack:qualityAck,nonce:Date.now()}));
  }
  const observer = new MutationObserver(consumeEvents);
  observer.observe(document.body,{childList:true,subtree:true});
  consumeEvents();
  setTimeout(reportSnapshot, 1000);
  setInterval(reportSnapshot, 3000);
})();
