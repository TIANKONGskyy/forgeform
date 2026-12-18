// 内联 SVG 图标（全离线，无图标字体/外部资源）
const ICONS = {
  spark: '<path d="M12 3.2 14 9.8l6.8 2.2L14 14.2 12 20.8 10 14.2 3.2 12 10 9.8 12 3.2Z"/><path d="M19 16.6c.2 1.5.9 2.2 2.4 2.4-1.5.2-2.2.9-2.4 2.4-.2-1.5-.9-2.2-2.4-2.4 1.5-.2 2.2-.9 2.4-2.4Z"/>',
  user: '<circle cx="12" cy="8" r="3.4"/><path d="M4.8 20c.5-3.6 3.4-5.6 7.2-5.6s6.7 2 7.2 5.6"/>',
  check: '<path d="m4.5 12.5 4.8 4.8L19.5 7"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  alert: '<path d="M12 3.5 22 20H2L12 3.5Z"/><path d="M12 9.5v4.6M12 17.1v.2"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.8v.2"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.6-3.6M4 5v4h4M4 13a8 8 0 0 0 14.6 3.6M20 19v-4h-4"/>',
  compare: '<rect x="3" y="5" width="7.2" height="14" rx="1.2"/><rect x="13.8" y="5" width="7.2" height="14" rx="1.2"/>',
  upload: '<path d="M12 16V5m0 0 3.5 3.5M12 5 8.5 8.5M5 16v2a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-2"/>',
  download: '<path d="M12 4v11m0 0 3.5-3.5M12 15l-3.5-3.5M5 17v1.5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V17"/>',
  eye: '<path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z"/><circle cx="12" cy="12" r="2.6"/>',
  restore: '<path d="M4 11a8 8 0 1 1 2.3 6.3M4 5v4h4"/><path d="M12 8.5V12l2.4 1.6"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="m4 17 5-4.5 4 3.5 3-2.5 4 3.5"/>',
  send: '<path d="M12 19V5m0 0-5.5 5.5M12 5l5.5 5.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  film: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  cube: '<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9"/>',
  folder: '<path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5v-10Z"/>',
  arrowUp: '<path d="M12 19V5m0 0-5.5 5.5M12 5l5.5 5.5"/>',
  arrowDown: '<path d="M12 5v14m0 0 5.5-5.5M12 19l-5.5-5.5"/>',
  imagePlus: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m4 17 5-4.5 4 3.5 3-2.5 4 3.5"/><path d="M17.5 3v4M15.5 5h4"/>',
  trash: '<path d="M4 7h16M9 7V4.5h6V7M6.5 7l.8 12a1 1 0 0 0 1 .9h7.4a1 1 0 0 0 1-.9L17.5 7"/>',
  arrowRight: '<path d="M5 12h14m0 0-6-6m6 6-6 6"/>',
  folderOpen: '<path d="M3.5 8V6.5A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5V10"/><path d="M3.5 10h17.2a1 1 0 0 1 .96 1.28l-1.8 7A1.5 1.5 0 0 1 18.4 19H5a1.5 1.5 0 0 1-1.5-1.5V10Z"/>',
};

export function icon(name, size = 14, extraClass = '') {
  const body = ICONS[name] || '';
  return `<svg class="ico${extraClass ? ' ' + extraClass : ''}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export function hasIcon(name) { return Boolean(ICONS[name]); }
