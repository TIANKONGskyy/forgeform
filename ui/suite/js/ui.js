// 纯渲染层：把状态渲染成 HTML 片段；事件绑定与请求编排在 app.js
import { icon } from './icons.js';
import {
  escapeHTML as esc,
  fmtInt,
  fmtNum,
  fmtMm,
  friendlyMessage,
  fmtDateTime,
  fmtClock,
  fmtFullTime,
  fmtWhen,
  authorLabel,
  colorLabel,
  normalizeHex,
  materialOf,
  textureOf,
  dimsOf,
  facesOf,
  versionInfo,
  versionDelta,
  compareRows,
  describeOp,
  PRESET_COLORS,
} from './format.js';

export const CHAT_CHIPS = [
  '把高度改成 60 毫米',
  '改成红色，哑光',
  '切掉底座',
  '减面到 2 万',
  '用参考图贴图',
  '改名为夜灯',
];

// ── 左栏：作品列表 ────────────────────────────────────────────────────
export function worksSkeletonHTML(count = 4) {
  return `<div class="works-skel">${Array.from({ length: count }, () => '<div class="skel skel--row"></div>').join('')}</div>`;
}

export function worksHTML({ projects = [], currentId = '', loading = false, offline = false } = {}) {
  if (loading && !projects.length) return worksSkeletonHTML(4);
  if (!projects.length) {
    if (offline) {
      return `<div class="works-empty"><b>服务未连接</b><span>无法读取作品目录。确认后端启动后点击右上角刷新。</span></div>`;
    }
    return `<div class="works-empty"><b>目录还是空的</b><span>还没有可编辑的作品。导入一件旧项目或素材库作品，开始第一件创作。</span></div>`;
  }
  return projects.map((p, i) => {
    const metrics = p.metrics || {};
    const mat = materialOf(metrics);
    const faces = facesOf(metrics);
    const active = p.id === currentId;
    const meta = [];
    meta.push(`<span class="work__ver">${esc(p.active_version || '—')}</span>`);
    meta.push(`<span>${Number(p.version_count) || 0} 版</span>`);
    if (faces != null) meta.push(`<span>${fmtInt(faces)} 面</span>`);
    meta.push(`<span class="work__time" title="${esc(fmtFullTime(p.updated))}">${esc(fmtWhen(p.updated))}</span>`);
    return `<button class="work${active ? ' is-active' : ''}" type="button" role="listitem" data-work="${esc(p.id)}" aria-current="${active ? 'true' : 'false'}" title="${esc(p.title || p.id)} · ${esc(p.id)}">
      <span class="work__idx">${String(i + 1).padStart(2, '0')}</span>
      <span class="work__body">
        <span class="work__title">${esc(p.title || p.id)}</span>
        <span class="work__meta">${meta.join('')}</span>
      </span>
      <span class="work__dot" style="--c:${esc(mat.color)}" aria-hidden="true"></span>
    </button>`;
  }).join('');
}

// ── 来源 / 导入 ───────────────────────────────────────────────────────
function sourcePreviewUrl(src) {
  if (!src) return '';
  if (src.preview_url) return String(src.preview_url);
  const p = src.preview;
  if (p && /^(https?:\/\/|\/|data:)/.test(String(p))) return String(p);
  return '';
}

function cleanSourceName(src) {
  const label = String((src && (src.label || src.name)) || '未命名来源');
  return label.replace(/^(旧项目|作品集)\s*·\s*/, '').trim() || label;
}

function thumbHTML(src, compact = false) {
  const label = cleanSourceName(src);
  const url = sourcePreviewUrl(src);
  const ch = (label || '?').slice(0, 1).toUpperCase();
  return `<div class="source__thumb${url ? '' : ' source__thumb--mono'}">${url ? `<img src="${esc(url)}" alt="" loading="${compact ? 'eager' : 'lazy'}" data-thumb>` : ''}<span class="source__mono">${esc(ch)}</span></div>`;
}

export function sourceCardHTML(src, { compact = false } = {}) {
  const srcObj = src || {};
  const label = cleanSourceName(srcObj);
  const kind = srcObj.kind === 'gallery' ? '作品集' : '旧项目';
  const refs = Array.isArray(srcObj.refs) ? srcObj.refs.length : 0;
  const badges = [];
  if (srcObj.glb_ok) badges.push('GLB');
  if (srcObj.stl_ok) badges.push('STL');
  if (refs) badges.push(`${refs} 参考图`);
  return `<article class="source${compact ? ' source--compact' : ''}" data-source="${esc(srcObj.id || '')}">
    ${thumbHTML(srcObj, compact)}
    <div class="source__body">
      <span class="source__kind">${kind}</span>
      <h3 class="source__title" title="${esc(label)}">${esc(label)}</h3>
      <p class="source__meta">${esc(badges.join(' · ') || '几何模型')}</p>
    </div>
    <button class="btn btn--accent source__go" type="button" data-import="${esc(srcObj.id || '')}" aria-label="导入 ${esc(label)}">导入</button>
  </article>`;
}

export function sourcesHTML(sources = [], { compact = false, loading = false, error = '' } = {}) {
  if (loading && !sources.length) {
    return Array.from({ length: compact ? 4 : 5 }, () => '<div class="skel source-skel"></div>').join('');
  }
  if (error) {
    return `<div class="sources-empty">${icon('alert', 26)}<b>来源扫描失败</b><span>${esc(error)}</span><button class="btn btn--ghost btn--sm" type="button" data-action="retry-sources">${icon('refresh', 12)}重试</button></div>`;
  }
  if (!sources.length) {
    return `<div class="sources-empty">${icon('folder', 26)}<b>没有可导入的来源</b><span>把 GLB / STL 项目放进 projects/，或往 outputs/gallery-* 添加作品后再刷新。</span></div>`;
  }
  return sources.map((s) => sourceCardHTML(s, { compact })).join('');
}

// ── 视口：状态层 / 指标 / 标签 ─────────────────────────────────────────
export function stateHTML(kind, data = {}) {
  switch (kind) {
    case 'boot':
      return `<div class="state">
        <div class="loader" aria-hidden="true"></div>
        <p class="state__eyebrow">CONNECTING</p>
        <h2 class="state__title">正在连接创作服务</h2>
        <p class="state__text">${esc(data.sub || '127.0.0.1:7870 · 读取作品目录与素材库')}</p>
      </div>`;
    case 'loading':
      return `<div class="state">
        <div class="loader" aria-hidden="true"></div>
        <p class="state__eyebrow">LOADING</p>
        <h2 class="state__title">${esc(data.title || '正在载入')}</h2>
        <p class="state__text">${esc(data.sub || '')}</p>
        ${Number.isFinite(data.percent) ? `<div class="state__bar"><i style="width:${Math.max(0, Math.min(100, data.percent))}%"></i></div>` : ''}
      </div>`;
    case 'boot-error':
      return `<div class="state">
        <span class="state__ico state__ico--err">${icon('alert', 21)}</span>
        <p class="state__eyebrow">SERVICE OFFLINE</p>
        <h2 class="state__title">无法连接创作服务</h2>
        <p class="state__text">${esc(data.message || '请确认套件后端已启动')}<br>启动命令：<code>python tools/suite_server.py</code>，默认地址 <code>127.0.0.1:7870</code>。</p>
        <div class="state__actions">
          <button class="btn btn--primary" type="button" data-action="retry-boot">${icon('refresh', 14)}<span>重试连接</span></button>
        </div>
      </div>`;
    case 'empty': {
      const srcBlock = `<div class="empty__sources">
        <div class="empty__head">
          <span class="eyebrow">SOURCE LIBRARY <i>/</i> 素材库</span>
          <button class="empty__refresh" type="button" data-action="retry-sources">${data.sourcesLoading ? '扫描中…' : '刷新来源'}</button>
        </div>
        <div class="source-grid">${sourcesHTML(data.sources || [], { compact: true, loading: Boolean(data.sourcesLoading), error: data.sourcesError || '' })}</div>
        <p class="empty__note">导入后生成独立工作副本，不改动原素材；之后每次编辑与对话都会留下可回退的版本。</p>
      </div>`;
      return `<div class="state state--empty">
        <span class="state__eyebrow">EMPTY ARCHIVE <i>/</i> 空作品目录</span>
        <h2 class="state__title">从一件已有作品开始</h2>
        <p class="state__text">还没有可编辑的作品。从本机旧项目或作品集里挑一件已有网格，铸想会把它变成可编辑、可回退、可导出的工作副本。也可以先导入，再在对话里让它变成你想要的样子。</p>
        <div class="state__actions">
          <button class="btn btn--primary" type="button" data-action="open-import">${icon('upload', 14)}<span>打开导入面板</span></button>
          <button class="btn btn--ghost" type="button" data-action="retry-boot">${icon('refresh', 14)}<span>刷新目录</span></button>
        </div>
        ${srcBlock}
      </div>`;
    }
    case 'project-error':
      return `<div class="state">
        <span class="state__ico state__ico--err">${icon('alert', 21)}</span>
        <p class="state__eyebrow">OPEN FAILED</p>
        <h2 class="state__title">作品打开失败</h2>
        <p class="state__text">${esc(data.message || '未知错误')}</p>
        <div class="state__actions">
          <button class="btn btn--primary" type="button" data-action="retry-project">${icon('refresh', 14)}<span>重试</span></button>
          <button class="btn btn--ghost" type="button" data-action="retry-boot">刷新目录</button>
        </div>
      </div>`;
    case 'model-error':
      return `<div class="state">
        <span class="state__ico state__ico--err">${icon('cube', 21)}</span>
        <p class="state__eyebrow">MODEL UNAVAILABLE</p>
        <h2 class="state__title">模型加载失败</h2>
        <p class="state__text">${esc(data.message || '无法读取该版本的 GLB 文件')}${data.version ? `<br>版本 <code>${esc(data.version)}</code> · 可换一个版本预览，或重新载入。` : ''}</p>
        <div class="state__actions">
          <button class="btn btn--primary" type="button" data-action="retry-model">${icon('refresh', 14)}<span>重新载入</span></button>
          <button class="btn btn--ghost" type="button" data-action="retry-project">重新打开作品</button>
        </div>
      </div>`;
    case 'no-webgl':
      return `<div class="state">
        <span class="state__ico">${icon('cube', 21)}</span>
        <p class="state__eyebrow">WEBGL UNAVAILABLE</p>
        <h2 class="state__title">当前浏览器未启用 WebGL</h2>
        <p class="state__text">三维视口无法渲染，但编辑、对话、版本回退与 GLB / STL 下载仍然可用。请启用硬件加速，或改用新版 Chrome / Edge 打开本页。</p>
      </div>`;
    case 'no-webgl-empty':
      return `<div class="state">
        <span class="state__ico">${icon('cube', 21)}</span>
        <p class="state__eyebrow">WEBGL UNAVAILABLE</p>
        <h2 class="state__title">当前浏览器未启用 WebGL</h2>
        <p class="state__text">三维视口无法渲染；仍可导入作品、使用编辑与版本功能，并下载 GLB / STL。请启用硬件加速，或改用新版 Chrome / Edge 打开本页。</p>
        <div class="state__actions">
          <button class="btn btn--primary" type="button" data-action="open-import">${icon('upload', 14)}<span>导入作品</span></button>
        </div>
      </div>`;
    default:
      return '';
  }
}

export function stageTagsHTML(version, detail, { preview = false } = {}) {
  if (!version) return '';
  const author = authorLabel(version.author);
  const tags = [];
  tags.push(`<span class="tag tag--ver">${esc(version.id)}</span>`);
  tags.push(`<span class="tag tag--${author}">${icon(author === 'agent' ? 'spark' : 'user', 10)}${author}</span>`);
  tags.push(preview
    ? `<span class="tag tag--preview">${icon('eye', 10)}预览版本</span>`
    : `<span class="tag tag--live">${icon('check', 10)}当前版本</span>`);
  const src = detail && detail.source;
  if (src && src.name) {
    const kind = src.kind === 'gallery' ? '作品集' : '旧项目';
    tags.push(`<span class="tag tag--src">${kind} · ${esc(String(src.name).split('/').filter(Boolean).pop())}</span>`);
  }
  return tags.join('');
}

export function metricsHTML(version) {
  if (!version) return '';
  const m = version.metrics || {};
  const mat = materialOf(m);
  const tex = textureOf(m);
  const dims = dimsOf(m);
  const faces = facesOf(m);
  if (faces == null && dims.w == null) return '';
  const items = [];
  const item = (label, value, mod = '', title = '') => `<div class="metric"${title ? ` title="${esc(title)}"` : ''}><span class="metric__k">${esc(label)}</span><span class="metric__v ${mod}">${value}</span></div>`;
  if (faces != null) items.push(item('面数', `${fmtInt(faces)}`, '', `${fmtInt(faces)} 个三角面`));
  if (dims.w != null && dims.d != null && dims.h != null) {
    items.push(item('尺寸 · 宽×深×高', `${fmtMm(dims.w)} × ${fmtMm(dims.d)} × ${fmtMm(dims.h)} <i>mm</i>`, '', `宽 ${fmtMm(dims.w)} × 深 ${fmtMm(dims.d)} × 高 ${fmtMm(dims.h)} mm（打印坐标系，Z 为高）`));
  }
  items.push(item('水密', m.watertight
    ? `<span class="metric__ok">${icon('check', 10)}水密</span>`
    : `<span class="metric__ok">${icon('x', 10)}未水密</span>`,
    m.watertight ? 'metric__v--mint' : 'metric__v--alert',
    m.watertight ? '封闭实体，可直接切片打印' : '存在开放边界，打印前建议修复'));
  items.push(item('材质', `<span class="swatch-dot" style="--c:${esc(mat.color)}"></span>${esc(mat.color)}`, '', `颜色 ${mat.color} · 金属度 ${mat.metallic.toFixed(2)} · 粗糙度 ${mat.roughness.toFixed(2)}`));
  items.push(item('贴图', tex.applied
    ? `<span class="metric__ok">${icon('check', 10)}已贴图</span>`
    : '无',
    tex.applied ? 'metric__v--mint' : 'metric__v--dim',
    tex.source ? `贴图来源 ${tex.source}` : '未应用贴图'));
  return items.join('');
}

export function previewBannerHTML(version, activeVersion) {
  return `正在预览 <b>${esc(version.id)}</b> <em>（当前生效 ${esc(activeVersion)}）</em>`;
}

// ── 版本时间线 / 对比 / 胶片 ─────────────────────────────────────────
function deltaChipHTML(d) {
  if (d.kind === 'color') {
    if (d.from) {
      return `<span class="delta delta--color" title="${esc(d.title || d.text)}"><span class="swatch-dot" style="--c:${esc(d.from)}"></span>${esc(d.fromLabel || colorLabel(d.from))}<i class="arrow">→</i><span class="swatch-dot" style="--c:${esc(d.to)}"></span>${esc(d.toLabel || colorLabel(d.to))}</span>`;
    }
    return `<span class="delta delta--color" title="${esc(d.title || d.text || '')}"><span class="swatch-dot" style="--c:${esc(d.to)}"></span>${esc(d.text || colorLabel(d.to))}</span>`;
  }
  const cls = d.kind === 'down' ? ' delta--down' : d.kind === 'up' ? ' delta--up' : '';
  return `<span class="delta${cls}"${d.title ? ` title="${esc(d.title)}"` : ''}>${esc(d.text)}</span>`;
}

export function versionsHTML(detail, { previewId = null, compareIds = [], flashId = '' } = {}) {
  const versions = (detail && detail.versions) || [];
  if (!versions.length) {
    return `<div class="versions-empty">还没有版本。导入作品后，每次编辑与对话修改都会生成一个可回退的版本。</div>`;
  }
  const activeId = detail.active_version;
  const byId = new Map(versions.map((v) => [v.id, v]));
  return versions.map((v, i) => {
    const info = versionInfo(v, i, detail);
    const prev = (v.parent && byId.get(v.parent)) || (i > 0 ? versions[i - 1] : null);
    const delta = versionDelta(v, prev);
    const isActive = v.id === activeId;
    const isPreview = previewId === v.id;
    const isCompare = compareIds.includes(v.id);
    const cls = [
      'vcard',
      isActive ? 'is-active' : '',
      isPreview ? 'is-preview' : '',
      isCompare ? 'is-compare' : '',
      flashId === v.id ? 'is-flash' : '',
    ].filter(Boolean).join(' ');
    const stateBadge = isPreview
      ? `<span class="vcard__state vcard__state--preview">预览中</span>`
      : (isActive ? `<span class="vcard__state vcard__state--live">当前</span>` : '');
    let previewLabel = '预览';
    let previewDisabled = false;
    if (isPreview) { previewLabel = '预览中'; previewDisabled = true; }
    else if (isActive && !previewId) { previewLabel = '当前查看'; previewDisabled = true; }
    else if (isActive && previewId) { previewLabel = '回到当前'; }
    const restoreBtn = isActive
      ? ''
      : `<button class="btn btn--mint btn--xs" type="button" data-act="restore" data-vid="${esc(v.id)}" aria-label="回退到 ${esc(v.id)}">${icon('restore', 11)}回退</button>`;
    const deltaHTML = delta.length ? delta.map(deltaChipHTML).join('') : '<span class="delta"><i>无指标变化</i></span>';
    return `<article class="${cls}" role="listitem" data-vid="${esc(v.id)}">
      <header class="vcard__top">
        <span class="vcard__id">${esc(v.id)}</span>
        <span class="author author--${authorLabel(v.author)}">${icon(authorLabel(v.author) === 'agent' ? 'spark' : 'user', 8)}${authorLabel(v.author)}</span>
        <time class="vcard__time" datetime="${esc(v.created || '')}" title="${esc(fmtFullTime(v.created))}">${esc(fmtDateTime(v.created))}</time>
        ${stateBadge}
        <button class="vcard__cmp" type="button" data-act="compare" data-vid="${esc(v.id)}" aria-pressed="${isCompare ? 'true' : 'false'}" aria-label="${isCompare ? '取消' : '选择'} ${esc(v.id)} 参与对比" title="选择两个版本进行对比">${icon('compare', 10)}<span>对比</span></button>
      </header>
      <h4 class="vcard__title">${esc(info.title)}${info.detail ? `<span class="vcard__detail">${esc(info.detail)}</span>` : ''}</h4>
      <div class="vcard__delta">${deltaHTML}</div>
      <footer class="vcard__foot">
        <span class="vcard__note" title="${esc(info.note || '')}">${esc(info.note || '')}</span>
        <span class="vcard__actions">
          <button class="btn btn--ghost btn--xs" type="button" data-act="preview" data-vid="${esc(v.id)}"${previewDisabled ? ' disabled' : ''} aria-label="${esc(previewLabel)} ${esc(v.id)}">${icon('eye', 11)}${esc(previewLabel)}</button>
          ${restoreBtn}
        </span>
      </footer>
    </article>`;
  }).join('');
}

export function compareDockHTML(a, b, { previewId = null } = {}) {
  if (!a || !b) return '';
  const rows = compareRows(a, b);
  const rowsHTML = rows.map((r) => `<tr>
    <th scope="row">${esc(r.label)}</th>
    <td class="cmp__val--a">${r.dotA ? `<span class="cmp__dot" style="--c:${esc(r.dotA)}"></span>` : ''}${esc(r.a)}</td>
    <td class="cmp__val--b">${r.dotB ? `<span class="cmp__dot" style="--c:${esc(r.dotB)}"></span>` : ''}${esc(r.b)}</td>
    <td class="cmp__chg${r.changed ? ' is-chg' : ''}">${esc(r.diff)}</td>
  </tr>`).join('');
  return `<div class="cmp">
    <div class="cmp__head">
      <span class="eyebrow">COMPARE <i>/</i> 双版本对比</span>
      <span class="cmp__ids"><b>${esc(a.id)}</b><i>↔</i><b>${esc(b.id)}</b></span>
    </div>
    <table class="cmp__table">
      <thead><tr><th></th><th>A · ${esc(a.id)}</th><th>B · ${esc(b.id)}</th><th>差异</th></tr></thead>
      <tbody>${rowsHTML}</tbody>
    </table>
    <div class="cmp__actions">
      <button class="btn btn--ghost btn--xs" type="button" data-act="preview-version" data-vid="${esc(a.id)}">${icon('eye', 11)}${previewId === a.id ? '正在预览 A' : '预览 A'}</button>
      <button class="btn btn--ghost btn--xs" type="button" data-act="preview-version" data-vid="${esc(b.id)}">${icon('eye', 11)}${previewId === b.id ? '正在预览 B' : '预览 B'}</button>
      <button class="btn btn--ghost btn--xs" type="button" data-act="clear-compare">${icon('x', 11)}退出对比</button>
    </div>
  </div>`;
}

function reelSummary(v, info) {
  const p = v.params || {};
  switch (v.op) {
    case 'mesh.resize':
      if (p.height_mm != null) return `高度 ${fmtNum(p.height_mm, 0)} mm`;
      if (p.scale != null) return `等比 ×${fmtNum(p.scale, 2)}`;
      return '缩放';
    case 'mesh.trim_base':
      return p.auto ? '自动切底' : '切掉底部';
    case 'mesh.decimate':
      return p.target_faces != null ? `减面 ${fmtInt(p.target_faces)}` : '按比例减面';
    case 'mesh.set_material':
      return `材质 · ${colorLabel(p.color || materialOf(v.metrics || {}).color)}`;
    case 'mesh.set_texture':
      return '贴图投影';
    case 'mesh.rename':
      return '重命名';
    case 'import':
      return '导入初始版本';
    default:
      return `${info.tag}${info.detail ? ' · ' + info.detail : ''}`;
  }
}

export function reelHTML(detail, { previewId = null, compareIds = [], flashId = '' } = {}) {
  const versions = (detail && detail.versions) || [];
  if (!versions.length) return '';
  const activeId = detail.active_version;
  const cells = versions.map((v, i) => {
    const info = versionInfo(v, i, detail);
    const mat = materialOf(v.metrics || {});
    const faces = facesOf(v.metrics || {});
    const isActive = v.id === activeId;
    const isPreview = previewId === v.id;
    const isCompare = compareIds.includes(v.id);
    const cls = [
      'reel__cell',
      isActive ? 'is-active' : '',
      isPreview ? 'is-preview' : '',
      isCompare ? 'is-compare' : '',
      flashId === v.id ? 'is-flash' : '',
    ].filter(Boolean).join(' ');
    let flag = '';
    if (isPreview) flag = '<span class="reel__flag reel__flag--preview">预览</span>';
    else if (isActive) flag = '<span class="reel__flag reel__flag--live">当前</span>';
    const pressed = isPreview || (isActive && !previewId);
    return `<button class="${cls}" type="button" role="listitem" data-reel="${esc(v.id)}" aria-label="预览 ${esc(v.id)} · ${esc(info.title)}" aria-pressed="${pressed ? 'true' : 'false'}" title="${esc(v.id)} · ${esc(info.title)}${info.detail ? ' · ' + esc(info.detail) : ''}（${esc(fmtFullTime(v.created))}）">
      <span class="reel__top"><b>${esc(v.id)}</b><span class="reel__author reel__author--${authorLabel(v.author)}">${authorLabel(v.author)}</span>${flag}</span>
      <span class="reel__op">${esc(reelSummary(v, info))}</span>
      <span class="reel__bottom"><span class="reel__swatch" style="--c:${esc(mat.color)}"></span><span class="reel__meta">${faces != null ? `${fmtInt(faces)} 面` : esc(info.tag)}</span></span>
    </button>`;
  }).join('');
  const add = `<button class="reel__cell reel__cell--add" type="button" role="listitem" data-action="open-import" aria-label="导入新作品"><span class="reel__addplus">＋</span><span class="reel__addt">导入新作品</span></button>`;
  return cells + add;
}

export function reelMetaHTML(detail, { previewId = null } = {}) {
  const versions = (detail && detail.versions) || [];
  if (!versions.length) return '—';
  const activeId = detail.active_version;
  if (previewId && previewId !== activeId) {
    return `共 ${versions.length} 版 · 预览 <b>${esc(previewId)}</b> · 生效 ${esc(activeId)}`;
  }
  return `共 ${versions.length} 版 · 当前 <b>${esc(activeId || '—')}</b>`;
}

// ── 对话 ──────────────────────────────────────────────────────────────
export function chatIntroHTML() {
  return `<div class="chat-intro">
    <span class="chat-intro__mark">${icon('spark', 18)}</span>
    <h3>用一句话改模型</h3>
    <p>Agent 会把你的话拆成可回退的编辑操作，与右侧手动编辑共用同一套版本记录。也可以附一张图，直接投影到模型表面。</p>
    <ul>
      <li><b>尺寸</b>：把高度改成 60 毫米 / 放大 1.2 倍</li>
      <li><b>材质</b>：改成红色，哑光 / 古铜金金属</li>
      <li><b>处理</b>：切掉底座 / 减面到 2 万</li>
      <li><b>贴图与命名</b>：用参考图贴图 / 改名为夜灯</li>
    </ul>
  </div>`;
}

export function chipsHTML() {
  return CHAT_CHIPS.map((c) => `<button class="chip" type="button" data-chip="${esc(c)}" title="发送：${esc(c)}">${esc(c)}</button>`).join('');
}

function msgHTML(m) {
  const time = m.time ? fmtClock(m.time) : fmtClock(new Date());
  if (m.role === 'user') {
    return `<div class="msg msg--user">
      <div class="msg__head"><span>你</span><time>${esc(time)}</time></div>
      <div class="msg__bubble">${m.image ? `<img class="msg__img" src="${esc(m.image)}" alt="附件 ${esc(m.filename || '图片')}">` : ''}<p>${esc(m.text || '')}</p></div>
    </div>`;
  }
  const plan = Array.isArray(m.plan) ? m.plan : [];
  const planHTML = plan.length
    ? `<ol class="plan">${plan.map((step, i) => {
      const d = describeOp(step.op, step.params || {});
      return `<li><span class="plan__i">${String(i + 1).padStart(2, '0')}</span><span class="plan__t">${esc(d.title)}</span>${d.detail ? `<span class="plan__d">${esc(d.detail)}</span>` : ''}</li>`;
    }).join('')}</ol>`
    : '';
  const versions = Array.isArray(m.versions) ? m.versions : [];
  const versHTML = versions.length
    ? `<div class="msg__vers">${m.error ? '已产生版本' : '新版本'}${versions.map((v) => `<b>${esc(typeof v === 'string' ? v : v.id)}</b>`).join('')}</div>`
    : '';
  const warns = Array.isArray(m.warnings) ? m.warnings.filter(Boolean) : [];
  const warnHTML = warns.map((w) => `<div class="msg__warn">${icon('alert', 11)}<span>${esc(w)}</span></div>`).join('');
  return `<div class="msg msg--agent">
    <div class="msg__ava">${icon('spark', 13)}</div>
    <div class="msg__body">
      <div class="msg__head"><span>铸想 Agent</span><span class="msg__tag">AGENT</span><time>${esc(time)}</time></div>
      <div class="msg__bubble${m.error ? ' msg__bubble--error' : ''}"><p>${esc(m.text || '')}</p>${planHTML}${warnHTML}${versHTML}</div>
    </div>
  </div>`;
}

export function chatMessagesHTML(messages = [], { pending = false } = {}) {
  if (!messages.length && !pending) return chatIntroHTML();
  const body = messages.map(msgHTML).join('');
  if (!pending) return body;
  return `${body}<div class="msg msg--agent msg--pending">
    <div class="msg__ava">${icon('spark', 13)}</div>
    <div class="msg__body">
      <div class="msg__head"><span>铸想 Agent</span><span class="msg__tag">AGENT</span></div>
      <div class="msg__bubble msg__bubble--typing"><span class="typing" aria-hidden="true"><i></i><i></i><i></i></span><span>正在理解并执行修改…</span></div>
    </div>
  </div>`;
}

// ── 编辑表单片段 ───────────────────────────────────────────────────────
export function swatchesHTML(activeHex) {
  const norm = normalizeHex(activeHex);
  return PRESET_COLORS.map((p) => `<button class="swatch${p.hex === norm ? ' is-active' : ''}" type="button" data-swatch="${p.hex}" style="--c:${p.hex}" title="${esc(p.name)} ${p.hex}" aria-label="选择 ${esc(p.name)} ${p.hex}" aria-pressed="${p.hex === norm ? 'true' : 'false'}"></button>`).join('');
}

export function refsHTML(refs, selectedName = '') {
  if (!Array.isArray(refs) || !refs.length) {
    return `<div class="refs-empty">${icon('image', 13)}<span>此作品没有参考图，可在对话里上传一张图片，或直接使用「上传图片投影」。</span></div>`;
  }
  return refs.map((r) => {
    const name = typeof r === 'string' ? r : r.name;
    const url = typeof r === 'string' ? '' : r.url;
    if (!name) return '';
    const selected = name === selectedName;
    return `<button class="ref${selected ? ' is-selected' : ''}" type="button" data-ref="${esc(name)}" aria-pressed="${selected ? 'true' : 'false'}" title="${esc(name)}">
      <span class="ref__thumb">${url ? `<img src="${esc(url)}" alt="" loading="lazy" data-refimg>` : ''}<i class="ref__ph">${esc(String(name).slice(0, 1).toUpperCase())}</i></span>
      <span class="ref__name">${esc(name)}</span>
    </button>`;
  }).join('');
}

// ── Toast ─────────────────────────────────────────────────────────────
export function toast(kind, title, message = '', timeout = 3600) {
  const host = document.getElementById('toasts');
  if (!host) return;
  while (host.children.length >= 3) host.firstElementChild.remove();
  const el = document.createElement('div');
  el.className = `toast toast--${kind === 'ok' ? 'ok' : kind === 'err' ? 'err' : 'info'}`;
  el.setAttribute('role', kind === 'err' ? 'alert' : 'status');
  const ico = kind === 'err' ? 'alert' : kind === 'ok' ? 'check' : 'info';
  const msg = friendlyMessage(message);
  el.innerHTML = `<span class="toast__ico">${icon(ico, 16)}</span><div class="toast__body"><b class="toast__title">${esc(friendlyMessage(title))}</b>${msg ? `<span class="toast__msg">${esc(msg)}</span>` : ''}</div><button class="toast__x" type="button" aria-label="关闭提示">×</button>`;
  let timer = 0;
  const close = () => {
    if (!el.isConnected) return;
    clearTimeout(timer);
    el.classList.add('is-out');
    setTimeout(() => el.remove(), 240);
  };
  el.querySelector('.toast__x').addEventListener('click', close);
  host.appendChild(el);
  if (timeout > 0) timer = setTimeout(close, timeout);
}
