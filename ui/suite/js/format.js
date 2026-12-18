// 文案 / 指标 / 时间 / 版本差异 的纯函数格式化层
export function escapeHTML(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

export function fmtInt(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return Math.round(n).toLocaleString('en-US');
}

export function fmtNum(value, digits = 1) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(digits);
}

export function fmtMm(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(1);
}

export function fmtBytes(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export function fmtPercent(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return `${Math.round(n * 100)}%`;
}

// 把后端消息里的 [42.52, 44.1, 54.0] 这类数组格式化成可读的 "42.52 × 44.1 × 54.0"
export function friendlyMessage(input) {
  const text = String(input == null ? '' : input);
  return text.replace(/\[([-\d.,\s]+)\]/g, (whole, inner) => {
    const parts = inner.split(',').map((s) => s.trim()).filter(Boolean);
    if (parts.length >= 2 && parts.every((p) => /^-?\d+(?:\.\d+)?$/.test(p))) return parts.join(' × ');
    return whole;
  });
}

// ── 时间 ──────────────────────────────────────────────────────────────
const pad2 = (n) => String(n).padStart(2, '0');

export function parseDate(input) {
  if (!input) return null;
  if (input instanceof Date) return Number.isNaN(input.getTime()) ? null : input;
  const str = String(input).trim();
  const m = str.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/);
  if (m) {
    const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
    return Number.isNaN(d.getTime()) ? null : d;
  }
  const d = new Date(str);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function fmtClock(input) {
  const d = parseDate(input);
  if (!d) return '—';
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

export function fmtDateTime(input, now = new Date()) {
  const d = parseDate(input);
  if (!d) return '—';
  const sameYear = d.getFullYear() === now.getFullYear();
  const sameDay = sameYear && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return `今天 ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  if (sameYear) return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

export function fmtWhen(input, now = new Date()) {
  const d = parseDate(input);
  if (!d) return '—';
  const diff = now.getTime() - d.getTime();
  if (diff >= 0 && diff < 60 * 1000) return '刚刚';
  if (diff >= 0 && diff < 60 * 60 * 1000) return `${Math.max(1, Math.round(diff / 60000))} 分钟前`;
  if (diff >= 0 && diff < 24 * 60 * 60 * 1000) return `${Math.round(diff / 3600000)} 小时前`;
  return fmtDateTime(d, now);
}

export function fmtFullTime(input) {
  const d = parseDate(input);
  if (!d) return String(input || '');
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

// ── 指标读取 ──────────────────────────────────────────────────────────
// extents_mm = STL 规范 Z-up 的 [宽 X, 深 Y, 高 Z]（mm）；GLB 中高度对应 Y 轴
export function dimsOf(metrics) {
  const e = metrics && Array.isArray(metrics.extents_mm) ? metrics.extents_mm : [];
  const w = Number(e[0]);
  const d = Number(e[1]);
  const h = Number(e[2]);
  return {
    w: Number.isFinite(w) ? w : null,
    d: Number.isFinite(d) ? d : null,
    h: Number.isFinite(h) ? h : null,
  };
}

export function heightOf(metrics) {
  return dimsOf(metrics).h;
}

export function facesOf(metrics) {
  const n = Number(metrics && metrics.faces);
  return Number.isFinite(n) ? n : null;
}

export function materialOf(metrics) {
  const m = (metrics && metrics.material) || {};
  const color = normalizeHex(m.color) || '#b9b2a4';
  const metallic = Number.isFinite(Number(m.metallic)) ? Number(m.metallic) : 0;
  const roughness = Number.isFinite(Number(m.roughness)) ? Number(m.roughness) : 0.68;
  return { color, metallic, roughness };
}

export function textureOf(metrics) {
  const t = (metrics && metrics.texture) || {};
  return { applied: Boolean(t.applied), source: t.source ? String(t.source) : '' };
}

export function normalizeHex(input) {
  if (!input) return '';
  let s = String(input).trim().toLowerCase();
  if (!s.startsWith('#')) s = '#' + s;
  if (/^#[0-9a-f]{3}$/.test(s)) s = '#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3];
  return /^#[0-9a-f]{6}$/.test(s) ? s : '';
}

// ── 颜色 ──────────────────────────────────────────────────────────────
export const PRESET_COLORS = [
  { name: '砂岩', hex: '#b9b2a4' },
  { name: '月白', hex: '#ece6da' },
  { name: '朱砂', hex: '#e5484d' },
  { name: '旧金', hex: '#d8b26a' },
  { name: '薄荷', hex: '#7ef0c2' },
  { name: '靛蓝', hex: '#3b82f6' },
  { name: '赤陶', hex: '#c96f4a' },
  { name: '石墨', hex: '#26282c' },
];

function hexToRgb(hex) {
  const h = normalizeHex(hex);
  if (!h) return null;
  return { r: parseInt(h.slice(1, 3), 16), g: parseInt(h.slice(3, 5), 16), b: parseInt(h.slice(5, 7), 16) };
}

export function colorLabel(hex) {
  const rgb = hexToRgb(hex);
  if (!rgb) return hex || '—';
  let best = null;
  let bestDist = Infinity;
  for (const preset of PRESET_COLORS) {
    const p = hexToRgb(preset.hex);
    const dist = Math.hypot(rgb.r - p.r, rgb.g - p.g, rgb.b - p.b);
    if (dist < bestDist) { bestDist = dist; best = preset; }
  }
  const norm = normalizeHex(hex);
  if (best && bestDist < 48) return best.name;
  return norm || String(hex);
}

// ── 操作人话 ──────────────────────────────────────────────────────────
export function authorLabel(author) {
  return author === 'agent' ? 'agent' : 'human';
}

export function authorCN(author) {
  return author === 'agent' ? 'Agent' : '人工';
}

export function describeOp(op, params = {}, fallbackNote = '') {
  const p = params && typeof params === 'object' ? params : {};
  switch (op) {
    case 'mesh.resize': {
      if (p.height_mm != null) return { title: '高度缩放', detail: `${fmtNum(p.height_mm, 1)} mm`, tag: '缩放' };
      if (p.scale != null) return { title: '等比缩放', detail: `× ${fmtNum(p.scale, 2)}`, tag: '缩放' };
      if (p.width_mm != null) return { title: '宽度缩放', detail: `${fmtNum(p.width_mm, 1)} mm`, tag: '缩放' };
      if (p.depth_mm != null) return { title: '深度缩放', detail: `${fmtNum(p.depth_mm, 1)} mm`, tag: '缩放' };
      return { title: '缩放', detail: '', tag: '缩放' };
    }
    case 'mesh.trim_base': {
      if (p.auto) {
        return { title: '自动切底', detail: p.fallback_mm != null ? `兜底 ${fmtNum(p.fallback_mm, 0)} mm` : '', tag: '切底' };
      }
      if (p.bottom_mm != null) return { title: '切掉底部', detail: `${fmtNum(p.bottom_mm, 1)} mm`, tag: '切底' };
      return { title: '切底', detail: '', tag: '切底' };
    }
    case 'mesh.decimate': {
      if (p.target_faces != null) return { title: '减面到面数', detail: `${fmtInt(p.target_faces)} 面`, tag: '减面' };
      if (p.ratio != null) return { title: '按比例减面', detail: `保留 ${Math.round(Number(p.ratio) * 100)}%`, tag: '减面' };
      return { title: '减面', detail: '', tag: '减面' };
    }
    case 'mesh.set_material': {
      const parts = [];
      if (p.color) parts.push(`${colorLabel(p.color)} ${normalizeHex(p.color) || p.color}`);
      if (p.metallic != null) parts.push(`金属 ${fmtNum(p.metallic, 2)}`);
      if (p.roughness != null) parts.push(`粗糙 ${fmtNum(p.roughness, 2)}`);
      return { title: '颜色与材质', detail: parts.join(' · '), tag: '材质' };
    }
    case 'mesh.set_texture': {
      let src = '';
      if (p.filename) src = p.filename;
      else if (p.image_ref) src = p.image_ref;
      else if (p.image_path) src = String(p.image_path).split('/').pop();
      else if (p._use_upload || p.image_base64) src = '上传图片';
      return { title: '贴图投影', detail: src ? `来源 ${src}` : '', tag: '贴图' };
    }
    case 'mesh.rename':
      return { title: '重命名', detail: p.title ? `「${p.title}」` : '', tag: '改名' };
    case 'import':
      return { title: fallbackNote || '导入初始版本', detail: '', tag: '导入' };
    default: {
      const title = fallbackNote || op || '操作';
      return { title, detail: '', tag: op && String(op).startsWith('mesh.') ? String(op).slice(5) : '操作' };
    }
  }
}

export function versionInfo(version, index, project) {
  const v = version || {};
  const op = v.op || '';
  const note = v.note || '';
  if (op === 'import' || (!op && index === 0)) {
    const sourceName = project && project.source && project.source.name ? project.source.name : '';
    return {
      title: '导入初始版本',
      detail: sourceName ? `来源 ${sourceName}` : '',
      tag: '导入',
      note: '',
    };
  }
  const info = describeOp(op, v.params || {}, note);
  return { ...info, note: op && String(op).startsWith('mesh.') ? '' : note };
}

// ── 版本差异 ──────────────────────────────────────────────────────────
export function versionDelta(version, previous) {
  const cur = (version && version.metrics) || {};
  const rows = [];
  if (!previous) {
    const faces = facesOf(cur);
    const h = heightOf(cur);
    const mat = materialOf(cur);
    if (faces != null) rows.push({ kind: 'plain', text: `${fmtInt(faces)} 面` });
    if (h != null) rows.push({ kind: 'plain', text: `高 ${fmtMm(h)} mm` });
    rows.push({ kind: 'color', from: null, to: mat.color, text: `${colorLabel(mat.color)} ${mat.color}`, title: mat.color });
    return rows;
  }
  const prev = previous.metrics || {};
  const f1 = facesOf(prev);
  const f2 = facesOf(cur);
  if (f1 != null && f2 != null && f1 !== f2) {
    const d = f2 - f1;
    rows.push({
      kind: d < 0 ? 'down' : 'up',
      text: `面数 ${d < 0 ? '−' : '+'}${fmtInt(Math.abs(d))}`,
      title: `${fmtInt(f1)} → ${fmtInt(f2)} 面`,
    });
  }
  const h1 = heightOf(prev);
  const h2 = heightOf(cur);
  if (h1 != null && h2 != null && Math.abs(h2 - h1) > 0.05) {
    rows.push({ kind: 'move', text: `高度 ${fmtMm(h1)} → ${fmtMm(h2)} mm`, title: 'Z 向高度（mm）' });
  }
  const m1 = materialOf(prev);
  const m2 = materialOf(cur);
  if (m1.color !== m2.color) {
    rows.push({
      kind: 'color',
      from: m1.color,
      to: m2.color,
      fromLabel: colorLabel(m1.color),
      toLabel: colorLabel(m2.color),
      text: `${colorLabel(m1.color)} → ${colorLabel(m2.color)}`,
      title: `${m1.color} → ${m2.color}`,
    });
  } else {
    const parts = [];
    if (Math.abs(m1.roughness - m2.roughness) > 0.01) parts.push(`粗糙 ${fmtNum(m1.roughness, 2)} → ${fmtNum(m2.roughness, 2)}`);
    if (Math.abs(m1.metallic - m2.metallic) > 0.01) parts.push(`金属 ${fmtNum(m1.metallic, 2)} → ${fmtNum(m2.metallic, 2)}`);
    if (parts.length) rows.push({ kind: 'plain', text: parts.join(' · ') });
  }
  const t1 = textureOf(prev);
  const t2 = textureOf(cur);
  if (t1.applied !== t2.applied) {
    rows.push({ kind: 'plain', text: t2.applied ? '贴图 已应用' : '贴图 已清除' });
  }
  if (version && version.op === 'mesh.rename' && version.params && version.params.title) {
    rows.push({ kind: 'plain', text: `改名「${version.params.title}」` });
  }
  return rows.slice(0, 5);
}

export function compareRows(a, b) {
  const ma = (a && a.metrics) || {};
  const mb = (b && b.metrics) || {};
  const rows = [];
  const fa = facesOf(ma); const fb = facesOf(mb);
  const df = (fa != null && fb != null) ? fb - fa : null;
  rows.push({
    label: '面数',
    a: fa != null ? fmtInt(fa) : '—',
    b: fb != null ? fmtInt(fb) : '—',
    diff: df == null ? '—' : (df === 0 ? '不变' : `${df < 0 ? '−' : '+'}${fmtInt(Math.abs(df))}`),
    changed: df != null && df !== 0,
  });
  const da = dimsOf(ma); const db = dimsOf(mb);
  const dh = (da.h != null && db.h != null) ? db.h - da.h : null;
  rows.push({
    label: '高度',
    a: da.h != null ? `${fmtMm(da.h)} mm` : '—',
    b: db.h != null ? `${fmtMm(db.h)} mm` : '—',
    diff: dh == null ? '—' : (Math.abs(dh) < 0.05 ? '不变' : `${dh < 0 ? '−' : '+'}${fmtMm(Math.abs(dh))} mm`),
    changed: dh != null && Math.abs(dh) >= 0.05,
  });
  const ca = materialOf(ma); const cb = materialOf(mb);
  const matChanged = ca.color !== cb.color || Math.abs(ca.roughness - cb.roughness) > 0.01 || Math.abs(ca.metallic - cb.metallic) > 0.01;
  rows.push({
    label: '材质',
    a: colorLabel(ca.color),
    b: colorLabel(cb.color),
    dotA: ca.color,
    dotB: cb.color,
    diff: matChanged ? (ca.color !== cb.color ? '改色' : '参数变化') : '不变',
    changed: matChanged,
  });
  const ta = textureOf(ma); const tb = textureOf(mb);
  rows.push({
    label: '贴图',
    a: ta.applied ? '已贴图' : '无',
    b: tb.applied ? '已贴图' : '无',
    diff: ta.applied === tb.applied ? '不变' : (tb.applied ? '新增' : '清除'),
    changed: ta.applied !== tb.applied,
  });
  const wa = Boolean(ma.watertight); const wb = Boolean(mb.watertight);
  rows.push({
    label: '水密',
    a: wa ? '水密' : '未水密',
    b: wb ? '水密' : '未水密',
    diff: wa === wb ? '不变' : '变化',
    changed: wa !== wb,
  });
  return rows;
}

export function versionTag(version, project) {
  const info = versionInfo(version, 0, project);
  return info.tag || '版本';
}
