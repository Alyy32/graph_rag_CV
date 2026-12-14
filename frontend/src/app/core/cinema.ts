import { Injectable, NgZone, inject } from '@angular/core';
import { ActivatedRouteSnapshot, NavigationCancel, NavigationEnd, NavigationError, Router, RouterStateSnapshot } from '@angular/router';
import { filter } from 'rxjs';

import { SCENES, SceneName, sceneFor } from './scenes';

/**
 * The page transitions, directed like film shots (scenes.ts holds the nine shots).
 *
 * Every shot has the same three acts:
 *   leave  — the shot's protagonist (a meteor, a comet, a black hole...) destroys the page: each
 *            block of text breaks into dust in the exact shape of its letters (the words are redrawn
 *            on a hidden canvas with their own font and colour, and every lit pixel becomes a speck);
 *   cover  — the screen is covered (light, or darkness for the black hole); the page changes behind;
 *   arrive — the dust flies back from the shot's own origin and lands on the new page's letters,
 *            which fade in under it, block by block.
 * Two canvases above the page: one keeps trails (motion blur), one is cleared every frame (actors, cover).
 */

const SELECT = 'h1, h2, h3, h4, p, li, label, .chip, .step-label, .coords, .kpi, .stats > div, mat-form-field, '
  + 'button, a.big, a.back, a.brand, a.nav-item, img, figure.sky, .card, .panel-title, .where, .demo, .notice, .question, '
  + '.verdict, .bar, .proof, .seal, .chapter-head, .cta, .promise, .final, table, .count, .companies li, mat-chip, .empty, '
  + '.panel, .hero, .bar.copilot, app-copilot-bar aside, .modes, nav.tabs, .page-head';
const CAP = 7000;            // specks per act: enough for crisp letters, light enough for 60 fps

export interface Block {
  el: Element; x: number; y: number; w: number; h: number; cx: number; cy: number;
  released: boolean; revealAt: number; shown: boolean; first: number; count: number; order: number;
}

/** What a scene sees and draws with. Particles are stored as parallel typed arrays. */
export class Stage {
  w = 0; h = 0; dark = false;
  fx!: CanvasRenderingContext2D;            // trails
  top!: CanvasRenderingContext2D;           // actors and cover, cleared each frame
  blocks: Block[] = [];
  colors: string[] = [];
  n = 0;
  x = new Float32Array(CAP); y = new Float32Array(CAP);
  vx = new Float32Array(CAP); vy = new Float32Array(CAP);
  sx = new Float32Array(CAP); sy = new Float32Array(CAP);
  tx = new Float32Array(CAP); ty = new Float32Array(CAP);
  t0 = new Float32Array(CAP); dur = new Float32Array(CAP);
  life = new Float32Array(CAP);
  col = new Uint16Array(CAP); blk = new Uint16Array(CAP);
  /** 0 bound to its block (the DOM shows it), 1 free, 2 gone, 3 flying to its letter, 4 landed */
  state = new Uint8Array(CAP);
  memo: Record<string, unknown> = {};         // the scene's own actors
  streaks = false;                            // draw moving specks as lines (warp, black hole)

  get accent() { return this.dark ? '#ff8a3d' : '#e2580b'; }
  /** what covers the screen while the page changes: warm paper by day, the night by night */
  get light() { return this.dark ? '#0c1322' : '#fffaf1'; }
  get ink() { return this.dark ? '#efe5d2' : '#1c2333'; }

  /** Break a block: its specks become free with the velocity `kick` gives each one (px per ms). */
  release(b: Block, kick: (i: number) => [number, number]) {
    if (b.released) return;
    b.released = true;
    (b.el as HTMLElement).classList.add('cin-gone');
    for (let i = b.first; i < b.first + b.count; i++) {
      const [vx, vy] = kick(i);
      this.vx[i] = vx; this.vy[i] = vy; this.state[i] = 1; this.life[i] = 1;
    }
  }

  releaseAll(kick: (i: number) => [number, number]) { for (const b of this.blocks) this.release(b, kick); }

  /** Additive glow at night, normal blending on the beige paper. */
  glow(c: CanvasRenderingContext2D, x: number, y: number, r: number, color: string, alpha = 1) {
    if (r <= 0) return;
    const g = c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, rgba(color, alpha));
    g.addColorStop(0.35, rgba(color, alpha * 0.45));
    g.addColorStop(1, rgba(color, 0));
    c.save();
    if (this.dark) c.globalCompositeOperation = 'lighter';
    c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill();
    c.restore();
  }

  /** The whole screen in one colour, with `alpha`. */
  fill(c: CanvasRenderingContext2D, color: string, alpha = 1) {
    if (alpha <= 0) return;
    c.globalAlpha = Math.min(1, alpha); c.fillStyle = color; c.fillRect(0, 0, this.w, this.h); c.globalAlpha = 1;
  }

  /** A disc of light growing from (x, y): k from 0 to 1 covers the screen. */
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

/** "#rrggbb" or "rgb(r, g, b)" with an alpha. */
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
  outBack: (k: number) => 1 + 2.4 * Math.pow(k - 1, 3) + 1.4 * Math.pow(k - 1, 2),
};

@Injectable({ providedIn: 'root' })
export class Cinema {
  private zone = inject(NgZone);
  private router = inject(Router);
  private stage = new Stage();
  private canvases: HTMLCanvasElement[] = [];
  private phase: 'idle' | 'leave' | 'covered' | 'arrive' = 'idle';
  private scene: SceneName = 'galaxy';
  private start = 0;
  private last = 0;
  private frame = 0;
  private done?: () => void;

  constructor() {
    this.router.events.pipe(filter(e => e instanceof NavigationEnd || e instanceof NavigationCancel
      || e instanceof NavigationError)).subscribe(() => {
      if (this.phase === 'covered') setTimeout(() => this.arrive(), 60);
    });
  }

  get calm() { return matchMedia('(prefers-reduced-motion: reduce)').matches; }
  get busy() { return this.phase !== 'idle'; }

  /** A whole shot around a change that is not a navigation (a scroll on the home page). */
  async play(scene: SceneName, change: () => unknown) {
    if (this.calm || this.busy) { change(); return; }
    await this.leave(scene);
    change();
    await new Promise(r => setTimeout(r, 60));
    await this.arrive();
  }

  /** Act 1 and 2: resolves once the screen is covered (the router guard waits for it). */
  leave(scene: SceneName): Promise<void> {
    if (this.calm || this.busy) return Promise.resolve();
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      this.scene = scene;
      this.mount();
      this.collect(false);
      this.phase = 'leave';
      this.done = resolve;
      this.stage.memo = {};
      this.stage.streaks = false;
      SCENES[scene].start?.(this.stage);
      this.run();
      // a tab without frames (hidden) must not hold the navigation
      setTimeout(() => { if (this.phase === 'leave') this.cover(); }, SCENES[scene].leaveMs + 900);
    }));
  }

  /** Act 3: resolves once the new page is whole. */
  arrive(): Promise<void> {
    if (this.phase !== 'covered') return Promise.resolve();
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      const s = this.stage;
      document.querySelectorAll('.cin-gone').forEach(el => el.classList.remove('cin-gone'));
      this.collect(true);
      const scene = SCENES[this.scene];
      scene.arriveStart?.(s);
      for (const b of s.blocks) {
        let end = 0;
        for (let i = b.first; i < b.first + b.count; i++) {
          const [x, y, delay, dur] = scene.origin(s, i, b);
          s.sx[i] = x; s.sy[i] = y; s.x[i] = x; s.y[i] = y; s.t0[i] = delay; s.dur[i] = dur; s.state[i] = 3; s.life[i] = 1;
          end = Math.max(end, delay + dur);
        }
        b.revealAt = b.count ? end * 0.92 : 200 + b.order * 20;
      }
      this.phase = 'arrive';
      this.done = resolve;
      this.run();
      setTimeout(() => { if (this.phase === 'arrive') this.finish(); }, scene.arriveMs + 1400);
    }));
  }

  // ------------------------------------------------------------------ frames
  private run() {
    cancelAnimationFrame(this.frame);
    this.start = this.last = performance.now();
    this.stage.fx.clearRect(0, 0, this.stage.w, this.stage.h);
    const tick = (now: number) => {
      const t = now - this.start, dt = Math.min(48, Math.max(1, now - this.last));
      this.last = now;
      this.step(t, dt);
      if (this.phase === 'leave' && t >= SCENES[this.scene].leaveMs) { this.cover(); return; }
      if (this.phase === 'arrive' && t >= SCENES[this.scene].arriveMs && this.stage.blocks.every(b => b.shown)) {
        this.finish(); return;
      }
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  private step(t: number, dt: number) {
    const s = this.stage, scene = SCENES[this.scene];
    s.dark = document.documentElement.dataset['theme'] === 'dark';
    // trails: the old frame fades instead of disappearing
    s.fx.globalCompositeOperation = 'destination-out';
    s.fx.fillStyle = 'rgba(0,0,0,0.32)';
    s.fx.fillRect(0, 0, s.w, s.h);
    s.fx.globalCompositeOperation = 'source-over';
    s.top.clearRect(0, 0, s.w, s.h);
    if (this.phase === 'leave') {
      scene.leave(s, t, dt);
      for (let i = 0; i < s.n; i++) {
        if (s.state[i] !== 1) continue;
        if (scene.move) scene.move(s, i, t, dt);
        else { s.x[i] += s.vx[i] * dt; s.y[i] += s.vy[i] * dt; }
        if (s.life[i] <= 0) s.state[i] = 2;
      }
      this.draw(1);
      scene.after?.(s, t, dt);
    } else if (this.phase === 'arrive') {
      for (let i = 0; i < s.n; i++) {
        const st = s.state[i];
        if (st === 3) {
          const k = (t - s.t0[i]) / s.dur[i];
          if (k < 0) continue;
          if (k >= 1) { s.state[i] = 4; s.x[i] = s.tx[i]; s.y[i] = s.ty[i]; s.vx[i] = s.vy[i] = 0; continue; }
          const px = s.x[i], py = s.y[i];
          if (scene.path) scene.path(s, i, k);
          else { const e = ease.out(k); s.x[i] = s.sx[i] + (s.tx[i] - s.sx[i]) * e; s.y[i] = s.sy[i] + (s.ty[i] - s.sy[i]) * e; }
          s.vx[i] = (s.x[i] - px) / dt; s.vy[i] = (s.y[i] - py) / dt;
        } else if (st === 4 && s.blocks[s.blk[i]].shown) {
          s.life[i] -= dt / 260;
          if (s.life[i] <= 0) s.state[i] = 2;
        }
      }
      for (const b of s.blocks) {
        if (!b.shown && t >= b.revealAt) {
          b.shown = true;
          const el = b.el as HTMLElement;
          el.classList.add('cin-shown'); el.classList.remove('cin-hidden');
          setTimeout(() => el.classList.remove('cin-shown'), 700);
        }
      }
      scene.arrive(s, t, dt);
      this.draw(3);
    }
  }

  /** The specks, one fill colour at a time; streaks for fast scenes. */
  private draw(from: 1 | 3) {
    const s = this.stage, c = s.fx;
    if (s.dark) c.globalCompositeOperation = 'lighter';
    for (let k = 0; k < s.colors.length; k++) {
      c.fillStyle = s.colors[k];
      c.strokeStyle = s.colors[k];
      c.lineWidth = 1.4;
      for (let i = 0; i < s.n; i++) {
        const st = s.state[i];
        if (s.col[i] !== k || !(st === from || (from === 3 && st === 4))) continue;
        c.globalAlpha = Math.max(0, Math.min(1, s.life[i]));
        const speed = Math.abs(s.vx[i]) + Math.abs(s.vy[i]);
        if (s.streaks && speed > 0.25) {
          c.beginPath(); c.moveTo(s.x[i] - s.vx[i] * 14, s.y[i] - s.vy[i] * 14); c.lineTo(s.x[i], s.y[i]); c.stroke();
        } else {
          c.fillRect(s.x[i] - 0.9, s.y[i] - 0.9, 1.8, 1.8);
        }
      }
    }
    c.globalAlpha = 1;
    c.globalCompositeOperation = 'source-over';
  }

  private cover() {
    this.phase = 'covered';
    const s = this.stage;
    s.top.clearRect(0, 0, s.w, s.h);
    s.fx.clearRect(0, 0, s.w, s.h);
    s.fill(s.top, SCENES[this.scene].coverColor(s));
    const done = this.done; this.done = undefined; done?.();
  }

  private finish() {
    cancelAnimationFrame(this.frame);
    this.canvases.forEach(c => c.remove());
    this.canvases = [];
    document.querySelectorAll('.cin-hidden, .cin-gone, .cin-shown').forEach(el => el.classList.remove('cin-hidden', 'cin-gone', 'cin-shown'));
    this.phase = 'idle';
    const done = this.done; this.done = undefined; done?.();
  }

  private mount() {
    const s = this.stage;
    const ratio = Math.min(2, devicePixelRatio || 1);
    s.w = innerWidth; s.h = innerHeight;
    s.dark = document.documentElement.dataset['theme'] === 'dark';
    this.canvases.forEach(c => c.remove());
    this.canvases = ['fx', 'top'].map(name => {
      const canvas = document.createElement('canvas');
      canvas.className = `cinema cinema-${name}`;
      canvas.setAttribute('aria-hidden', 'true');
      canvas.width = s.w * ratio; canvas.height = s.h * ratio;
      document.body.appendChild(canvas);
      const ctx = canvas.getContext('2d')!;
      ctx.scale(ratio, ratio);
      if (name === 'fx') s.fx = ctx; else s.top = ctx;
      return canvas;
    });
  }

  // ------------------------------------------------------------------ the page as dust
  /** The blocks on screen and their specks: the letters' own pixels, cards and fields as dotted outlines. */
  private collect(arriving: boolean) {
    const s = this.stage;
    const root = document.querySelector('mat-sidenav-content') ?? document.querySelector('app-home')
      ?? document.querySelector('.screen') ?? document.body;
    const all = Array.from(root.querySelectorAll(SELECT)).filter(el => {
      const r = el.getBoundingClientRect(), st = getComputedStyle(el);
      return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < s.h && r.right > 0 && r.left < s.w
        && st.visibility !== 'hidden' && st.display !== 'none' && !el.closest('header.top, app-site-help, .topbar');
    });
    const set = new Set(all);
    const els = all.filter(el => { for (let p = el.parentElement; p; p = p.parentElement) if (set.has(p)) return false; return true; })
      .slice(0, 120)
      .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);

    const palette = new Map<string, number>();
    const pts: number[][] = [];                     // per block: x, y, colour index triples
    for (const el of els) pts.push(this.specks(el, palette));
    const total = pts.reduce((a, p) => a + p.length / 3, 0);
    const keep = Math.min(1, CAP / Math.max(1, total));

    s.colors = [...palette.keys()];
    s.blocks = [];
    s.n = 0;
    els.forEach((el, order) => {
      const r = el.getBoundingClientRect();
      const b: Block = { el, x: r.left, y: r.top, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2,
        released: false, revealAt: 0, shown: false, first: s.n, count: 0, order };
      const p = pts[order];
      for (let k = 0; k < p.length && s.n < CAP; k += 3) {
        if (keep < 1 && Math.random() > keep) continue;
        const i = s.n++;
        s.x[i] = s.tx[i] = p[k]; s.y[i] = s.ty[i] = p[k + 1]; s.col[i] = p[k + 2]; s.blk[i] = s.blocks.length;
        s.vx[i] = s.vy[i] = 0; s.life[i] = 1; s.state[i] = 0;
      }
      b.count = s.n - b.first;
      s.blocks.push(b);
      if (arriving) el.classList.add('cin-hidden');
    });
  }

  private specks(el: Element, palette: Map<string, number>): number[] {
    const r = el.getBoundingClientRect();
    const W = Math.ceil(r.width), H = Math.ceil(r.height);
    const out: number[] = [];
    const index = (color: string) => {
      if (!palette.has(color)) palette.set(color, palette.size);
      return palette.get(color)!;
    };
    if (W * H > 0 && W * H < 2_500_000) {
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
        c.textBaseline = 'alphabetic';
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
        const stepPx = W * H > 120_000 ? 3 : 2;
        for (let y = 0; y < H; y += stepPx) {
          for (let x = 0; x < W; x += stepPx) {
            const o = (y * W + x) * 4;
            if (data[o + 3] < 110) continue;
            out.push(r.left + x, r.top + y, index(`rgb(${data[o]},${data[o + 1]},${data[o + 2]})`));
          }
        }
      }
    }
    // a card, a field, a button: its outline as a dotted line too
    const st = getComputedStyle(el);
    const boxed = st.backgroundColor !== 'rgba(0, 0, 0, 0)' || parseFloat(st.borderTopWidth) > 0 || el.matches('mat-form-field, img, figure.sky');
    if (boxed) {
      const color = index(st.borderTopColor && parseFloat(st.borderTopWidth) > 0 ? st.borderTopColor : this.stage.accent);
      const per = Math.max(2 * (r.width + r.height) / 220, 1);
      for (let d = 0; d < 2 * (r.width + r.height); d += Math.max(5, per)) {
        const [x, y] = d < r.width ? [r.left + d, r.top] : d < r.width + r.height ? [r.right, r.top + d - r.width]
          : d < 2 * r.width + r.height ? [r.right - (d - r.width - r.height), r.bottom] : [r.left, r.bottom - (d - 2 * r.width - r.height)];
        out.push(x, y, color);
      }
    }
    return out;
  }
}

/** Router guard on every page: the page leaves through the shot of the page it is going to. */
export const cinemaLeave = (_c: unknown, _r: ActivatedRouteSnapshot, _s: RouterStateSnapshot, next: RouterStateSnapshot) =>
  inject(Cinema).leave(sceneFor(next?.url ?? '')).then(() => true);
