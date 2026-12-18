// 创作套件 API 客户端（同源 /api/*，严格按 P0A-UI-CONTRACT）
export class ApiError extends Error {
  constructor(message, { status = 0, payload = null, aborted = false, timeout = false } = {}) {
    super(message || '请求失败');
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
    this.aborted = aborted;
    this.timeout = timeout;
  }
}

const DEFAULT_TIMEOUT = 60000;

function shortText(text, max = 160) {
  const t = String(text || '').replace(/\s+/g, ' ').trim();
  return t.length > max ? t.slice(0, max) + '…' : t;
}

async function request(path, { method = 'GET', body, timeout = DEFAULT_TIMEOUT, signal } = {}) {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeout);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) { clearTimeout(timer); throw new ApiError('请求已取消', { aborted: true }); }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      signal: controller.signal,
      credentials: 'same-origin',
    });
  } catch (err) {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    if (timedOut) throw new ApiError(`请求超时（${Math.round(timeout / 1000)} 秒），请稍后重试`, { timeout: true });
    if (err && err.name === 'AbortError') throw new ApiError('请求已取消', { aborted: true });
    throw new ApiError('无法连接创作服务（请确认 127.0.0.1:7870 已启动）', { status: 0 });
  }
  let raw = '';
  try {
    raw = await res.text();
  } catch {
    raw = '';
  }
  clearTimeout(timer);
  if (signal) signal.removeEventListener('abort', onAbort);

  const ctype = res.headers.get('content-type') || '';
  let data = null;
  if (ctype.includes('json')) {
    try {
      data = raw ? JSON.parse(raw) : null;
    } catch {
      throw new ApiError(`服务返回了无法解析的数据（HTTP ${res.status}）`, { status: res.status });
    }
  } else {
    const head = raw.trimStart();
    const hint = head.startsWith('<')
      ? `服务返回了网页而不是数据（HTTP ${res.status}）—— 可能被网关拦截或后端异常`
      : `HTTP ${res.status}${raw ? ' · ' + shortText(raw) : ''}`;
    throw new ApiError(hint, { status: res.status });
  }

  if (!res.ok) {
    const msg = (data && (data.error || data.reply || data.message)) || `请求失败（HTTP ${res.status}）`;
    throw new ApiError(String(msg), { status: res.status, payload: data });
  }
  return data;
}

const enc = (s) => encodeURIComponent(String(s));

export const api = {
  health(signal) {
    return request('/api/health', { timeout: 4000, signal });
  },
  ops(signal) {
    return request('/api/ops', { timeout: 10000, signal });
  },
  sources(signal) {
    return request('/api/sources', { timeout: 30000, signal });
  },
  projects(signal) {
    return request('/api/projects', { timeout: 15000, signal });
  },
  project(id, signal) {
    return request(`/api/projects/${enc(id)}`, { timeout: 20000, signal });
  },
  importSource(sourceId, title = '') {
    return request('/api/import', { method: 'POST', body: { source_id: sourceId, title }, timeout: 180000 });
  },
  op(projectId, op, params) {
    return request(`/api/projects/${enc(projectId)}/op`, { method: 'POST', body: { op, params }, timeout: 240000 });
  },
  agent(projectId, payload) {
    return request(`/api/projects/${enc(projectId)}/agent`, { method: 'POST', body: payload, timeout: 300000 });
  },
  restore(projectId, version) {
    return request(`/api/projects/${enc(projectId)}/restore`, { method: 'POST', body: { version }, timeout: 30000 });
  },
  async download(url, filename) {
    let res;
    try {
      res = await fetch(url, { cache: 'no-store', credentials: 'same-origin' });
    } catch {
      throw new ApiError('下载失败：无法连接创作服务');
    }
    if (!res.ok) {
      let msg = `下载失败（HTTP ${res.status}）`;
      try {
        const ct = res.headers.get('content-type') || '';
        if (ct.includes('json')) {
          const data = await res.json();
          if (data && (data.error || data.message)) msg = String(data.error || data.message);
        }
      } catch { /* ignore */ }
      throw new ApiError(msg, { status: res.status });
    }
    const blob = await res.blob();
    if (!blob.size) throw new ApiError('下载失败：文件为空');
    const objectUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    a.rel = 'noopener';
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 4000);
    return { bytes: blob.size, type: blob.type };
  },
};

export function errorMessage(err) {
  if (!err) return '未知错误';
  if (err instanceof ApiError) return err.message;
  if (err.name === 'AbortError') return '请求已取消';
  return err.message || String(err);
}
