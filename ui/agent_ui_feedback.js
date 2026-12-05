/* Agent 通道的界面反馈（2026-12-05 M2）
 *
 * 作用：Agent（或教程）操作时，让用户在界面上**看得见**——
 *   · 动作开始前：目标按钮呼吸描边 + 滚动到可见 + 顶部浮层「Agent 正在执行：生成 3D」
 *   · 动作结束后：浮层变「完成 · 12.4 s」（失败变红）
 *   · 焦点事件：滚动并高亮 Agent 正在查看的区域
 * 数据来源：/agent/events（长轮询，seq 游标），与隧道 100 s 上限兼容。
 */
(() => {
  if (window.__ffAgentHooked) return;
  window.__ffAgentHooked = true;

  const style = document.createElement('style');
  style.textContent = `
  .ff-agent-pulse { outline: 3px solid #22d3ee !important; outline-offset: 3px !important;
    animation: ffAgentPulse 1.1s ease-in-out infinite; }
  @keyframes ffAgentPulse {
    0%,100% { box-shadow: 0 0 0 4px rgba(34,211,238,.12); }
    50%     { box-shadow: 0 0 0 10px rgba(34,211,238,.05); } }
  #ff-agent-banner { position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
    z-index: 99999; background: rgba(8,47,73,.94); color: #e0f2fe; border: 1px solid #22d3ee;
    border-radius: 999px; padding: 6px 16px; font: 13px/1.4 system-ui, sans-serif;
    display: none; max-width: 80vw; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  `;
  document.head.appendChild(style);

  const banner = document.createElement('div');
  banner.id = 'ff-agent-banner';
  document.body.appendChild(banner);
  let hideTimer = null;

  function showBanner(text, ok) {
    banner.textContent = text;
    banner.style.borderColor = ok === false ? '#f87171' : '#22d3ee';
    banner.style.display = 'block';
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => { banner.style.display = 'none'; }, ok === false ? 6000 : 3500);
  }

  function target(id) {
    if (!id) return null;
    return document.getElementById(id) || document.querySelector(`[data-testid="${id}"]`);
  }

  function pulse(el) {
    if (!el) return;
    el.classList.add('ff-agent-pulse');
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    setTimeout(() => el.classList.remove('ff-agent-pulse'), 2600);
  }

  let seq = 0;
  async function poll() {
    try {
      const r = await fetch(`/agent/events?seq=${seq}&wait=20`, { cache: 'no-store' });
      const j = await r.json();
      seq = j.seq || seq;
      for (const ev of (j.events || [])) {
        if (ev.kind === 'focus') {
          pulse(target(ev.action) || document.getElementById(ev.region));
          showBanner('Agent 正在查看：' + (ev.region || ''), true);
        } else if (ev.kind === 'menu') {
          showBanner('Agent 展开菜单：' + (ev.region || ''), true);
        } else if (ev.kind === 'action') {
          const el = target(ev.elem);
          if (ev.phase === 'before') {
            pulse(el);
            showBanner((ev.actor === 'human' ? '正在执行：' : 'Agent 正在执行：') + (ev.label || ev.action), true);
          } else {
            showBanner((ev.label || ev.action) + (ev.ok ? ' 完成' : ' 失败') +
                       (ev.duration_s ? ' · ' + ev.duration_s + 's' : ''), ev.ok);
          }
        }
      }
    } catch (e) { /* 网关超时/断网：下个周期继续 */ }
    setTimeout(poll, 300);
  }
  poll();

  // ── 活动面板：人和 Agent 的操作流水（M4）──────────────
  const panel = document.createElement('div');
  panel.id = 'ff-agent-activity';
  panel.style.cssText = 'margin-top:14px;border:1px solid #273042;border-radius:14px;' +
    'background:#141a27;padding:10px 14px;font:12px/1.6 system-ui,sans-serif;color:#9da9bd;' +
    'max-height:190px;overflow:auto;';
  panel.innerHTML = '<div style="font-weight:600;color:#edf1fa;margin-bottom:6px">最近操作</div>' +
    '<div id="ff-aa-list">暂无记录</div>';
  function mountPanel() {
    if (document.getElementById('ff-agent-activity')) return;
    const anchor = document.querySelector('.action-bar') || document.querySelector('#chatbox');
    if (anchor && anchor.parentElement) anchor.parentElement.insertBefore(panel, anchor.nextSibling);
    else document.body.appendChild(panel);
  }
  async function refreshActivity() {
    try {
      const r = await fetch('/agent/activity?limit=12', { cache: 'no-store' });
      const j = await r.json();
      const list = document.getElementById('ff-aa-list');
      if (!list) return;
      if (!j.items || !j.items.length) { list.textContent = '暂无记录'; return; }
      list.innerHTML = j.items.map(it => {
        const who = it.actor === 'human' ? '你' : 'Agent';
        const ok = it.result === 'ok';
        const color = ok ? '#22d3ee' : '#f87171';
        const took = it.duration_s ? ' · ' + it.duration_s + 's' : '';
        return '<div style="padding:2px 0;border-bottom:1px dashed rgba(39,48,66,.6)">' +
          '<span style="color:' + color + '">●</span> ' + who + ' · ' + (it.action || '') +
          took + (ok ? '' : ' · ' + (it.error || '')) + '</div>';
      }).join('');
    } catch (e) { /* ignore */ }
  }
  setTimeout(() => { mountPanel(); refreshActivity(); setInterval(refreshActivity, 4000); }, 1200);
})();
