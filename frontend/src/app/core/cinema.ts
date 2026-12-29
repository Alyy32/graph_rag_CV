import { Injectable, NgZone, inject } from '@angular/core';
import { ActivatedRouteSnapshot, NavigationCancel, NavigationEnd, NavigationError, Router, RouterStateSnapshot } from '@angular/router';
import { filter } from 'rxjs';
import type * as THREE_NS from 'three';

import { SCENES, SceneName, sceneFor } from './scenes';

/**
 * The page transitions, directed like film shots (scenes.ts holds the nine shots).
 *
 *   leave  — the shot's protagonist destroys the page: every block of text breaks into dust in the exact
 *            shape of its letters (the words are redrawn on a hidden canvas with their own font and colour,
 *            and every lit pixel becomes a speck — up to 60,000);
 *   cover  — the screen is covered (light by day, night by night, darkness for the black hole);
 *   arrive — the dust flies back and lands on the new page's letters, which appear under it.
 *
 * The dust is drawn by the GPU (three.js): each speck's motion is computed in the vertex shader from its
 * start, its kick and its release time, so 60,000 of them stay smooth on a modest computer. Soft round
 * sprites with perspective (the dust leaps towards the camera), trails kept on the GPU, a bloom layer
 * (a blurred half-size copy), camera shake on impacts and slow motion where the scene asks for it.
 * The shot's protagonist (meteor, comet, black hole...) is drawn on a 2D canvas above.
 */

const SELECT = 'h1, h2, h3, h4, p, li, label, .chip, .step-label, .coords, .kpi, .stats > div, mat-form-field, '
  + 'button, a.big, a.back, a.brand, a.nav-item, img, figure.sky, .card, .panel-title, .where, .demo, .notice, .question, '
  + '.verdict, .bar, .proof, .seal, .chapter-head, .cta, .promise, .final, table, .count, .companies li, mat-chip, .empty, '
  + '.panel, .hero, app-copilot-bar aside, .modes, nav.tabs, .page-head, .mail';
const CAP = 60000;

export interface Block {
  el: Element; x: number; y: number; w: number; h: number; cx: number; cy: number;
  released: boolean; revealAt: number; shown: boolean; first: number; count: number; order: number;
}

/** How a released speck moves (px, ms). mode 0: thrown (velocity, drag k, acceleration);
 * mode 1: vortex into the stage's centre (spin in radians, k = how fast it falls in); mode 2: flies to a node. */
export interface Motion {
  mode?: 0 | 1 | 2;
  vx?: number; vy?: number; vz?: number;
  ax?: number; ay?: number; az?: number;
  k?: number; spin?: number;
  nx?: number; ny?: number; nz?: number; dur?: number;
}

const VERT = `
attribute vec3 aPos; attribute vec3 aVel; attribute vec4 aT; attribute vec3 aExtra; attribute vec3 aColor;
uniform float uTime, uPhase, uSize, uCamZ, uFade; uniform vec2 uView; uniform vec3 uCenter;
varying vec3 vColor; varying float vAlpha;
void main() {
  vec3 p; float a = 1.0;
  float rnd = fract(sin(dot(aPos.xy + aColor.rg * 17.0, vec2(12.9898, 78.233))) * 43758.5453);
  vColor = aColor;
  if (uPhase < 0.5) {
    float rel = aT.x;
    if (rel < 0.0 || uTime < rel) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; vAlpha = 0.0; return; }
    float tau = uTime - rel; float mode = aT.y; float k = aT.z;
    if (mode < 0.5) {
      float drag = k > 0.0 ? (1.0 - exp(-k * tau)) / k : tau;
      p = aPos + aVel * drag + 0.5 * aExtra * tau * tau;
    } else if (mode < 1.5) {
      vec2 d0 = aPos.xy - uCenter.xy; float r0 = length(d0) + 0.001; float th0 = atan(d0.y, d0.x);
      float q = 1.0 - exp(-k * tau);
      float r = r0 * (1.0 - q);
      float th = th0 + aVel.x * q * (1.0 + 2.5 * q);
      p = vec3(uCenter.xy + vec2(cos(th), sin(th) * mix(1.0, 0.4, q)) * r, sin(rnd * 6.28 + tau * 0.006) * 80.0 * (1.0 - q));
      a *= smoothstep(3.0, 30.0, r);
    } else {
      float q = clamp(tau / max(1.0, aExtra.x), 0.0, 1.0); float e = 1.0 - pow(1.0 - q, 3.0);
      p = mix(aPos, aVel, e) + vec3(sin(rnd * 40.0 + uTime * 0.01), cos(rnd * 31.0 + uTime * 0.012), 0.0) * 4.0 * e;
    }
    a *= 1.0 - smoothstep(uFade * 0.55, uFade, tau);
  } else {
    float q = (uTime - aT.x) / aT.y;
    if (q < 0.0) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; vAlpha = 0.0; return; }
    float k = clamp(q, 0.0, 1.0); float e = 1.0 - pow(1.0 - k, 3.0);
    vec3 d = (aPos - aVel) * (1.0 - e); float s = aT.z * (1.0 - e);
    d.xy = mat2(cos(s), sin(s), -sin(s), cos(s)) * d.xy;
    vec2 dir = normalize(aVel.xy - aPos.xy + vec2(0.001));
    p = aVel + d + vec3(-dir.y, dir.x, 0.0) * sin(3.14159 * k) * aT.w;
    a *= 1.0 - smoothstep(140.0, 460.0, uTime - aT.x - aT.y);
  }
  vec4 mv = modelViewMatrix * vec4(p.x - uView.x * 0.5, uView.y * 0.5 - p.y, p.z, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = uSize * (uCamZ / max(1.0, -mv.z)) * (0.7 + rnd * 0.6);
  vAlpha = a;
}`;
const FRAG = `
uniform float uDark; varying vec3 vColor; varying float vAlpha;
void main() {
  vec2 c = gl_PointCoord - 0.5; float d2 = dot(c, c);
  if (d2 > 0.25) discard;
  float soft = exp(-d2 * 12.0), core = exp(-d2 * 55.0);
  vec3 col = vColor * (1.0 + core * uDark * 0.9);
  float a = vAlpha * soft;
  gl_FragColor = vec4(col * a, a);
}`;

/** What a scene sees: the blocks, the specks' origins, the 2D canvas for its actors, the camera. */
export class Stage {
  w = 0; h = 0; dark = false;
  top!: CanvasRenderingContext2D;
  blocks: Block[] = [];
  n = 0;
  x = new Float32Array(CAP); y = new Float32Array(CAP);
  blk = new Uint16Array(CAP);
  memo: Record<string, unknown> = {};
  center: [number, number] = [0, 0];
  fadeMs = 1400;
  time = 0;
  shakeUntil = 0; shakeAmp = 0;
  onRelease: (b: Block, motion: (i: number) => Motion) => void = () => undefined;
  hideBlock: (b: Block) => void = () => undefined;

  get accent() { return this.dark ? '#ff8a3d' : '#e2580b'; }
  /** what covers the screen while the page changes: warm paper by day, the night by night */
  get light() { return this.dark ? '#0c1322' : '#fffaf1'; }
  get ink() { return this.dark ? '#efe5d2' : '#1c2333'; }

  release(b: Block, motion: (i: number) => Motion) {
    if (b.released) return;
    b.released = true;
    this.hideBlock(b);
    this.onRelease(b, motion);
  }
  releaseAll(motion: (i: number) => Motion) { for (const b of this.blocks) this.release(b, motion); }

  /** the camera shakes for `ms` with `px` of amplitude */
  shake(px: number, ms: number) { this.shakeAmp = Math.max(this.shakeAmp, px); this.shakeUntil = Math.max(this.shakeUntil, this.time + ms); }

  glow(c: CanvasRenderingContext2D, x: number, y: number, r: number, color: string, alpha = 1) {
    if (r <= 0 || alpha <= 0) return;
    const g = c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, rgba(color, alpha)); g.addColorStop(0.3, rgba(color, alpha * 0.5)); g.addColorStop(1, rgba(color, 0));
    c.save(); if (this.dark) c.globalCompositeOperation = 'lighter';
    c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill(); c.restore();
  }
  fill(c: CanvasRenderingContext2D, color: string, alpha = 1) {
    if (alpha <= 0) return;
    c.globalAlpha = Math.min(1, alpha); c.fillStyle = color; c.fillRect(0, 0, this.w, this.h); c.globalAlpha = 1;
  }
  /** a disc of light growing from (x, y): k from 0 to 1 covers the screen */
  burst(c: CanvasRenderingContext2D, x: number, y: number, k: number, color = this.light) {
    if (k <= 0) return;
    const r = Math.hypot(Math.max(x, this.w - x), Math.max(y, this.h - y)) * 1.15 * k;
    const g = c.createRadialGradient(x, y, 0, x, y, Math.max(1, r));
    g.addColorStop(0, rgba(this.dark ? '#ffe2b0' : '#ffffff', 1));
    g.addColorStop(this.dark ? 0.35 : 0.6, rgba(color, 1));
    g.addColorStop(1, rgba(color, k > 0.95 ? 1 : 0));
    c.fillStyle = g; c.beginPath(); c.arc(x, y, Math.max(1, r), 0, Math.PI * 2); c.fill();
  }
}

export function rgba(color: string, a: number) {
  if (color.startsWith('#')) {
    const n = parseInt(color.slice(1), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${Math.max(0, Math.min(1, a))})`;
  }
  const m = color.match(/[\d.]+/g) ?? ['0', '0', '0'];
  return `rgba(${m[0]},${m[1]},${m[2]},${Math.max(0, Math.min(1, a))})`;
}
export const ease = {
  out: (k: number) => 1 - Math.pow(1 - k, 3),
  inOut: (k: number) => k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2,
  in: (k: number) => k * k * k,
};

interface Gl {
  THREE: typeof THREE_NS;
  renderer: THREE_NS.WebGLRenderer; camera: THREE_NS.PerspectiveCamera;
  scene: THREE_NS.Scene; fadeScene: THREE_NS.Scene; fadeCamera: THREE_NS.Camera;
  material: THREE_NS.ShaderMaterial; fadeMaterial: THREE_NS.ShaderMaterial;
  geometry?: THREE_NS.BufferGeometry; points?: THREE_NS.Points;
}

@Injectable({ providedIn: 'root' })
export class Cinema {
  private zone = inject(NgZone);
  private router = inject(Router);
  private stage = new Stage();
  private gl?: Gl;
  private glCanvas?: HTMLCanvasElement;
  private topCanvas?: HTMLCanvasElement;
  private bloomCanvas?: HTMLCanvasElement;
  private bloom?: CanvasRenderingContext2D;
  private shaken: HTMLElement[] = [];
  private phase: 'idle' | 'leave' | 'covered' | 'arrive' = 'idle';
  private scene: SceneName = 'galaxy';
  private last = 0;
  private frame = 0;
  private done?: () => void;
  private aPos = new Float32Array(CAP * 3); private aVel = new Float32Array(CAP * 3);
  private aT = new Float32Array(CAP * 4); private aExtra = new Float32Array(CAP * 3); private aColor = new Float32Array(CAP * 3);

  constructor() {
    this.router.events.pipe(filter(e => e instanceof NavigationEnd || e instanceof NavigationCancel
      || e instanceof NavigationError)).subscribe(() => {
      if (this.phase === 'covered') setTimeout(() => this.arrive(), 60);
    });
    // the GPU code is fetched while the student reads, not when they click
    setTimeout(() => { if (!this.calm) this.ready().catch(() => undefined); }, 2500);
  }

  get calm() { return matchMedia('(prefers-reduced-motion: reduce)').matches; }
  get busy() { return this.phase !== 'idle'; }

  async play(scene: SceneName, change: () => unknown) {
    if (this.calm || this.busy) { change(); return; }
    await this.leave(scene);
    change();
    await new Promise(r => setTimeout(r, 60));
    await this.arrive();
  }

  async leave(scene: SceneName): Promise<void> {
    if (this.calm || this.busy) return;
    this.phase = 'leave';
    try { await this.ready(); } catch { this.phase = 'idle'; return; }
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      this.scene = scene;
      this.mount();
      const s = this.stage;
      s.memo = {}; s.time = 0; s.fadeMs = 1400; s.center = [s.w / 2, s.h / 2]; s.shakeAmp = 0; s.shakeUntil = 0;
      this.collect(false);
      this.upload(0);
      s.onRelease = (b, motion) => this.released(b, motion);
      s.hideBlock = b => (b.el as HTMLElement).classList.add('cin-gone');
      this.done = resolve;
      SCENES[scene].start?.(s);
      this.run();
      setTimeout(() => { if (this.phase === 'leave') this.cover(); }, SCENES[scene].leaveMs * 1.8 + 900);
    }));
  }

  arrive(): Promise<void> {
    if (this.phase !== 'covered') return Promise.resolve();
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      const s = this.stage, scene = SCENES[this.scene];
      document.querySelectorAll('.cin-gone').forEach(el => el.classList.remove('cin-gone'));
      s.time = 0; s.shakeAmp = 0; s.shakeUntil = 0;
      this.collect(true);
      scene.arriveStart?.(s);
      for (const b of s.blocks) {
        let end = 0;
        for (let i = b.first; i < b.first + b.count; i++) {
          const [x, y, delay, dur, z = 0, spin = 0, arc = 0] = scene.origin(s, i, b);
          this.aVel.set([s.x[i], s.y[i], 0], i * 3);      // target: the letter
          this.aPos.set([x, y, z], i * 3);                 // start
          this.aT.set([delay, Math.max(1, dur), spin, arc], i * 4);
          end = Math.max(end, delay + dur);
        }
        b.revealAt = b.count ? end * 0.94 : 200 + b.order * 20;
      }
      this.upload(1);
      this.phase = 'arrive';
      this.done = resolve;
      this.run();
      setTimeout(() => { if (this.phase === 'arrive') this.finish(); }, scene.arriveMs * 1.8 + 1400);
    }));
  }

  // ------------------------------------------------------------------ frames
  private run() {
    cancelAnimationFrame(this.frame);
    this.last = performance.now();
    this.gl!.renderer.clear();
    const tick = (now: number) => {
      const s = this.stage, scene = SCENES[this.scene];
      const dt = Math.min(48, Math.max(1, now - this.last));
      this.last = now;
      s.time += dt * (scene.rate?.(s, s.time, this.phase === 'arrive') ?? 1);
      this.step(s.time, dt);
      if (this.phase === 'leave' && s.time >= scene.leaveMs) { this.cover(); return; }
      if (this.phase === 'arrive' && s.time >= scene.arriveMs && s.blocks.every(b => b.shown)) { this.finish(); return; }
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  private step(t: number, dt: number) {
    const s = this.stage, scene = SCENES[this.scene], gl = this.gl!;
    s.dark = document.documentElement.dataset['theme'] === 'dark';
    s.top.clearRect(0, 0, s.w, s.h);
    if (this.phase === 'leave') scene.leave(s, t, dt);
    else if (this.phase === 'arrive') {
      scene.arrive(s, t, dt);
      for (const b of s.blocks) if (!b.shown && t >= b.revealAt) {
        b.shown = true;
        const el = b.el as HTMLElement;
        el.classList.add('cin-shown'); el.classList.remove('cin-hidden');
        setTimeout(() => el.classList.remove('cin-shown'), 700);
      }
    }
    // the dust, on the GPU: last frame fades (trails), then this frame's specks
    const u = gl.material.uniforms;
    u['uTime'].value = t; u['uCenter'].value.set(s.center[0], s.center[1], 0); u['uFade'].value = s.fadeMs;
    u['uDark'].value = s.dark ? 1 : 0; u['uSize'].value = (s.dark ? 2.8 : 2.4) * Math.min(2, devicePixelRatio || 1);
    gl.material.blendDst = s.dark ? gl.THREE.OneFactor : gl.THREE.OneMinusSrcAlphaFactor;
    gl.fadeMaterial.uniforms['uAmount'].value = 1 - Math.pow(0.7, dt / 16.7);
    gl.renderer.render(gl.fadeScene, gl.fadeCamera);
    gl.renderer.render(gl.scene, gl.camera);
    // bloom: a blurred half-size copy of the dust and the actors, under them
    const b = this.bloom!;
    b.clearRect(0, 0, b.canvas.width, b.canvas.height);
    b.drawImage(this.glCanvas!, 0, 0, b.canvas.width, b.canvas.height);
    b.drawImage(this.topCanvas!, 0, 0, b.canvas.width, b.canvas.height);
    this.bloomCanvas!.style.mixBlendMode = s.dark ? 'screen' : 'normal';
    this.bloomCanvas!.style.opacity = s.dark ? '0.95' : '0.45';
    // the camera shakes
    const shaking = t < s.shakeUntil ? s.shakeAmp * Math.min(1, (s.shakeUntil - t) / 220) : 0;
    const transform = shaking ? `translate(${((Math.random() - .5) * 2 * shaking).toFixed(1)}px, ${((Math.random() - .5) * 2 * shaking).toFixed(1)}px)` : '';
    for (const el of this.shaken) el.style.transform = transform;
    if (!shaking) s.shakeAmp = 0;
  }

  private cover() {
    this.phase = 'covered';
    const s = this.stage;
    cancelAnimationFrame(this.frame);
    this.gl?.renderer.clear();
    this.bloom?.clearRect(0, 0, this.bloom.canvas.width, this.bloom.canvas.height);
    s.top.clearRect(0, 0, s.w, s.h);
    s.fill(s.top, SCENES[this.scene].coverColor(s));
    for (const el of this.shaken) el.style.transform = '';
    const done = this.done; this.done = undefined; done?.();
    // a second click during the shot: that navigation is already over, so no router event will
    // come to uncover the screen. With nothing left to wait for, the page arrives now.
    setTimeout(() => { if (this.phase === 'covered' && !this.router.getCurrentNavigation()) this.arrive(); }, 120);
  }

  private finish() {
    cancelAnimationFrame(this.frame);
    [this.glCanvas, this.topCanvas, this.bloomCanvas].forEach(c => c?.remove());
    for (const el of this.shaken) el.style.transform = '';
    document.querySelectorAll('.cin-hidden, .cin-gone, .cin-shown').forEach(el => el.classList.remove('cin-hidden', 'cin-gone', 'cin-shown'));
    this.phase = 'idle';
    this.stage.memo = {};
    const done = this.done; this.done = undefined; done?.();
  }

  // ------------------------------------------------------------------ GPU
  private loading?: Promise<void>;
  private ready(): Promise<void> {
    if (this.gl) return Promise.resolve();
    this.loading ??= import('three').then(THREE => {
      const canvas = document.createElement('canvas');
      const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: false, premultipliedAlpha: true, preserveDrawingBuffer: true });
      renderer.autoClear = false;
      renderer.setClearColor(0x000000, 0);
      const camera = new THREE.PerspectiveCamera(40, 1, 1, 6000);
      const material = new THREE.ShaderMaterial({
        vertexShader: VERT, fragmentShader: FRAG, transparent: true, depthTest: false, depthWrite: false,
        blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
        blendSrcAlpha: THREE.OneFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
        uniforms: { uTime: { value: 0 }, uPhase: { value: 0 }, uSize: { value: 2.4 }, uCamZ: { value: 1000 }, uFade: { value: 1400 },
          uView: { value: new THREE.Vector2(1, 1) }, uCenter: { value: new THREE.Vector3() }, uDark: { value: 0 } },
      });
      // trails: each frame, what is already drawn is multiplied by a little less than one
      const fadeMaterial = new THREE.ShaderMaterial({
        vertexShader: 'void main(){ gl_Position = vec4(position.xy, 0.0, 1.0); }',
        fragmentShader: 'uniform float uAmount; void main(){ gl_FragColor = vec4(0.0, 0.0, 0.0, uAmount); }',
        uniforms: { uAmount: { value: 0.3 } }, transparent: true, depthTest: false, depthWrite: false,
        blending: THREE.CustomBlending, blendSrc: THREE.ZeroFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
        blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
      });
      const fadeScene = new THREE.Scene();
      const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), fadeMaterial);
      quad.frustumCulled = false;
      fadeScene.add(quad);
      this.gl = { THREE, renderer, camera, scene: new THREE.Scene(), fadeScene, fadeCamera: new THREE.Camera(), material, fadeMaterial };
      this.glCanvas = canvas;
    });
    return this.loading;
  }

  private mount() {
    const s = this.stage, gl = this.gl!;
    const ratio = Math.min(2, devicePixelRatio || 1);
    s.w = innerWidth; s.h = innerHeight;
    s.dark = document.documentElement.dataset['theme'] === 'dark';
    gl.renderer.setPixelRatio(ratio);
    gl.renderer.setSize(s.w, s.h, false);
    const fov = 40, camZ = (s.h / 2) / Math.tan((fov * Math.PI / 180) / 2);
    gl.camera.aspect = s.w / s.h; gl.camera.position.set(0, 0, camZ); gl.camera.updateProjectionMatrix();
    gl.material.uniforms['uCamZ'].value = camZ;
    gl.material.uniforms['uView'].value.set(s.w, s.h);

    const glCanvas = this.glCanvas!;
    glCanvas.className = 'cinema cinema-gl';
    const top = this.topCanvas ?? document.createElement('canvas');
    top.className = 'cinema cinema-top';
    top.width = s.w * ratio; top.height = s.h * ratio;
    s.top = top.getContext('2d')!;
    s.top.setTransform(ratio, 0, 0, ratio, 0, 0);
    const bloom = this.bloomCanvas ?? document.createElement('canvas');
    bloom.className = 'cinema cinema-bloom';
    bloom.width = Math.ceil(s.w / 2); bloom.height = Math.ceil(s.h / 2);
    this.bloom = bloom.getContext('2d')!;
    for (const c of [bloom, glCanvas, top]) { c.setAttribute('aria-hidden', 'true'); document.body.appendChild(c); }
    this.topCanvas = top; this.bloomCanvas = bloom;
    this.shaken = [glCanvas, top, bloom, ...Array.from(document.querySelectorAll<HTMLElement>('main.content, app-home main, .screen'))];
  }

  /** the current specks to the GPU (phase 0: leave, 1: arrive) */
  private upload(phase: 0 | 1) {
    const gl = this.gl!, THREE = gl.THREE, n = this.stage.n;
    if (gl.points) { gl.scene.remove(gl.points); gl.geometry?.dispose(); }
    const geometry = new THREE.BufferGeometry();
    const attr = (name: string, arr: Float32Array, size: number) => {
      const a = new THREE.BufferAttribute(arr.subarray(0, Math.max(1, n) * size), size);
      a.setUsage(THREE.DynamicDrawUsage);
      geometry.setAttribute(name, a);
    };
    attr('aPos', this.aPos, 3); attr('aVel', this.aVel, 3); attr('aT', this.aT, 4); attr('aExtra', this.aExtra, 3); attr('aColor', this.aColor, 3);
    geometry.setAttribute('position', geometry.getAttribute('aPos'));
    geometry.setDrawRange(0, n);
    geometry.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 1e6);
    const points = new THREE.Points(geometry, gl.material);
    points.frustumCulled = false;
    gl.scene.add(points);
    gl.geometry = geometry; gl.points = points;
    gl.material.uniforms['uPhase'].value = phase;
  }

  /** a block breaks: its specks get their motion and start moving now */
  private released(b: Block, motion: (i: number) => Motion) {
    const t = this.stage.time;
    for (let i = b.first; i < b.first + b.count; i++) {
      const m = motion(i), mode = m.mode ?? 0;
      if (mode === 2) {
        this.aVel.set([m.nx ?? 0, m.ny ?? 0, m.nz ?? 0], i * 3);
        this.aExtra.set([m.dur ?? 500, 0, 0], i * 3);
      } else if (mode === 1) {
        this.aVel.set([m.spin ?? 3, 0, 0], i * 3);
        this.aExtra.set([0, 0, 0], i * 3);
      } else {
        this.aVel.set([m.vx ?? 0, m.vy ?? 0, m.vz ?? 0], i * 3);
        this.aExtra.set([m.ax ?? 0, m.ay ?? 0, m.az ?? 0], i * 3);
      }
      this.aT.set([t, mode, m.k ?? 0, 0], i * 4);
    }
    const geometry = this.gl?.geometry;
    if (geometry) for (const name of ['aVel', 'aT', 'aExtra']) geometry.getAttribute(name).needsUpdate = true;
  }

  // ------------------------------------------------------------------ the page as dust
  private collect(arriving: boolean) {
    const s = this.stage;
    const root = document.querySelector('main.content') ?? document.querySelector('app-home')
      ?? document.querySelector('.screen') ?? document.body;
    const all = Array.from(root.querySelectorAll(SELECT)).filter(el => {
      const r = el.getBoundingClientRect(), st = getComputedStyle(el);
      return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < s.h && r.right > 0 && r.left < s.w
        && st.visibility !== 'hidden' && st.display !== 'none' && !el.closest('header.top, app-site-help, .topbar, nav.rail');
    });
    const set = new Set(all);
    const els = all.filter(el => { for (let p = el.parentElement; p; p = p.parentElement) if (set.has(p)) return false; return true; })
      .slice(0, 140)
      .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
    const pts = els.map(el => this.specks(el));
    const total = pts.reduce((a, p) => a + p.length / 5, 0);
    const keep = Math.min(1, CAP / Math.max(1, total));
    s.blocks = []; s.n = 0;
    els.forEach((el, order) => {
      const r = el.getBoundingClientRect();
      const b: Block = { el, x: r.left, y: r.top, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2,
        released: false, revealAt: 0, shown: false, first: s.n, count: 0, order };
      const p = pts[order];
      for (let k = 0; k < p.length && s.n < CAP; k += 5) {
        if (keep < 1 && Math.random() > keep) continue;
        const i = s.n++;
        s.x[i] = p[k]; s.y[i] = p[k + 1]; s.blk[i] = s.blocks.length;
        this.aPos.set([p[k], p[k + 1], 0], i * 3);
        this.aColor.set([p[k + 2], p[k + 3], p[k + 4]], i * 3);
        this.aVel.set([0, 0, 0], i * 3); this.aExtra.set([0, 0, 0], i * 3);
        this.aT.set([-1, 0, 0, 0], i * 4);
      }
      b.count = s.n - b.first;
      s.blocks.push(b);
      if (arriving) el.classList.add('cin-hidden');
    });
  }

  /** x, y, r, g, b for every lit pixel of the block's words; a dotted outline for boxes */
  private specks(el: Element): number[] {
    const r = el.getBoundingClientRect();
    const W = Math.ceil(r.width), H = Math.ceil(r.height), out: number[] = [];
    if (W * H > 0 && W * H < 3_000_000) {
      const canvas = document.createElement('canvas');
      canvas.width = W; canvas.height = H;
      const c = canvas.getContext('2d', { willReadFrequently: true })!;
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      let drawn = 0;
      for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
        const parent = node.parentElement;
        if (!parent || !node.data.trim()) continue;
        const st = getComputedStyle(parent);
        if (st.visibility === 'hidden' || st.opacity === '0') continue;
        c.font = `${st.fontStyle} ${st.fontWeight} ${st.fontSize} ${st.fontFamily}`;
        (c as CanvasRenderingContext2D & { letterSpacing?: string }).letterSpacing = st.letterSpacing === 'normal' ? '0px' : st.letterSpacing;
        c.fillStyle = st.webkitTextFillColor && st.webkitTextFillColor !== 'rgba(0, 0, 0, 0)' ? st.webkitTextFillColor : st.color;
        const upper = st.textTransform === 'uppercase';
        for (const m of node.data.matchAll(/\S+/g)) {
          range.setStart(node, m.index!); range.setEnd(node, m.index! + m[0].length);
          const box = range.getBoundingClientRect();
          if (!box.width) continue;
          const word = upper ? m[0].toUpperCase() : m[0];
          const metrics = c.measureText(word);
          const asc = metrics.fontBoundingBoxAscent || parseFloat(st.fontSize) * 0.8;
          const desc = metrics.fontBoundingBoxDescent || parseFloat(st.fontSize) * 0.2;
          c.fillText(word, box.left - r.left, box.top - r.top + (box.height - asc - desc) / 2 + asc);
          drawn++;
        }
      }
      if (drawn) {
        const data = c.getImageData(0, 0, W, H).data;
        const step = W * H > 220_000 ? 2 : 1;
        for (let y = 0; y < H; y += step) for (let x = 0; x < W; x += step) {
          const o = (y * W + x) * 4;
          if (data[o + 3] < 120) continue;
          out.push(r.left + x, r.top + y, data[o] / 255, data[o + 1] / 255, data[o + 2] / 255);
        }
      }
    }
    const st = getComputedStyle(el);
    const boxed = st.backgroundColor !== 'rgba(0, 0, 0, 0)' || parseFloat(st.borderTopWidth) > 0 || el.matches('mat-form-field, img, figure.sky');
    if (boxed) {
      const m = (parseFloat(st.borderTopWidth) > 0 ? st.borderTopColor : 'rgb(226, 88, 11)').match(/[\d.]+/g) ?? ['226', '88', '11'];
      const [cr, cg, cb] = [+m[0] / 255, +m[1] / 255, +m[2] / 255];
      const per = 2 * (r.width + r.height);
      for (let d = 0; d < per; d += 3) {
        const [x, y] = d < r.width ? [r.left + d, r.top] : d < r.width + r.height ? [r.right, r.top + d - r.width]
          : d < 2 * r.width + r.height ? [r.right - (d - r.width - r.height), r.bottom] : [r.left, r.bottom - (d - 2 * r.width - r.height)];
        out.push(x, y, cr, cg, cb);
      }
    }
    return out;
  }
}

/** Router guard on every page: the page leaves through the shot of the page it is going to. */
export const cinemaLeave = (_c: unknown, _r: ActivatedRouteSnapshot, _s: RouterStateSnapshot, next: RouterStateSnapshot) =>
  inject(Cinema).leave(sceneFor(next?.url ?? '')).then(() => true);
