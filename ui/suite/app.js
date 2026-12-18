// 铸想 ForgeForm · P0-A 创作套件 — 前端控制器
// 人工编辑与 Agent 对话共用同一组 op API 与 append-only 版本；本地离线运行。
import { api, errorMessage } from './js/api.js';
import { Viewport } from './js/viewport.js';
import { icon } from './js/icons.js';
import * as F from './js/format.js';
import * as UI from './js/ui.js';

const $ = (id) => document.getElementById(id);
const STORAGE_KEY = 'forgeform.suite.project';

const state = {
  online: false,
  booted: false,
  health: null,
  healthChecked: false,
  projects: [],
  projectsLoading: true,
  sources: [],
  sourcesLoading: false,
  sourcesLoaded: false,
  sourcesError: '',
  currentId: '',
  detail: null,
  pendingTitle: '',
  previewId: null,
  flashId: '',
  tab: 'edit',
  busy: null, // { kind, label, button }
  compare: [],
  chat: {}, // projectId -> messages[]
  chatPending: false,
  attachment: null, // { dataUrl, base64, filename, size }
  selectedRef: '',
  drawerOpen: false,
  stageMode: 'boot', // boot | boot-error | empty | loading | ready | project-error | model-error | no-webgl | no-webgl-empty
  bootError: '',
  projectError: '',
  modelError: '',
  loadingInfo: null,
  modelState: 'idle',
};

let viewport = null;
let projectSeq = 0;
let modelSeq = 0;
let healthChecking = false;
let bootRetryTimer = 0;
let healthTimer = 0;
let flashTimer = 0;
let lastFocus = null;

const els = {};
let tabs = [];
let panels = [];

// ── 小工具 ────────────────────────────────────────────────────────────
function cacheEls() {
  const ids = [
    'svcStatus', 'svcStatusText', 'svcVersion', 'topVersion', 'btnImport',
    'btnRefreshWorks', 'worksList', 'worksCount', 'btnImportSide',
    'viewport', 'glMount', 'stageState', 'stageKind', 'stageSource', 'stageTitleText', 'stageTags', 'stageHead',
    'btnReset', 'btnGlb', 'btnStl', 'stageHint', 'previewBanner', 'previewBannerText', 'btnRestorePreview', 'btnExitPreview',
    'metrics', 'stageProgress', 'tabsInk',
    'editEmpty', 'editForm', 'btnImportEdit',
    'inHeight', 'btnHeight', 'hintHeight', 'inScale', 'btnScale', 'btnAutoTrim', 'inTrim', 'btnTrim',
    'inFaces', 'btnFaces', 'hintFaces', 'inRatio', 'btnRatio',
    'swatches', 'inColor', 'inHex', 'btnMaterial', 'inMetal', 'outMetal', 'inRough', 'outRough',
    'refs', 'btnTextureRef', 'inUpload', 'refHint', 'inTitle', 'btnRename',
    'chatScroll', 'chatMessages', 'composer', 'attachPreview', 'chatChips', 'chatInput', 'btnAttach', 'inAttach',
    'composerHint', 'btnSend', 'composerNote',
    'compareDock', 'versionsList',
    'reel', 'reelMeta',
    'importDrawer', 'btnDrawerClose', 'sourcesCount', 'btnRefreshSources', 'sourcesList',
  ];
  for (const id of ids) els[id] = $(id);
  els.uploadLabel = document.querySelector('label[for="inUpload"]');
  tabs = Array.from(document.querySelectorAll('.tab'));
  panels = Array.from(document.querySelectorAll('.panel'));
}

function chatFor(pid) {
  if (!state.chat[pid]) state.chat[pid] = [];
  return state.chat[pid];
}

function activeVersion(detail = state.detail) {
  const d = detail;
  if (!d) return null;
  const vs = d.versions || [];
  return vs.find((v) => v.id === d.active_version) || vs[vs.length - 1] || null;
}

function displayedVersion() {
  const d = state.detail;
  if (!d) return null;
  const vs = d.versions || [];
  if (state.previewId) {
    const pv = vs.find((v) => v.id === state.previewId);
    if (pv) return pv;
  }
  return activeVersion(d);
}

function summaryFromDetail(detail) {
  const active = activeVersion(detail);
  return {
    id: detail.id,
    title: detail.title || detail.id,
    active_version: detail.active_version || (active ? active.id : ''),
    version_count: (detail.versions || []).length,
    updated: detail.updated || '',
    metrics: active ? active.metrics || {} : {},
  };
}

function saveProject(id) {
  try { if (id) localStorage.setItem(STORAGE_KEY, id); } catch { /* ignore */ }
}
function readSavedProject() {
  try { return localStorage.getItem(STORAGE_KEY) || ''; } catch { return ''; }
}

function prefersReducedMotion() {
  return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
}

function readFileAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('图片读取失败'));
    reader.readAsDataURL(file);
  });
}

function wireImages(root) {
  if (!root) return;
  root.querySelectorAll('img[data-thumb]').forEach((img) => {
    img.addEventListener('error', () => { img.style.display = 'none'; }, { once: true });
  });
  root.querySelectorAll('img[data-refimg]').forEach((img) => {
    img.addEventListener('error', () => {
      img.style.display = 'none';
      const ref = img.closest('.ref');
      if (ref) ref.classList.add('is-broken');
    }, { once: true });
  });
}

// ── 渲染：顶栏 / 左栏 ─────────────────────────────────────────────────
function updateStatus() {
  const checking = !state.online && state.stageMode === 'boot';
  const label = state.online ? '服务在线' : (checking ? '连接服务' : '服务离线');
  els.svcStatus.dataset.state = state.online ? 'online' : (checking ? 'checking' : 'offline');
  els.svcStatusText.textContent = label;
  els.svcVersion.textContent = state.online && state.health && state.health.version ? String(state.health.version) : '';
  const ver = state.online && state.health && state.health.version ? ` · 版本 ${state.health.version}` : '';
  els.svcStatus.title = `服务状态：${state.online ? '在线' : (checking ? '检查中' : '离线')}${ver} · 点击重新检查`;
  els.svcStatus.setAttribute('aria-label', `服务状态：${label}${ver}`);
}

function renderTopbar() {
  const d = state.detail;
  const pv = d && state.previewId && state.previewId !== d.active_version ? state.previewId : '';
  let html = '<span class="vbadge__k">当前</span><b>—</b>';
  if (d) {
    if (pv) html = `<span class="vbadge__k">预览</span><b>${F.escapeHTML(pv)}</b>`;
    else html = `<span class="vbadge__k">当前</span><b>${F.escapeHTML(d.active_version || '—')}</b>`;
  }
  els.topVersion.innerHTML = html;
  els.topVersion.title = d
    ? `${d.title || d.id} · ${pv ? `正在预览 ${pv}（当前生效 ${d.active_version}）` : `当前生效 ${d.active_version}`}`
    : '当前生效版本';
}

function renderWorks() {
  els.worksList.innerHTML = UI.worksHTML({
    projects: state.projects,
    currentId: state.currentId,
    loading: state.projectsLoading,
    offline: !state.online,
  });
  els.worksCount.textContent = String(state.projects.length).padStart(2, '0');
}

// ── 渲染：视口 ────────────────────────────────────────────────────────
function renderStage() {
  updateStatus();
  const d = state.detail;
  const v = displayedVersion();
  const hasProject = Boolean(d && v);
  const mode = state.stageMode;
  els.viewport.dataset.mode = mode;

  const chromeModes = ['ready', 'loading', 'model-error', 'no-webgl'];
  const showChrome = hasProject && chromeModes.includes(mode);

  if (showChrome) {
    const src = d.source || {};
    els.stageKind.textContent = src.kind === 'gallery' ? '作品集' : (src.kind === 'project' ? '旧项目' : '创作套件');
    els.stageSource.textContent = src.name || d.id;
    els.stageTitleText.textContent = d.title || d.id;
    const isPreview = Boolean(state.previewId && state.previewId !== d.active_version);
    els.stageTags.innerHTML = UI.stageTagsHTML(v, d, { preview: isPreview });
  } else {
    els.stageKind.textContent = '创作套件';
    els.stageSource.textContent = state.pendingTitle ? `正在读取 ${state.pendingTitle}` : '未选择作品';
    els.stageTitleText.textContent = state.pendingTitle || '铸想创作套件';
    els.stageTags.innerHTML = '';
  }

  const showMetrics = showChrome;
  els.metrics.hidden = !showMetrics;
  if (showMetrics) els.metrics.innerHTML = UI.metricsHTML(v);

  const isPreview = Boolean(hasProject && state.previewId && state.previewId !== d.active_version);
  const showBanner = isPreview && chromeModes.includes(mode);
  els.previewBanner.hidden = !showBanner;
  if (showBanner) els.previewBannerText.innerHTML = UI.previewBannerHTML(v, d.active_version);

  let html = '';
  switch (mode) {
    case 'boot': html = UI.stateHTML('boot'); break;
    case 'boot-error': html = UI.stateHTML('boot-error', { message: state.bootError }); break;
    case 'empty':
      html = UI.stateHTML('empty', {
        sources: state.sources,
        sourcesLoading: state.sourcesLoading,
        sourcesError: state.sourcesError,
      });
      break;
    case 'loading': html = UI.stateHTML('loading', state.loadingInfo || { title: '正在载入' }); break;
    case 'project-error': html = UI.stateHTML('project-error', { message: state.projectError }); break;
    case 'model-error': html = UI.stateHTML('model-error', { message: state.modelError, version: v ? v.id : '' }); break;
    case 'no-webgl': html = UI.stateHTML('no-webgl'); break;
    case 'no-webgl-empty': html = UI.stateHTML('no-webgl-empty'); break;
    default: html = '';
  }
  els.stageState.innerHTML = html;
  els.stageState.hidden = html === '';
  if (html) wireImages(els.stageState);
}

// ── 渲染：版本 / 对比 / 胶片 ─────────────────────────────────────────
function renderVersions() {
  const d = state.detail;
  const versions = (d && d.versions) || [];
  const ids = state.compare.filter((id) => versions.some((v) => v.id === id));
  if (ids.length !== state.compare.length) state.compare = ids;
  if (ids.length === 2) {
    const a = versions.find((v) => v.id === ids[0]);
    const b = versions.find((v) => v.id === ids[1]);
    els.compareDock.hidden = false;
    els.compareDock.innerHTML = UI.compareDockHTML(a, b, { previewId: state.previewId });
  } else {
    els.compareDock.hidden = true;
    els.compareDock.innerHTML = '';
  }
  els.versionsList.innerHTML = d
    ? UI.versionsHTML(d, { previewId: state.previewId, compareIds: ids, flashId: state.flashId })
    : '<div class="versions-empty">还没有作品。导入后，每次编辑与对话修改都会生成一个可回退的版本。</div>';
}

function scrollReelToSelected() {
  if (!els.reel) return;
  const cell = els.reel.querySelector('.reel__cell.is-preview') || els.reel.querySelector('.reel__cell.is-active');
  if (!cell) return;
  const left = cell.offsetLeft - Math.max(0, (els.reel.clientWidth - cell.offsetWidth) / 2);
  try {
    els.reel.scrollTo({ left, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  } catch {
    els.reel.scrollLeft = left;
  }
}

function renderReel() {
  const d = state.detail;
  if (d) {
    els.reel.innerHTML = UI.reelHTML(d, {
      previewId: state.previewId,
      compareIds: state.compare,
      flashId: state.flashId,
    });
    els.reelMeta.innerHTML = UI.reelMetaHTML(d, { previewId: state.previewId });
    requestAnimationFrame(scrollReelToSelected);
  } else {
    els.reel.innerHTML = '<button class="reel__cell reel__cell--add" type="button" role="listitem" data-action="open-import" aria-label="导入新作品"><span class="reel__addplus">＋</span><span class="reel__addt">导入新作品</span></button>';
    els.reelMeta.textContent = '—';
  }
}

function scheduleFlashClear() {
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => {
    state.flashId = '';
    renderVersions();
    renderReel();
  }, 2300);
}

// ── 渲染：编辑表单 ────────────────────────────────────────────────────
function markSwatch(hex) {
  const norm = F.normalizeHex(hex);
  els.swatches.querySelectorAll('.swatch').forEach((b) => {
    const on = b.dataset.swatch === norm;
    b.classList.toggle('is-active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function syncRefs() {
  const d = state.detail;
  const refs = (d && d.refs) || [];
  const names = refs.map((r) => (typeof r === 'string' ? r : r.name)).filter(Boolean);
  if (!names.includes(state.selectedRef)) {
    state.selectedRef = names.find((n) => /^front\.(png|jpe?g)$/i.test(n)) || names[0] || '';
  }
  els.refs.innerHTML = UI.refsHTML(refs, state.selectedRef);
  wireImages(els.refs);
  if (state.selectedRef) {
    els.refHint.textContent = `当前选中 ${state.selectedRef}；点击「投影选中参考图」把正面图投到模型表面。`;
  } else {
    els.refHint.textContent = '选择一张参考图，或上传 PNG / JPG（≤ 8 MB）。';
  }
  els.btnTextureRef.disabled = !d || Boolean(state.busy) || !state.selectedRef;
}

function syncEdit() {
  const d = state.detail;
  if (!d) {
    els.editEmpty.hidden = false;
    els.editForm.disabled = true;
    els.refs.innerHTML = '';
    els.btnTextureRef.disabled = true;
    return;
  }
  els.editEmpty.hidden = true;
  const v = activeVersion(d);
  const m = (v && v.metrics) || {};
  const dims = F.dimsOf(m);
  const faces = F.facesOf(m);
  const mat = F.materialOf(m);

  els.inHeight.value = dims.h != null ? F.fmtNum(dims.h, 1) : '';
  els.inHeight.placeholder = dims.h != null ? F.fmtNum(dims.h, 1) : '60';
  els.hintHeight.textContent = dims.h != null ? F.fmtMm(dims.h) : '—';
  els.inFaces.placeholder = faces != null ? String(Math.max(100, Math.round(faces / 4))) : '20000';
  els.hintFaces.textContent = faces != null ? F.fmtInt(faces) : '—';
  if (els.inTrim.value === '') els.inTrim.value = '8';
  if (els.inScale.value === '') els.inScale.placeholder = '1.20';
  if (els.inRatio.value === '') els.inRatio.placeholder = '0.50';

  els.inColor.value = mat.color;
  els.inHex.value = mat.color;
  els.inMetal.value = String(mat.metallic);
  els.inRough.value = String(mat.roughness);
  els.outMetal.textContent = F.fmtNum(mat.metallic, 2);
  els.outRough.textContent = F.fmtNum(mat.roughness, 2);
  els.swatches.innerHTML = UI.swatchesHTML(mat.color);
  if (document.activeElement !== els.inTitle) els.inTitle.value = d.title || '';
  syncRefs();
}

// ── 渲染：对话 ────────────────────────────────────────────────────────
function renderAttachment() {
  const att = state.attachment;
  els.attachPreview.hidden = !att;
  if (!att) { els.attachPreview.innerHTML = ''; return; }
  els.attachPreview.innerHTML = `<img src="${att.dataUrl}" alt="待发送附件"><span class="name">${F.escapeHTML(att.filename)} · ${F.fmtBytes(att.size)}</span><button class="rm" type="button" data-attach-remove aria-label="移除附件" title="移除附件">${icon('x', 11)}</button>`;
}

function autoGrow() {
  const ta = els.chatInput;
  if (!ta) return;
  ta.style.height = 'auto';
  const h = Math.min(132, Math.max(54, ta.scrollHeight));
  ta.style.height = `${h}px`;
}

function applyComposerState() {
  if (!els.chatInput) return;
  const hasProject = Boolean(state.detail);
  const locked = !hasProject || Boolean(state.busy) || state.chatPending;
  els.chatInput.disabled = locked;
  els.btnAttach.disabled = locked;
  const hasText = Boolean(els.chatInput.value.trim());
  els.btnSend.disabled = locked || (!hasText && !state.attachment);
  els.chatChips.querySelectorAll('.chip').forEach((c) => { c.disabled = locked; });
  els.composerNote.hidden = hasProject;
  els.composer.classList.toggle('is-disabled', !hasProject);
}

function renderChat({ scroll = false } = {}) {
  const pid = state.currentId;
  const msgs = pid ? chatFor(pid) : [];
  els.chatMessages.innerHTML = UI.chatMessagesHTML(msgs, { pending: state.chatPending });
  if (scroll) {
    requestAnimationFrame(() => { els.chatScroll.scrollTop = els.chatScroll.scrollHeight; });
  }
  applyComposerState();
}

// ── 渲染：抽屉 / 控件 / Tab ───────────────────────────────────────────
function renderDrawerSources() {
  if (!els.sourcesList) return;
  const busyEmpty = state.sourcesLoading && !state.sources.length;
  els.sourcesList.innerHTML = UI.sourcesHTML(state.sources, {
    loading: busyEmpty,
    error: state.sourcesError || '',
  });
  wireImages(els.sourcesList);
  if (state.sourcesLoading) {
    els.sourcesCount.textContent = '正在扫描来源…';
  } else if (state.sourcesError) {
    els.sourcesCount.textContent = '来源读取失败';
  } else {
    const projectCount = state.sources.filter((s) => s.kind === 'project').length;
    const galleryCount = state.sources.length - projectCount;
    els.sourcesCount.innerHTML = `共 <b>${state.sources.length}</b> 个来源 · 旧项目 ${projectCount} · 作品集 ${galleryCount}`;
  }
  els.btnRefreshSources.disabled = state.sourcesLoading;
}

function syncControls() {
  const busy = Boolean(state.busy);
  const pending = Boolean(state.chatPending);
  const has = Boolean(state.detail);
  document.body.classList.toggle('is-busy', busy);
  if (els.editForm) {
    els.editForm.disabled = !has || busy;
    els.editForm.hidden = !has;
  }
  els.stageProgress.classList.toggle('is-on', busy || state.stageMode === 'loading');
  els.btnImport.disabled = busy;
  els.btnImportSide.disabled = busy;
  els.btnImportEdit.disabled = busy;
  els.btnRefreshWorks.disabled = busy || state.projectsLoading;
  els.btnGlb.disabled = !has || busy;
  els.btnStl.disabled = !has || busy;
  els.btnReset.disabled = !(viewport && viewport.hasModel) || busy;
  els.btnTextureRef.disabled = !has || busy || !state.selectedRef;
  els.btnRestorePreview.disabled = busy;
  els.btnExitPreview.disabled = busy;
  els.btnDrawerClose.disabled = false;
  applyComposerState();
  if (pending) els.btnSend.disabled = true;
}

function syncTabsInk() {
  const active = document.querySelector('.tab.is-active');
  if (!active || !els.tabsInk) return;
  els.tabsInk.style.width = `${active.offsetWidth}px`;
  els.tabsInk.style.transform = `translateX(${active.offsetLeft}px)`;
}

function setTab(tab) {
  if (!['edit', 'chat', 'versions'].includes(tab)) return;
  if (state.tab === tab) {
    if (tab === 'chat') renderChat({ scroll: true });
    return;
  }
  state.tab = tab;
  tabs.forEach((btn) => {
    const on = btn.dataset.tab === tab;
    btn.classList.toggle('is-active', on);
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
    btn.tabIndex = on ? 0 : -1;
  });
  panels.forEach((p) => { p.hidden = p.dataset.panel !== tab; });
  syncTabsInk();
  if (tab === 'chat') {
    renderChat({ scroll: true });
    setTimeout(() => { if (!els.chatInput.disabled) els.chatInput.focus(); }, 80);
  } else if (tab === 'versions') {
    renderVersions();
  }
  syncControls();
}

function renderAll() {
  renderTopbar();
  renderWorks();
  renderStage();
  renderVersions();
  renderReel();
  renderChat();
  syncControls();
  syncTabsInk();
}

// ── 数据：detail / 作品 / 模型 ───────────────────────────────────────
function applyDetail(detail, { resetPreview = true } = {}) {
  if (!detail) return;
  state.detail = detail;
  state.currentId = detail.id;
  saveProject(detail.id);
  if (resetPreview) state.previewId = null;
  const versions = detail.versions || [];
  if (state.previewId && !versions.some((v) => v.id === state.previewId)) state.previewId = null;
  if (state.compare.length) state.compare = state.compare.filter((id) => versions.some((v) => v.id === id));
  const summary = summaryFromDetail(detail);
  const idx = state.projects.findIndex((p) => p.id === detail.id);
  if (idx >= 0) state.projects[idx] = { ...state.projects[idx], ...summary };
  else state.projects.unshift(summary);
  syncEdit();
  renderAll();
}

function updateLoadingProgress(pct) {
  const info = state.loadingInfo;
  if (!info || state.stageMode !== 'loading') return;
  info.percent = pct;
  const bar = els.stageState.querySelector('.state__bar i');
  if (bar) bar.style.width = `${pct}%`;
  const sub = els.stageState.querySelector('.state__text');
  if (sub) sub.textContent = `${info.sub} · ${pct}%`;
}

async function loadModelFor(version) {
  if (!state.detail) return;
  if (!viewport) {
    state.stageMode = 'no-webgl';
    state.modelState = 'idle';
    state.loadingInfo = null;
    renderStage();
    syncControls();
    return;
  }
  if (!version || !version.urls || !version.urls.glb) {
    state.stageMode = 'model-error';
    state.modelError = '该版本没有可用的 GLB 文件地址';
    state.loadingInfo = null;
    renderStage();
    syncControls();
    return;
  }
  const seq = ++modelSeq;
  const pid = state.currentId;
  state.modelState = 'loading';
  state.stageMode = 'loading';
  state.modelError = '';
  state.loadingInfo = {
    title: `正在载入 ${version.id} 模型`,
    sub: `${state.detail.title || state.detail.id} · ${F.fmtBytes(version.metrics && version.metrics.files ? version.metrics.files.glb_bytes : 0)} · Y-up GLB`,
    percent: 0,
  };
  renderStage();
  syncControls();
  try {
    const ok = await viewport.load(version.urls.glb, {
      onProgress: (pct) => {
        if (seq !== modelSeq || state.currentId !== pid) return;
        updateLoadingProgress(pct);
      },
    });
    if (!ok || seq !== modelSeq || state.currentId !== pid) return;
    state.modelState = 'ready';
    state.stageMode = 'ready';
    state.loadingInfo = null;
    state.modelError = '';
    renderStage();
    syncControls();
  } catch (err) {
    if (seq !== modelSeq || state.currentId !== pid) return;
    state.modelState = 'error';
    state.stageMode = 'model-error';
    state.modelError = errorMessage(err);
    state.loadingInfo = null;
    renderStage();
    syncControls();
    UI.toast('err', '模型加载失败', `${version.id} · ${state.modelError}`);
  }
}

async function selectProject(id, { initial = false, force = false } = {}) {
  if (!id || state.busy || state.chatPending) return;
  if (!force && id === state.currentId && state.detail && state.detail.id === id && state.stageMode !== 'project-error') return;
  const seq = ++projectSeq;
  const summary = state.projects.find((p) => p.id === id);
  state.currentId = id;
  state.pendingTitle = summary ? (summary.title || id) : id;
  state.detail = null;
  state.previewId = null;
  state.compare = [];
  state.flashId = '';
  state.projectError = '';
  state.modelError = '';
  state.loadingInfo = { title: '正在打开作品', sub: `${state.pendingTitle} · 读取版本与参考图…` };
  state.stageMode = 'loading';
  saveProject(id);
  renderWorks();
  renderStage();
  syncControls();
  await new Promise((resolve) => requestAnimationFrame(() => resolve()));
  try {
    const data = await api.project(id);
    if (seq !== projectSeq || state.currentId !== id) return;
    const detail = data && data.project;
    if (!detail) throw new Error('响应里缺少作品数据');
    applyDetail(detail, { resetPreview: true });
    state.pendingTitle = '';
    if (!viewport) {
      state.stageMode = 'no-webgl';
      syncEdit();
      renderStage();
      syncControls();
      return;
    }
    const v = displayedVersion();
    if (v) {
      await loadModelFor(v);
    } else {
      state.stageMode = 'model-error';
      state.modelError = '作品里还没有可预览的版本';
      renderStage();
      syncControls();
    }
  } catch (err) {
    if (seq !== projectSeq || state.currentId !== id) return;
    state.detail = null;
    state.stageMode = 'project-error';
    state.projectError = errorMessage(err);
    syncEdit();
    renderStage();
    syncControls();
  }
}

async function refreshWorks(button = null) {
  if (state.busy || state.chatPending) return;
  if (button) button.classList.add('is-busy');
  state.projectsLoading = true;
  renderWorks();
  syncControls();
  try {
    const data = await api.projects();
    state.projects = Array.isArray(data.projects) ? data.projects : [];
    state.projectsLoading = false;
    state.online = true;
    if (!state.health) { try { state.health = await api.health(); } catch { /* ignore */ } }
    renderWorks();
    if (!state.projects.length) {
      state.currentId = '';
      state.detail = null;
      state.previewId = null;
      state.compare = [];
      state.flashId = '';
      state.pendingTitle = '';
      if (viewport) viewport.disposeModel();
      state.stageMode = viewport ? 'empty' : 'no-webgl-empty';
      syncEdit();
      renderAll();
      if (!state.sourcesLoaded || state.sourcesError) loadSources({ forEmpty: true });
      updateStatus();
      return;
    }
    const target = state.projects.find((p) => p.id === state.currentId) || state.projects[0];
    await selectProject(target.id, { initial: true, force: true });
  } catch (err) {
    state.projectsLoading = false;
    renderWorks();
    if (!state.booted) {
      state.stageMode = 'boot-error';
      state.bootError = errorMessage(err);
      renderStage();
      syncControls();
      scheduleBootRetry();
    } else {
      UI.toast('err', '刷新作品目录失败', errorMessage(err));
    }
  } finally {
    state.projectsLoading = false;
    if (button) button.classList.remove('is-busy');
    syncControls();
  }
}

async function loadSources({ forEmpty = false, silent = false } = {}) {
  if (state.sourcesLoading) return;
  state.sourcesLoading = true;
  if (!silent) state.sourcesError = '';
  if (state.stageMode === 'empty' && forEmpty) renderStage();
  renderDrawerSources();
  try {
    const data = await api.sources();
    state.sources = Array.isArray(data.sources) ? data.sources : [];
    state.sourcesLoaded = true;
    state.sourcesError = '';
  } catch (err) {
    state.sourcesError = errorMessage(err);
  } finally {
    state.sourcesLoading = false;
    if (state.stageMode === 'empty') renderStage();
    renderDrawerSources();
  }
}

// ── 健康检查 / 启动 ──────────────────────────────────────────────────
function scheduleBootRetry() {
  if (bootRetryTimer) return;
  bootRetryTimer = setTimeout(() => {
    bootRetryTimer = 0;
    if (!state.online || !state.booted) checkHealth();
  }, 4000);
}

async function connectAndLoad() {
  state.projectsLoading = true;
  renderWorks();
  let list;
  try {
    const data = await api.projects();
    list = Array.isArray(data.projects) ? data.projects : [];
  } catch (err) {
    state.projectsLoading = false;
    state.booted = false;
    state.stageMode = 'boot-error';
    state.bootError = errorMessage(err);
    renderWorks();
    renderStage();
    syncControls();
    scheduleBootRetry();
    return;
  }
  state.projects = list;
  state.projectsError = '';
  state.projectsLoading = false;
  state.booted = true;
  renderWorks();
  if (state.projects.length) {
    const saved = readSavedProject();
    const target = state.projects.find((p) => p.id === saved) || state.projects[0];
    await selectProject(target.id, { initial: true, force: true });
    loadSources({ silent: true });
  } else {
    state.currentId = '';
    state.detail = null;
    state.previewId = null;
    state.compare = [];
    state.pendingTitle = '';
    state.stageMode = viewport ? 'empty' : 'no-webgl-empty';
    syncEdit();
    renderAll();
    loadSources({ forEmpty: true });
  }
}

async function checkHealth() {
  if (healthChecking) return;
  healthChecking = true;
  try {
    const h = await api.health();
    if (!h || !h.ok) throw new Error('健康检查未通过');
    const wasOnline = state.online;
    state.online = true;
    state.health = h;
    state.healthChecked = true;
    clearTimeout(bootRetryTimer);
    bootRetryTimer = 0;
    updateStatus();
    if (!state.booted) {
      await connectAndLoad();
    } else if (!wasOnline) {
      await refreshWorks();
    }
  } catch (err) {
    state.online = false;
    state.healthChecked = true;
    if (!state.booted || state.stageMode === 'boot') {
      state.stageMode = 'boot-error';
      state.bootError = '请确认套件后端已启动：python tools/suite_server.py · 127.0.0.1:7870';
      state.booted = false;
      renderStage();
      syncControls();
      scheduleBootRetry();
    } else {
      updateStatus();
    }
  } finally {
    healthChecking = false;
  }
}

async function retryBoot() {
  if (state.busy || state.chatPending) return;
  clearTimeout(bootRetryTimer);
  bootRetryTimer = 0;
  const wasBooted = state.booted;
  if (!wasBooted || !state.online) {
    state.stageMode = 'boot';
    state.bootError = '';
    renderStage();
    syncControls();
  }
  await checkHealth();
  if (state.booted && state.online && wasBooted) {
    await refreshWorks();
  }
}

// ── 操作：opus ───────────────────────────────────────────────────────
function setBusy(busy) {
  if (state.busy && state.busy.button) state.busy.button.classList.remove('is-busy');
  if (state.busy && state.busy.button) state.busy.button.removeAttribute('aria-busy');
  state.busy = busy;
  if (busy && busy.button) {
    busy.button.classList.add('is-busy');
    busy.button.setAttribute('aria-busy', 'true');
  }
  syncControls();
}

function invalidInput(input, message) {
  UI.toast('err', '输入有误', message);
  if (input) {
    try { input.focus(); if (input.select) input.select(); } catch { /* ignore */ }
  }
}

function numFrom(input, { min, max, integer = false, label = '数值' } = {}) {
  const raw = String(input.value == null ? '' : input.value).trim();
  if (raw === '') { invalidInput(input, `请填写${label}`); return null; }
  const n = Number(raw);
  if (!Number.isFinite(n)) { invalidInput(input, `${label}需要是数字`); return null; }
  if (integer && Math.abs(n - Math.round(n)) > 1e-9) { invalidInput(input, `${label}需要是整数`); return null; }
  if (min != null && n < min) { invalidInput(input, `${label}不能小于 ${min}`); return null; }
  if (max != null && n > max) { invalidInput(input, `${label}不能大于 ${max}`); return null; }
  return n;
}

async function runOp(op, params, { label = '执行操作', button = null, successTitle = '' } = {}) {
  if (state.busy || state.chatPending) return;
  const pid = state.currentId;
  const detail = state.detail;
  if (!pid || !detail) {
    UI.toast('info', '还没有作品', '先导入或选择一件作品，再动手编辑。');
    return;
  }
  setBusy({ kind: 'op', label, button });
  try {
    const data = await api.op(pid, op, params);
    setBusy(null);
    if (state.currentId !== pid) {
      UI.toast('ok', successTitle || `${label}完成`, data.message || '');
      return;
    }
    const newId = typeof data.version === 'string' ? data.version : (data.version && data.version.id) || (data.project && data.project.active_version) || '';
    state.flashId = newId;
    applyDetail(data.project, { resetPreview: true });
    scheduleFlashClear();
    const v = displayedVersion();
    if (v) await loadModelFor(v);
    const msg = [data.message || '', newId ? `新版本 ${newId}` : ''].filter(Boolean).join(' · ');
    UI.toast('ok', successTitle || `${label}完成`, msg);
  } catch (err) {
    setBusy(null);
    UI.toast('err', `${label}失败`, errorMessage(err));
  }
}

async function restoreVersion(vid, button = null) {
  if (state.busy || state.chatPending) return;
  const d = state.detail;
  if (!d) return;
  if (d.active_version === vid) {
    UI.toast('info', '已是当前版本', `${vid} 就是当前生效版本，无需回退。`);
    return;
  }
  const pid = state.currentId;
  setBusy({ kind: 'restore', label: `回退到 ${vid}`, button });
  try {
    const data = await api.restore(pid, vid);
    setBusy(null);
    if (state.currentId !== pid) return;
    const detail = data.project || { ...d, active_version: vid };
    state.flashId = vid;
    applyDetail(detail, { resetPreview: true });
    scheduleFlashClear();
    const v = displayedVersion();
    if (v) await loadModelFor(v);
    UI.toast('ok', `已回退到 ${vid}`, `当前生效版本切换为 ${vid}；历史版本仍保留，可随时再切回。`);
  } catch (err) {
    setBusy(null);
    UI.toast('err', '回退失败', errorMessage(err));
  }
}

function previewVersion(vid) {
  if (state.busy || state.chatPending) return;
  const d = state.detail;
  if (!d) return;
  const versions = d.versions || [];
  if (!versions.some((v) => v.id === vid)) return;
  const next = vid === d.active_version ? null : vid;
  if (next === state.previewId) return;
  state.previewId = next;
  renderTopbar();
  renderStage();
  renderVersions();
  renderReel();
  syncControls();
  const v = displayedVersion();
  if (v) loadModelFor(v);
}

function toggleCompare(vid) {
  if (state.busy || state.chatPending || !state.detail) return;
  const cur = state.compare.slice();
  if (cur.includes(vid)) {
    state.compare = cur.filter((x) => x !== vid);
  } else if (cur.length >= 2) {
    state.compare = [cur[1], vid];
  } else {
    state.compare = [...cur, vid];
  }
  renderVersions();
  renderReel();
  syncControls();
}

function clearCompare() {
  state.compare = [];
  renderVersions();
  renderReel();
}

async function downloadVersion(kind, button = null) {
  if (state.busy) return;
  const d = state.detail;
  const v = displayedVersion();
  if (!d || !v || !v.urls) {
    UI.toast('info', '没有可下载的模型', '先导入或选择一件作品。');
    return;
  }
  const url = kind === 'glb' ? v.urls.glb : v.urls.stl;
  if (!url) {
    UI.toast('err', '缺少文件地址', `${v.id} 没有 ${kind.toUpperCase()} 文件地址`);
    return;
  }
  const base = String(d.title || d.id).replace(/[\\/:*?"<>|\s]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || d.id;
  const filename = `${base}-${v.id}.${kind}`;
  if (button) button.classList.add('is-busy');
  try {
    const { bytes } = await api.download(url, filename);
    UI.toast('ok', `${kind.toUpperCase()} 已开始下载`, `${filename} · ${F.fmtBytes(bytes)}${kind === 'stl' ? ' · mm / Z-up' : ' · Y-up'}`);
  } catch (err) {
    UI.toast('err', '下载失败', errorMessage(err));
  } finally {
    if (button) button.classList.remove('is-busy');
  }
}

// ── 操作：导入 ───────────────────────────────────────────────────────
function openDrawer() {
  if (state.busy || state.drawerOpen) return;
  lastFocus = document.activeElement;
  state.drawerOpen = true;
  els.importDrawer.hidden = false;
  document.body.classList.add('drawer-open');
  renderDrawerSources();
  setTimeout(() => { if (els.btnDrawerClose) els.btnDrawerClose.focus(); }, 40);
  loadSources();
}

function closeDrawer() {
  if (!state.drawerOpen) return;
  state.drawerOpen = false;
  els.importDrawer.hidden = true;
  document.body.classList.remove('drawer-open');
  if (lastFocus && document.contains(lastFocus)) {
    try { lastFocus.focus(); } catch { /* ignore */ }
  }
  lastFocus = null;
}

async function importSource(sourceId, button = null) {
  if (!sourceId || state.busy || state.chatPending) return;
  const src = state.sources.find((s) => s.id === sourceId);
  const label = src ? String(src.label || src.name || sourceId).replace(/^(旧项目|作品集)\s*·\s*/, '') : sourceId;
  const card = button ? button.closest('.source') : null;
  if (card) card.classList.add('is-importing');
  setBusy({ kind: 'import', label: `导入 ${label}`, button });
  try {
    const data = await api.importSource(sourceId, '');
    setBusy(null);
    if (card) card.classList.remove('is-importing');
    const detail = data && data.project;
    if (!detail) throw new Error('导入响应缺少作品数据');
    const summary = summaryFromDetail(detail);
    state.projects = [summary, ...state.projects.filter((p) => p.id !== detail.id)];
    state.previewId = null;
    state.compare = [];
    state.selectedRef = '';
    state.pendingTitle = '';
    state.flashId = '';
    closeDrawer();
    applyDetail(detail, { resetPreview: true });
    if (state.tab === 'chat') renderChat({ scroll: true });
    const v = displayedVersion();
    if (v) await loadModelFor(v);
    else { state.stageMode = viewport ? 'ready' : 'no-webgl'; renderStage(); }
    UI.toast('ok', `已导入「${detail.title || detail.id}」`, data.message || `初始版本 ${detail.active_version}，可开始编辑。`);
  } catch (err) {
    setBusy(null);
    if (card) card.classList.remove('is-importing');
    UI.toast('err', '导入失败', errorMessage(err));
  }
}

// ── 操作：对话 ───────────────────────────────────────────────────────
function pickAttachment(file) {
  if (!file) return;
  const isImage = /^image\/(png|jpeg|webp)$/i.test(file.type || '') || /\.(png|jpe?g|webp)$/i.test(file.name || '');
  if (!isImage) { UI.toast('err', '不支持的附件', '请选择 PNG / JPG / WebP 图片。'); return; }
  if (file.size > 8 * 1024 * 1024) {
    UI.toast('err', '图片过大', `单张图片需 ≤ 8 MB（当前 ${F.fmtBytes(file.size)}）。`);
    return;
  }
  return readFileAsDataURL(file).then((dataUrl) => {
    const comma = dataUrl.indexOf(',');
    if (comma < 0) throw new Error('无法读取图片数据');
    state.attachment = {
      dataUrl,
      base64: dataUrl.slice(comma + 1),
      filename: file.name || 'upload.png',
      size: file.size,
    };
    renderAttachment();
    applyComposerState();
    if (state.tab !== 'chat') setTab('chat');
  }).catch((err) => {
    UI.toast('err', '读取附件失败', errorMessage(err));
  });
}

async function sendChat(textOverride) {
  if (state.busy || state.chatPending) return;
  const pid = state.currentId;
  if (!pid || !state.detail) {
    UI.toast('info', '还没有作品', '先导入或选择一件作品，再与 Agent 对话。');
    return;
  }
  const att = state.attachment;
  let text = textOverride != null ? String(textOverride) : els.chatInput.value;
  text = text.trim();
  if (!text && !att) {
    UI.toast('info', '还没有内容', '输入一句修改指令，或附加一张图片。');
    els.chatInput.focus();
    return;
  }
  if (text.length > 1000) {
    UI.toast('err', '指令过长', '请控制在 1000 字以内。');
    return;
  }
  const msgs = chatFor(pid);
  msgs.push({
    role: 'user',
    text: text || '（图片附件）',
    image: att ? att.dataUrl : '',
    filename: att ? att.filename : '',
    time: new Date(),
  });
  state.chatPending = true;
  els.chatInput.value = '';
  autoGrow();
  state.attachment = null;
  renderAttachment();
  renderChat({ scroll: true });
  syncControls();

  const payload = { text: text || '用上传的图片做投影贴图' };
  if (att) {
    payload.image_base64 = att.base64;
    payload.filename = att.filename;
  }
  try {
    const data = await api.agent(pid, payload);
    const reply = (data && (data.reply || data.error)) || (data && data.ok ? '已完成修改。' : '没有识别到可执行的修改。');
    const plan = Array.isArray(data && data.plan) ? data.plan : [];
    const versions = Array.isArray(data && data.versions) ? data.versions : [];
    const warnings = Array.isArray(data && data.warnings) ? data.warnings : [];
    msgs.push({
      role: 'agent',
      text: reply,
      plan,
      versions,
      warnings,
      error: !(data && data.ok),
      time: new Date(),
    });
    if (data && data.project && state.currentId === pid) {
      const before = (state.detail && state.detail.versions ? state.detail.versions.length : 0);
      const newIds = versions.map((v) => (typeof v === 'string' ? v : v.id)).filter(Boolean);
      const after = (data.project.versions || []).length;
      const changed = Boolean(newIds.length || after > before);
      if (changed) {
        state.flashId = newIds[newIds.length - 1] || data.project.active_version || '';
        applyDetail(data.project, { resetPreview: true });
        scheduleFlashClear();
        const v = displayedVersion();
        if (v) await loadModelFor(v);
        const warn = warnings.length ? ` · 有 ${warnings.length} 条提醒` : '';
        UI.toast(data.ok ? 'ok' : 'info', data.ok ? `Agent 完成 ${newIds.length || 1} 步修改` : 'Agent 部分完成', `已自动预览 ${state.detail.active_version}${warn}`);
      } else {
        applyDetail(data.project, { resetPreview: false });
        if (!data.ok) UI.toast('err', 'Agent 未能完成修改', reply);
      }
    } else if (!(data && data.ok)) {
      UI.toast('err', 'Agent 未能完成修改', reply);
    } else {
      UI.toast('ok', 'Agent 已回复', reply);
    }
  } catch (err) {
    const msg = errorMessage(err);
    msgs.push({ role: 'agent', text: `这次修改没有完成：${msg}`, error: true, time: new Date() });
    UI.toast('err', '对话请求失败', msg);
  } finally {
    state.chatPending = false;
    renderChat({ scroll: true });
    syncControls();
    if (state.tab === 'chat' && !els.chatInput.disabled) els.chatInput.focus();
  }
}

// ── 编辑动作 ─────────────────────────────────────────────────────────
function onHeight() {
  const n = numFrom(els.inHeight, { min: 0.5, max: 2000, label: '目标高度' });
  if (n == null) return;
  runOp('mesh.resize', { height_mm: Number(n.toFixed(2)) }, { label: '高度缩放', button: els.btnHeight, successTitle: '高度缩放完成' });
}
function onScale() {
  const n = numFrom(els.inScale, { min: 0.1, max: 10, label: '等比倍数' });
  if (n == null) return;
  runOp('mesh.resize', { scale: Number(n.toFixed(4)) }, { label: '等比缩放', button: els.btnScale, successTitle: '等比缩放完成' });
}
function onAutoTrim() {
  runOp('mesh.trim_base', { auto: true, fallback_mm: 6 }, { label: '自动切底', button: els.btnAutoTrim, successTitle: '自动切底完成' });
}
function onTrim() {
  const n = numFrom(els.inTrim, { min: 0.5, max: 500, label: '切底厚度' });
  if (n == null) return;
  runOp('mesh.trim_base', { bottom_mm: Number(n.toFixed(2)) }, { label: `切掉底部 ${F.fmtNum(n, 1)} mm`, button: els.btnTrim, successTitle: '切底完成' });
}
function onFaces() {
  const n = numFrom(els.inFaces, { min: 100, max: 2000000, label: '目标面数' });
  if (n == null) return;
  runOp('mesh.decimate', { target_faces: Math.round(n) }, { label: `减面到 ${F.fmtInt(n)} 面`, button: els.btnFaces, successTitle: '减面完成' });
}
function onRatio() {
  const n = numFrom(els.inRatio, { min: 0.01, max: 0.99, label: '保留比例' });
  if (n == null) return;
  runOp('mesh.decimate', { ratio: Number(n.toFixed(3)) }, { label: `按比例减面 ×${F.fmtNum(n, 2)}`, button: els.btnRatio, successTitle: '减面完成' });
}
function onMaterial() {
  const hex = F.normalizeHex(els.inHex.value) || F.normalizeHex(els.inColor.value);
  if (!hex) { invalidInput(els.inHex, '颜色格式需为 #RRGGBB，例如 #e5484d'); return; }
  const metallic = Math.max(0, Math.min(1, Number(els.inMetal.value) || 0));
  const roughness = Math.max(0, Math.min(1, Number(els.inRough.value) || 0));
  els.inHex.value = hex;
  els.inColor.value = hex;
  runOp('mesh.set_material', { color: hex, metallic: Number(metallic.toFixed(2)), roughness: Number(roughness.toFixed(2)) }, {
    label: '应用材质', button: els.btnMaterial, successTitle: '材质已更新',
  });
}
function onTextureRef() {
  if (!state.selectedRef) { UI.toast('info', '还没有选中参考图', '先在参考图里选一张。'); return; }
  runOp('mesh.set_texture', { image_ref: state.selectedRef }, {
    label: `投影参考图 ${state.selectedRef}`, button: els.btnTextureRef, successTitle: '贴图已应用',
  });
}
function onRename() {
  const title = els.inTitle.value.trim();
  if (!title) { invalidInput(els.inTitle, '请填写新的作品名称'); return; }
  if (title.length > 60) { invalidInput(els.inTitle, '作品名称不能超过 60 个字'); return; }
  runOp('mesh.rename', { title }, { label: '重命名', button: els.btnRename, successTitle: '已重命名' });
}

// ── 全局动作 / 键盘 ──────────────────────────────────────────────────
function handleAction(action) {
  switch (action) {
    case 'open-import':
      openDrawer();
      break;
    case 'retry-boot':
      retryBoot();
      break;
    case 'retry-project': {
      const id = state.currentId || (state.projects[0] && state.projects[0].id);
      if (id) selectProject(id, { lazy: false, initial: true, force: true });
      else retryBoot();
      break;
    }
    case 'retry-model': {
      const v = displayedVersion();
      if (v) loadModelFor(v);
      break;
    }
    case 'retry-sources':
      loadSources();
      break;
    default:
      break;
  }
}

function onDocumentClick(event) {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const imp = target.closest('[data-import]');
  if (imp) {
    event.preventDefault();
    if (imp.disabled || state.busy) return;
    importSource(imp.dataset.import, imp);
    return;
  }
  const act = target.closest('[data-action]');
  if (act) {
    event.preventDefault();
    if (act.disabled) return;
    handleAction(act.dataset.action);
    return;
  }
  if (target.closest('[data-drawer-close]')) {
    closeDrawer();
    return;
  }
  const chip = target.closest('[data-chip]');
  if (chip) {
    if (chip.disabled || state.busy || state.chatPending) return;
    sendChat(chip.dataset.chip);
    return;
  }
  if (target.closest('[data-attach-remove]')) {
    state.attachment = null;
    renderAttachment();
    applyComposerState();
  }
}

function onDocKeydown(event) {
  if (event.key === 'Escape') {
    if (state.drawerOpen) { event.preventDefault(); closeDrawer(); return; }
    const d = state.detail;
    if (d && state.previewId && !state.busy) {
      event.preventDefault();
      previewVersion(d.active_version);
      return;
    }
  }
  if (event.key === 'Tab' && state.drawerOpen) {
    const panel = els.importDrawer.querySelector('.drawer__panel');
    if (!panel) return;
    const focusables = Array.from(panel.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'))
      .filter((el) => !el.disabled && el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    return;
  }
  if (event.key === 'r' || event.key === 'R') {
    const t = event.target;
    const typing = t instanceof Element && (t.matches('input, textarea, select, [contenteditable="true"]') || t.closest('[contenteditable="true"]'));
    if (typing || event.ctrlKey || event.metaKey || event.altKey || state.drawerOpen) return;
    if (viewport && viewport.hasModel && !state.busy) {
      event.preventDefault();
      viewport.resetView();
    }
  }
}

// ── 事件绑定 ─────────────────────────────────────────────────────────
function bindEvents() {
  document.addEventListener('click', onDocumentClick);
  document.addEventListener('keydown', onDocKeydown);

  els.btnImport.addEventListener('click', openDrawer);
  els.btnImportSide.addEventListener('click', openDrawer);
  els.btnImportEdit.addEventListener('click', openDrawer);
  els.btnDrawerClose.addEventListener('click', closeDrawer);
  els.btnRefreshSources.addEventListener('click', () => { if (!state.sourcesLoading && !state.busy) loadSources(); });
  els.btnRefreshWorks.addEventListener('click', () => refreshWorks(els.btnRefreshWorks));
  els.svcStatus.addEventListener('click', () => { if (!state.busy) checkHealth(); });

  // tabs
  tabs.forEach((btn) => {
    btn.addEventListener('click', () => setTab(btn.dataset.tab));
    btn.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Home' && e.key !== 'End') return;
      e.preventDefault();
      const idx = tabs.indexOf(btn);
      let next = idx;
      if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
      else if (e.key === 'Home') next = 0;
      else next = tabs.length - 1;
      tabs[next].focus();
      setTab(tabs[next].dataset.tab);
    });
  });

  // 作品列表
  els.worksList.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-work]');
    if (!btn || btn.disabled) return;
    if (state.busy || state.chatPending) return;
    selectProject(btn.dataset.work);
  });

  // 视口工具
  els.btnReset.addEventListener('click', () => { if (viewport && viewport.hasModel) viewport.resetView(); });
  els.btnGlb.addEventListener('click', () => downloadVersion('glb', els.btnGlb));
  els.btnStl.addEventListener('click', () => downloadVersion('stl', els.btnStl));
  els.btnRestorePreview.addEventListener('click', () => {
    if (state.previewId) restoreVersion(state.previewId, els.btnRestorePreview);
  });
  els.btnExitPreview.addEventListener('click', () => {
    const d = state.detail;
    if (d) previewVersion(d.active_version);
  });

  // 版本面板 & 对比
  els.versionsList.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-act]');
    if (!btn || btn.disabled) return;
    if (state.busy || state.chatPending) return;
    const act = btn.dataset.act;
    if (act === 'compare') toggleCompare(btn.dataset.vid);
    else if (act === 'preview' || act === 'preview-version') previewVersion(btn.dataset.vid);
    else if (act === 'restore') restoreVersion(btn.dataset.vid, btn);
    else if (act === 'clear-compare') clearCompare();
  });
  els.compareDock.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-act]');
    if (!btn || btn.disabled) return;
    if (state.busy || state.chatPending) return;
    const act = btn.dataset.act;
    if (act === 'preview-version') previewVersion(btn.dataset.vid);
    else if (act === 'clear-compare') clearCompare();
  });

  // 胶片条
  els.reel.addEventListener('click', (e) => {
    const cell = e.target.closest('[data-reel]');
    if (!cell || cell.disabled) return;
    if (state.busy || state.chatPending) return;
    previewVersion(cell.dataset.reel);
  });

  // 编辑区
  els.btnHeight.addEventListener('click', onHeight);
  els.btnScale.addEventListener('click', onScale);
  els.btnAutoTrim.addEventListener('click', onAutoTrim);
  els.btnTrim.addEventListener('click', onTrim);
  els.btnFaces.addEventListener('click', onFaces);
  els.btnRatio.addEventListener('click', onRatio);
  els.btnMaterial.addEventListener('click', onMaterial);
  els.btnTextureRef.addEventListener('click', onTextureRef);
  els.btnRename.addEventListener('click', onRename);
  els.editForm.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing) return;
    const t = e.target;
    if (!(t instanceof HTMLInputElement)) return;
    const map = {
      inHeight: els.btnHeight,
      inScale: els.btnScale,
      inTrim: els.btnTrim,
      inFaces: els.btnFaces,
      inRatio: els.btnRatio,
      inHex: els.btnMaterial,
      inTitle: els.btnRename,
    };
    const btn = map[t.id];
    if (!btn) return;
    e.preventDefault();
    if (!btn.disabled) btn.click();
  });
  els.inColor.addEventListener('input', () => {
    els.inHex.value = els.inColor.value;
    markSwatch(els.inColor.value);
  });
  els.inHex.addEventListener('input', () => {
    const norm = F.normalizeHex(els.inHex.value);
    if (norm) {
      els.inColor.value = norm;
      markSwatch(norm);
    }
  });
  els.inHex.addEventListener('blur', () => {
    const norm = F.normalizeHex(els.inHex.value);
    if (norm) { els.inHex.value = norm; els.inColor.value = norm; markSwatch(norm); }
  });
  els.inMetal.addEventListener('input', () => { els.outMetal.textContent = F.fmtNum(Number(els.inMetal.value) || 0, 2); });
  els.inRough.addEventListener('input', () => { els.outRough.textContent = F.fmtNum(Number(els.inRough.value) || 0, 2); });
  els.swatches.addEventListener('click', (e) => {
    const sw = e.target.closest('[data-swatch]');
    if (!sw || sw.disabled) return;
    const hex = sw.dataset.swatch;
    els.inColor.value = hex;
    els.inHex.value = hex;
    markSwatch(hex);
  });
  els.refs.addEventListener('click', (e) => {
    const ref = e.target.closest('[data-ref]');
    if (!ref || ref.disabled) return;
    if (state.busy) return;
    state.selectedRef = ref.dataset.ref;
    syncRefs();
    syncControls();
  });
  els.inUpload.addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file || state.busy) return;
    const isImage = /^image\/(png|jpeg|webp)$/i.test(file.type || '') || /\.(png|jpe?g|webp)$/i.test(file.name || '');
    if (!isImage) { UI.toast('err', '不支持的图片', '请选择 PNG / JPG / WebP 图片。'); return; }
    if (file.size > 8 * 1024 * 1024) {
      UI.toast('err', '图片过大', `上传贴图需 ≤ 8 MB（当前 ${F.fmtBytes(file.size)}）。`);
      return;
    }
    const label = els.uploadLabel;
    if (label) label.classList.add('is-busy');
    try {
      const dataUrl = await readFileAsDataURL(file);
      const comma = dataUrl.indexOf(',');
      if (comma < 0) throw new Error('无法读取图片数据');
      if (label) label.classList.remove('is-busy');
      await runOp('mesh.set_texture', { image_base64: dataUrl.slice(comma + 1), filename: file.name || 'upload.png' }, {
        label: '上传图片投影', button: label, successTitle: '贴图已应用',
      });
    } catch (err) {
      if (label) label.classList.remove('is-busy');
      UI.toast('err', '读取图片失败', errorMessage(err));
    }
  });

  // 对话
  els.btnSend.addEventListener('click', () => sendChat());
  els.chatInput.addEventListener('input', () => { autoGrow(); applyComposerState(); });
  els.chatInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendChat();
    }
  });
  els.btnAttach.addEventListener('click', () => { if (!els.btnAttach.disabled) els.inAttach.click(); });
  els.inAttach.addEventListener('change', (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (file) pickAttachment(file);
  });
  const composer = els.composer;
  composer.addEventListener('dragover', (e) => {
    if (Array.from(e.dataTransfer?.types || []).includes('Files')) {
      e.preventDefault();
      composer.classList.add('is-drag');
    }
  });
  composer.addEventListener('dragleave', (e) => {
    if (e.target === composer || !composer.contains(e.relatedTarget)) composer.classList.remove('is-drag');
  });
  composer.addEventListener('drop', (e) => {
    composer.classList.remove('is-drag');
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (!file) return;
    e.preventDefault();
    if (state.busy || state.chatPending || !state.detail) return;
    pickAttachment(file);
  });

  window.addEventListener('resize', () => { requestAnimationFrame(syncTabsInk); }, { passive: true });
}

// ── 启动 ──────────────────────────────────────────────────────────────
function initViewport() {
  if (!Viewport.supported()) return;
  try {
    viewport = new Viewport({
      mount: els.glMount,
      onContextLost: () => {
        UI.toast('err', 'WebGL 上下文丢失', '正在等待浏览器恢复渲染；若未恢复请刷新页面。');
        state.stageMode = 'model-error';
        state.modelError = 'WebGL 上下文丢失，渲染暂时中断';
        renderStage();
        syncControls();
      },
      onContextRestored: () => {
        UI.toast('info', 'WebGL 已恢复', '正在重新载入模型。');
        const v = displayedVersion();
        if (v) loadModelFor(v);
      },
    });
  } catch (err) {
    console.warn('[suite] WebGL 初始化失败：', err);
    viewport = null;
  }
}

function init() {
  cacheEls();
  els.chatChips.innerHTML = UI.chipsHTML();
  els.swatches.innerHTML = UI.swatchesHTML('#b9b2a4');
  els.editEmpty.hidden = false;
  initViewport();
  bindEvents();
  window.__suite = {
    state,
    api,
    snapshot: () => (viewport ? viewport.snapshot() : ''),
    viewport: () => viewport,
    displayedVersion,
    setTab,
    previewVersion,
  };
  window.__suiteViewport = viewport;
  renderAll();
  checkHealth();
  healthTimer = setInterval(() => {
    if (state.busy || state.chatPending || state.drawerOpen) return;
    checkHealth();
  }, 15000);
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => requestAnimationFrame(syncTabsInk)).catch(() => {});
  }
  requestAnimationFrame(syncTabsInk);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
