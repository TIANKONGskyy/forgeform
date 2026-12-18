// Three.js 视口：Y-up GLB、自动取景、OrbitControls、环境光、转台地面、精确 dispose
import * as THREE from 'three';
import { GLTFLoader } from '../vendor/loaders/GLTFLoader.js';
import { OrbitControls } from '../vendor/controls/OrbitControls.js';

const TARGET_SPAN = 2.5; // 归一化后最长边（世界单位）
const FOV = 32;

function disposeMaterial(mat) {
  if (!mat) return;
  for (const key of Object.keys(mat)) {
    const val = mat[key];
    if (val && val.isTexture) {
      try { val.dispose(); } catch { /* ignore */ }
    }
  }
  try { mat.dispose(); } catch { /* ignore */ }
}

function disposeObject(root) {
  if (!root) return;
  root.traverse((obj) => {
    if (!obj.isMesh) return;
    const geo = obj.geometry;
    if (Array.isArray(geo)) geo.forEach((g) => g && g.dispose && g.dispose());
    else if (geo && geo.dispose) geo.dispose();
    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    mats.forEach(disposeMaterial);
  });
}

function makeStudioEnvCanvas() {
  const c = document.createElement('canvas');
  c.width = 1024; c.height = 512;
  const g = c.getContext('2d');
  const base = g.createLinearGradient(0, 0, 0, 512);
  base.addColorStop(0, '#2b2c30');
  base.addColorStop(0.42, '#191b1e');
  base.addColorStop(0.52, '#101214');
  base.addColorStop(1, '#050607');
  g.fillStyle = base;
  g.fillRect(0, 0, 1024, 512);

  // 暖色主光（左上，模拟熔炉/柔光箱）
  g.save();
  g.translate(300, 118);
  g.scale(1, 0.72);
  let rg = g.createRadialGradient(0, 0, 12, 0, 0, 260);
  rg.addColorStop(0, 'rgba(255, 243, 222, 1)');
  rg.addColorStop(0.34, 'rgba(255, 221, 186, .72)');
  rg.addColorStop(0.72, 'rgba(255, 200, 150, .2)');
  rg.addColorStop(1, 'rgba(255, 200, 150, 0)');
  g.fillStyle = rg;
  g.fillRect(-300, -300, 600, 600);
  g.restore();

  // 冷色补光（右上）
  g.save();
  g.translate(790, 160);
  g.scale(1, 0.8);
  rg = g.createRadialGradient(0, 0, 10, 0, 0, 220);
  rg.addColorStop(0, 'rgba(178, 226, 255, .85)');
  rg.addColorStop(0.5, 'rgba(150, 205, 245, .34)');
  rg.addColorStop(1, 'rgba(150, 205, 245, 0)');
  g.fillStyle = rg;
  g.fillRect(-260, -260, 520, 520);
  g.restore();

  // 朱砂 / 旧金 反射（左下与地平线）
  g.save();
  g.translate(120, 360);
  g.scale(1, 0.75);
  rg = g.createRadialGradient(0, 0, 8, 0, 0, 210);
  rg.addColorStop(0, 'rgba(255, 132, 86, .58)');
  rg.addColorStop(0.5, 'rgba(255, 110, 60, .22)');
  rg.addColorStop(1, 'rgba(255, 110, 60, 0)');
  g.fillStyle = rg;
  g.fillRect(-240, -240, 480, 480);
  g.restore();

  // 顶部柔光带，给光滑材质一条干净高光
  const strip = g.createLinearGradient(0, 26, 0, 86);
  strip.addColorStop(0, 'rgba(255, 252, 244, 0)');
  strip.addColorStop(0.45, 'rgba(255, 252, 244, .62)');
  strip.addColorStop(1, 'rgba(255, 252, 244, 0)');
  g.fillStyle = strip;
  g.fillRect(380, 26, 300, 60);
  return c;
}

function makeFloorCanvas() {
  const size = 1024;
  const c = document.createElement('canvas');
  c.width = size; c.height = size;
  const g = c.getContext('2d');
  const cx = size / 2; const cy = size / 2;
  const R = size * 0.5;

  const base = g.createRadialGradient(cx, cy, size * 0.04, cx, cy, R);
  base.addColorStop(0, 'rgba(42, 45, 49, .96)');
  base.addColorStop(0.5, 'rgba(26, 28, 32, .9)');
  base.addColorStop(0.84, 'rgba(16, 18, 20, .42)');
  base.addColorStop(1, 'rgba(10, 11, 13, 0)');
  g.fillStyle = base;
  g.beginPath(); g.arc(cx, cy, R, 0, Math.PI * 2); g.fill();

  // 同心刻度圈
  g.strokeStyle = 'rgba(236, 230, 218, .13)';
  g.lineWidth = 1.2;
  for (const r of [0.17, 0.28, 0.39, 0.46]) {
    g.beginPath(); g.arc(cx, cy, size * r, 0, Math.PI * 2); g.stroke();
  }
  // 外圈刻度
  g.strokeStyle = 'rgba(236, 230, 218, .23)';
  g.lineWidth = 1.3;
  for (let i = 0; i < 72; i += 1) {
    const a = (i / 72) * Math.PI * 2;
    const r0 = size * 0.455;
    const r1 = size * (i % 6 === 0 ? 0.492 : 0.472);
    g.beginPath();
    g.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
    g.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
    g.stroke();
  }
  // 十字基准线（朱砂）
  g.strokeStyle = 'rgba(255, 90, 54, .34)';
  g.lineWidth = 1.5;
  g.beginPath();
  g.moveTo(cx - size * 0.47, cy); g.lineTo(cx + size * 0.47, cy);
  g.moveTo(cx, cy - size * 0.47); g.lineTo(cx, cy + size * 0.47);
  g.stroke();
  // 内圈朱砂环 + 旧金刻度点
  g.strokeStyle = 'rgba(255, 90, 54, .55)';
  g.lineWidth = 2;
  g.beginPath(); g.arc(cx, cy, size * 0.3, 0, Math.PI * 2); g.stroke();
  g.fillStyle = 'rgba(216, 178, 106, .8)';
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
    g.beginPath();
    g.arc(cx + Math.cos(a) * size * 0.3, cy + Math.sin(a) * size * 0.3, 3.2, 0, Math.PI * 2);
    g.fill();
  }
  return c;
}

function readableLoadError(err) {
  const raw = (err && (err.message || err.type)) ? String(err.message || err.type) : '';
  if (/draco/i.test(raw)) return '该 GLB 使用 Draco 压缩，当前查看器未启用解压';
  if (/Unexpected token|JSON|Invalid|Unexpected end/i.test(raw)) return '模型文件不是有效的 GLB';
  if (/fetch|network|Failed|load|404|500/i.test(raw)) return raw ? `模型读取失败：${raw}` : '模型读取失败（文件缺失或服务未响应）';
  return raw || '未知错误';
}

export class Viewport {
  static supported() {
    try {
      const canvas = document.createElement('canvas');
      return Boolean(window.WebGLRenderingContext && (canvas.getContext('webgl2') || canvas.getContext('webgl')));
    } catch {
      return false;
    }
  }

  constructor({ mount, onContextLost, onContextRestored }) {
    if (!mount) throw new Error('缺少视口挂载节点');
    this.mount = mount;
    this.onContextLost = onContextLost || null;
    this.onContextRestored = onContextRestored || null;
    this._seq = 0;
    this._raf = 0;
    this._destroyed = false;
    this.model = null;
    this._fit = null;

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      preserveDrawingBuffer: true,
      powerPreference: 'high-performance',
    });
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.06;
    renderer.shadowMap.enabled = true;
    // three r186 起移除了 PCFSoftShadowMap；用 PCFShadowMap 避免控制台弃用告警
    renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer = renderer;
    this.canvas = renderer.domElement;
    this.canvas.setAttribute('aria-label', '三维模型预览');
    this.canvas.setAttribute('role', 'img');
    this.mount.appendChild(this.canvas);

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 0.05, 120);
    this.camera.position.set(4.6, 3.4, 6.4);

    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.075;
    this.controls.rotateSpeed = 0.82;
    this.controls.zoomSpeed = 0.86;
    this.controls.panSpeed = 0.72;
    this.controls.zoomToCursor = true;
    this.controls.screenSpacePanning = true;
    this.controls.minPolarAngle = 0.18;
    this.controls.maxPolarAngle = Math.PI * 0.495;
    this.controls.target.set(0, 1.05, 0);
    this.controls.enabled = false;

    this._buildEnvironment();
    this._buildLights();
    this._buildStage();
    this._buildFloor();

    this._onLost = (event) => {
      event.preventDefault();
      if (this.onContextLost) this.onContextLost();
    };
    this._onRestored = () => {
      if (this.onContextRestored) this.onContextRestored();
    };
    this.canvas.addEventListener('webglcontextlost', this._onLost, false);
    this.canvas.addEventListener('webglcontextrestored', this._onRestored, false);

    this._resize = this._resize.bind(this);
    this._tick = this._tick.bind(this);
    if (typeof ResizeObserver !== 'undefined') {
      this._ro = new ResizeObserver(() => this._resize());
      this._ro.observe(this.mount);
    }
    window.addEventListener('resize', this._resize, { passive: true });
    this._resize();
    this._raf = requestAnimationFrame(this._tick);
  }

  _buildEnvironment() {
    try {
      const canvas = makeStudioEnvCanvas();
      const tex = new THREE.CanvasTexture(canvas);
      tex.mapping = THREE.EquirectangularReflectionMapping;
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.needsUpdate = true;
      const pmrem = new THREE.PMREMGenerator(this.renderer);
      pmrem.compileEquirectangularShader();
      const rt = pmrem.fromEquirectangular(tex);
      this.envRT = rt;
      this.scene.environment = rt.texture;
      if ('environmentIntensity' in this.scene) this.scene.environmentIntensity = 0.82;
      tex.dispose();
      pmrem.dispose();
    } catch (err) {
      console.warn('[suite] 环境光初始化失败，改用纯灯光：', err);
    }
  }

  _buildLights() {
    const hemi = new THREE.HemisphereLight(0xfff2e2, 0x14161a, 0.5);
    this.scene.add(hemi);

    const key = new THREE.DirectionalLight(0xfff0dc, 2.25);
    key.position.set(3.6, 6.2, 4.6);
    key.target.position.set(0, 1.0, 0);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    key.shadow.camera.near = 0.5;
    key.shadow.camera.far = 22;
    key.shadow.camera.left = -4.2;
    key.shadow.camera.right = 4.2;
    key.shadow.camera.top = 4.2;
    key.shadow.camera.bottom = -4.2;
    key.shadow.bias = -0.0008;
    key.shadow.normalBias = 0.028;
    key.shadow.radius = 4;
    this.scene.add(key, key.target);
    this.keyLight = key;

    const rim = new THREE.DirectionalLight(0xa8e8ff, 1.05);
    rim.position.set(-4.8, 3.4, -4.2);
    this.scene.add(rim);

    const fill = new THREE.DirectionalLight(0xffb28c, 0.42);
    fill.position.set(-2.6, 1.6, 4.6);
    this.scene.add(fill);
  }

  _buildStage() {
    // 透明占位（场景本身透明，背景由 CSS 画）
    this.scene.background = null;
  }

  _buildFloor() {
    const floorCanvas = makeFloorCanvas();
    const floorTex = new THREE.CanvasTexture(floorCanvas);
    floorTex.colorSpace = THREE.SRGBColorSpace;
    floorTex.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    this.floorTex = floorTex;

    const floorMat = new THREE.MeshBasicMaterial({
      map: floorTex, transparent: true, depthWrite: false, opacity: 0.96, toneMapped: false, fog: false,
    });
    const floorGeo = new THREE.CircleGeometry(2.62, 96);
    const floor = new THREE.Mesh(floorGeo, floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = 0;
    floor.renderOrder = 1;
    this.floor = floor;
    this.scene.add(floor);

    const shadowMat = new THREE.ShadowMaterial({ opacity: 0.42, color: 0x000000, depthWrite: false });
    const shadowGeo = new THREE.PlaneGeometry(11, 11);
    const shadow = new THREE.Mesh(shadowGeo, shadowMat);
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.y = 0.004;
    shadow.receiveShadow = true;
    shadow.renderOrder = 2;
    this.shadowMat = shadowMat;
    this.shadowPlane = shadow;
    this.scene.add(shadow);
  }

  _resize() {
    if (this._destroyed || !this.renderer) return;
    const w = this.mount.clientWidth;
    const h = this.mount.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.renderer.setPixelRatio(dpr);
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  _tick() {
    if (this._destroyed) return;
    this._raf = requestAnimationFrame(this._tick);
    if (this.controls) this.controls.update();
    if (this.renderer && this.scene && this.camera) this.renderer.render(this.scene, this.camera);
  }

  _normalize(root) {
    root.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(root);
    if (box.isEmpty()) throw new Error('模型中没有可显示的几何体');
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z);
    if (!Number.isFinite(maxDim) || maxDim <= 0) throw new Error('模型尺寸异常');
    const scale = TARGET_SPAN / maxDim;

    const group = new THREE.Group();
    group.name = 'suite-model';
    group.add(root);
    group.scale.setScalar(scale);
    group.position.set(-center.x * scale, -box.min.y * scale, -center.z * scale);
    group.updateMatrixWorld(true);

    // 几何归一化后的尺寸（世界单位）
    const w = size.x * scale;
    const h = size.y * scale;
    const d = size.z * scale;
    const radius = 0.5 * Math.hypot(w, h, d);
    return { group, width: w, height: h, depth: d, radius: Math.max(radius, 0.35) };
  }

  _decorate(root) {
    const maxAniso = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    root.traverse((obj) => {
      if (obj.isLight || obj.isCamera) { obj.visible = false; return; }
      if (!obj.isMesh) return;
      obj.castShadow = true;
      obj.receiveShadow = true;
      const geo = obj.geometry;
      const geos = Array.isArray(geo) ? geo : [geo];
      for (const g of geos) {
        if (g && g.attributes && !g.attributes.normal && g.computeVertexNormals) g.computeVertexNormals();
      }
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const m of mats) {
        if (!m) continue;
        if ('envMapIntensity' in m) m.envMapIntensity = 0.86;
        for (const key of ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'aoMap', 'alphaMap']) {
          const t = m[key];
          if (t && t.isTexture) {
            t.anisotropy = maxAniso;
            if (key === 'map' || key === 'emissiveMap') t.colorSpace = THREE.SRGBColorSpace;
          }
        }
        if (m.isMeshStandardMaterial || m.isMeshPhysicalMaterial) m.needsUpdate = true;
      }
    });
  }

  _computeFit() {
    if (!this._fit) return;
    const { radius, height } = this._fit;
    const vHalf = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const aspect = Math.max(0.35, this.camera.aspect || 1);
    const hHalf = Math.atan(Math.tan(vHalf) * aspect);
    const half = Math.min(vHalf, hHalf);
    const dist = (radius / Math.sin(half)) * 1.2;
    const targetY = height * 0.47;
    const az = 0.62;
    const el = 0.27;
    const target = new THREE.Vector3(0, targetY, 0);
    const pos = new THREE.Vector3(
      dist * Math.cos(el) * Math.sin(az),
      targetY + dist * Math.sin(el),
      dist * Math.cos(el) * Math.cos(az)
    );
    this.controls.minDistance = Math.max(radius * 1.15, 0.8);
    this.controls.maxDistance = Math.max(dist * 3.4, radius * 6);
    this.controls.maxPolarAngle = Math.PI * 0.495;
    this.controls.target.copy(target);
    this.camera.position.copy(pos);
    this.camera.near = Math.max(0.02, dist * 0.02);
    this.camera.far = Math.max(80, dist * 12);
    this.camera.updateProjectionMatrix();
    this.controls.update();
  }

  resetView() {
    if (!this.model || !this._fit) return false;
    this._computeFit();
    return true;
  }

  disposeModel() {
    if (!this.model) return;
    this.scene.remove(this.model);
    disposeObject(this.model);
    this.model = null;
    this._fit = null;
    this.controls.enabled = false;
  }

  async load(url, { onProgress } = {}) {
    if (!this.renderer) throw new Error('WebGL 渲染器不可用');
    const seq = this._seq + 1;
    this._seq = seq;
    this.disposeModel();
    const loader = new GLTFLoader();
    const gltf = await new Promise((resolve, reject) => {
      loader.load(
        url,
        resolve,
        (evt) => {
          if (seq !== this._seq) return;
          if (onProgress && evt && evt.total) {
            onProgress(Math.max(0, Math.min(100, Math.round((evt.loaded / evt.total) * 100))));
          }
        },
        (err) => reject(err || new Error('模型加载失败'))
      );
    }).catch((err) => {
      throw new Error(readableLoadError(err));
    });
    if (this._destroyed || seq !== this._seq) {
      disposeObject(gltf && gltf.scene);
      return false;
    }
    const root = gltf.scene || (gltf.scenes && gltf.scenes[0]);
    if (!root) throw new Error('GLB 中没有场景');
    this._decorate(root);
    const fit = this._normalize(root);
    this._fit = { radius: fit.radius, height: fit.height, width: fit.width, depth: fit.depth };
    this.model = fit.group;
    this.scene.add(fit.group);
    this.controls.enabled = true;
    this._computeFit();
    return true;
  }

  snapshot() {
    if (!this.renderer) return '';
    this.renderer.render(this.scene, this.camera);
    try {
      return this.canvas.toDataURL('image/png');
    } catch {
      return '';
    }
  }

  get hasModel() {
    return Boolean(this.model);
  }

  dispose() {
    if (this._destroyed) return;
    this._destroyed = true;
    this._seq += 1;
    cancelAnimationFrame(this._raf);
    window.removeEventListener('resize', this._resize);
    if (this._ro) { try { this._ro.disconnect(); } catch { /* ignore */ } }
    if (this.canvas) {
      this.canvas.removeEventListener('webglcontextlost', this._onLost);
      this.canvas.removeEventListener('webglcontextrestored', this._onRestored);
    }
    this.disposeModel();
    try {
      if (this.floor) { this.floor.geometry.dispose(); this.floor.material.dispose(); }
      if (this.floorTex) this.floorTex.dispose();
      if (this.shadowPlane) { this.shadowPlane.geometry.dispose(); this.shadowMat.dispose(); }
      if (this.envRT) this.envRT.dispose();
      this.controls.dispose();
      this.renderer.dispose();
      this.renderer.forceContextLoss();
    } catch { /* ignore */ }
    if (this.canvas && this.canvas.parentNode) this.canvas.parentNode.removeChild(this.canvas);
    this.renderer = null;
    this.scene = null;
    this.camera = null;
    this.controls = null;
    this.model = null;
  }
}

export default Viewport;
