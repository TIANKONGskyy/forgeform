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
    const gallery = document.getElementById('asset_gallery');
    const cards = gallery ? Array.from(gallery.querySelectorAll('.gallery-item > button.thumbnail-item')) : [];
    const galleryRect = gallery && gallery.getBoundingClientRect();
    const galleryIndices = libraryOpen && ids.includes('asset_gallery') ? cards.flatMap((card, index) => {
      const rect = card.getBoundingClientRect();
      const img = card.querySelector('img');
      return visible(card, true) && img && img.complete && img.naturalWidth > 0 && galleryRect &&
        rect.bottom > galleryRect.top && rect.top < galleryRect.bottom ? [index] : [];
    }) : [];
    let qualityAck = null;
    let menuAck = null;
    let assetAck = null;
    let newProjectAck = null;
    const marker = document.querySelector('#ff_ui_command [data-ff-command]');
    const radioRoot = document.getElementById('quality_radio');
    if (marker) {
      try {
        const command = JSON.parse(marker.dataset.ffCommand);
        const selected = ids.includes('quality_radio') && radioRoot && radioRoot.querySelector('input[type="radio"]:checked');
        if (selected && selected.value === command.quality && typeof command.id === 'string')
          qualityAck = {id:command.id,quality:command.quality};
        if (command.action === 'menu.open' && libraryOpen && typeof command.id === 'string')
          menuAck = {id:command.id};
        if (command.action === 'library.select' && galleryIndices.includes(command.index)) {
          const selected = cards[command.index] && cards[command.index].querySelector('img');
          const preview = document.querySelector('#asset_preview .image-frame img');
          if (selected && preview && visible(preview) && preview.complete && preview.naturalWidth > 0 &&
              selected.currentSrc && selected.currentSrc === preview.currentSrc && typeof command.id === 'string')
            assetAck = {id:command.id,index:command.index};
        }
        if (command.action === 'chat.new' && typeof command.id === 'string' && command.label) {
          const history = document.querySelector('#history_dd input');
          const chat = document.getElementById('chatbox');
          if (history && history.value === command.label && visible(history) && visible(chat) &&
              chat.textContent.includes('新对话组已创建'))
            newProjectAck = {id:command.id,project:command.project};
        }
      } catch (_) { /* wait for a valid command */ }
    }
    setSnapshot(JSON.stringify({elem_ids:ids,library_open:libraryOpen,gallery_indices:galleryIndices,
      quality_ack:qualityAck,menu_ack:menuAck,asset_ack:assetAck,new_project_ack:newProjectAck,nonce:Date.now()}));
  }
  const observer = new MutationObserver(consumeEvents);
  observer.observe(document.body,{childList:true,subtree:true});
  consumeEvents();
  setTimeout(reportSnapshot, 1000);
  setInterval(reportSnapshot, 3000);
  // window/session reporting (M8)
  let lastWin = "";
  async function reportWindow() {
    try {
      const sig = JSON.stringify([innerWidth, innerHeight, !!document.fullscreenElement, document.hidden]);
      if (sig === lastWin) return;
      lastWin = sig;
      await fetch("/agent/window", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ width: innerWidth, height: innerHeight,
                               fullscreen: !!document.fullscreenElement, minimized: document.hidden }),
      });
    } catch (e) {}
  }
  setTimeout(() => { reportWindow(); setInterval(reportWindow, 1000); }, 1500);
  if (typeof document.addEventListener === "function") {
    document.addEventListener("fullscreenchange", reportWindow);
    document.addEventListener("visibilitychange", reportWindow);
  }
})();
