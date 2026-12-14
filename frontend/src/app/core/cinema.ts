import { Injectable, NgZone, inject } from '@angular/core';
import { NavigationCancel, NavigationEnd, NavigationError, Router } from '@angular/router';
import { filter } from 'rxjs';

interface Dust { x: number; y: number; vx: number; vy: number; size: number; color: string; life: number;
  /* forming: flies from the light to (tx, ty) between t0 and t0 + dur */
  sx?: number; sy?: number; tx?: number; ty?: number; t0?: number; dur?: number; }
interface Meteor { x: number; y: number; vx: number; vy: number; born: number; }
interface GalaxyStar { r: number; a: number; size: number; color: string; }

const LEAVE_MS = 950;           // the galaxy falls and swallows the page, then the light covers everything
const ARRIVE_MS = 900;          // the light fades while the dust rebuilds the new page
const TEXT = 'h1, h2, h3, h4, p, li, label, .chip, .step-label, .coords, .kpi, .stats strong, mat-form-field, '
  + 'button, a.big, img, figure.sky, .card, .panel-title, .where, .demo';

/**
 * The page transitions, directed like a film shot:
 *   1. a galaxy falls from the sky, meteors streak past;
 *   2. as it passes, each block of text breaks into dust that spirals into it;
 *   3. it collapses into a point that bursts into light, covering the screen — the page changes behind;
 *   4. the light fades and the dust flies out of it to rebuild the new page, element by element.
 * One canvas above the page (pointer-events: none). With reduced motion the change is instant.
 */
@Injectable({ providedIn: 'root' })
export class Cinema {
  private zone = inject(NgZone);
  private router = inject(Router);
  private canvas?: HTMLCanvasElement;
  private ctx?: CanvasRenderingContext2D;
  private w = 0; private h = 0;
  private dust: Dust[] = [];
  private meteors: Meteor[] = [];
  private galaxy: GalaxyStar[] = [];
  private phase: 'idle' | 'leave' | 'covered' | 'arrive' = 'idle';
  private start = 0;
  private gone: Element[] = [];
  private targets: { el: Element; top: number; done: boolean }[] = [];
  private done?: () => void;
  private frame = 0;
  /** The two shots take turns: the falling galaxy, then the flying saucer. */
  private scene: 'galaxy' | 'ufo' = 'galaxy';
  private turn = 0;

  constructor() {
    // a navigation that left under the light ends: rebuild what is now on screen
    this.router.events.pipe(filter(e => e instanceof NavigationEnd || e instanceof NavigationCancel
      || e instanceof NavigationError)).subscribe(() => {
      if (this.phase === 'covered') setTimeout(() => this.arrive(), 60);
    });
  }

  get calm() { return matchMedia('(prefers-reduced-motion: reduce)').matches; }
  get busy() { return this.phase !== 'idle'; }

  /** Destroy the view, run `change` under the light, rebuild. For changes that are not navigations (a scroll). */
  async play(change: () => unknown) {
    if (this.calm || this.busy) { change(); return; }
    await this.leave();
    change();
    await new Promise(r => setTimeout(r, 60));
    await this.arrive();
  }

  /** Steps 1 to 3; resolves when the light covers the screen (the router guard waits for it). */
  leave(): Promise<void> {
    if (this.calm || this.busy) return Promise.resolve();
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      this.mount();
      this.phase = 'leave';
      this.start = performance.now();
      this.dust = [];
      this.meteors = [];
      this.scene = this.turn++ % 2 ? 'ufo' : 'galaxy';
      this.makeGalaxy();
      this.targets = this.collect().map(el => ({ el, top: el.getBoundingClientRect().top, done: false }));
      this.done = resolve;
      this.loop();
      // a hidden tab gets no animation frames: the navigation must not wait for them
      setTimeout(() => { if (this.phase === 'leave') this.cover(); }, LEAVE_MS + 700);
    }));
  }

  /** Step 4; resolves when the page is whole again. */
  arrive(): Promise<void> {
    if (this.phase !== 'covered') return Promise.resolve();
    return this.zone.runOutsideAngular(() => new Promise<void>(resolve => {
      this.gone.forEach(el => el.classList.remove('cin-gone'));
      this.gone = [];
      this.phase = 'arrive';
      this.start = performance.now();
      this.dust = [];
      // what is on screen now: hidden, then rebuilt from the light's centre, top to bottom
      const els = this.collect().sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
      const budget = Math.max(6, Math.floor(1400 / Math.max(1, els.length)));
      els.forEach((el, i) => {
        el.classList.add('cin-hidden');
        const r = el.getBoundingClientRect();
        const color = this.colorOf(el);
        const delay = Math.min(420, i * 18);
        const n = Math.min(budget, Math.max(4, Math.round(r.width * r.height / 260)));
        // the dust comes out of the light's centre (galaxy) or falls from the saucer's beam (ufo)
        const ox = this.w / 2, oy = this.scene === 'ufo' ? this.h * 0.2 + 18 : this.h / 2;
        for (let k = 0; k < n; k++) {
          const a = Math.random() * Math.PI * 2, d = Math.random() * (this.scene === 'ufo' ? 24 : 40);
          this.dust.push({ x: ox, y: oy, vx: 0, vy: 0, size: 1.2 + Math.random() * 2.2, color, life: 1,
            sx: ox + Math.cos(a) * d, sy: oy + Math.sin(a) * d,
            tx: r.left + Math.random() * r.width, ty: r.top + Math.random() * r.height,
            t0: delay + Math.random() * 120, dur: 380 + Math.random() * 260 });
        }
        setTimeout(() => { el.classList.add('cin-shown'); el.classList.remove('cin-hidden');
          setTimeout(() => el.classList.remove('cin-shown'), 600); }, delay + 420);
      });
      this.done = resolve;
      this.loop();
      setTimeout(() => { if (this.phase === 'arrive') this.finish(); }, ARRIVE_MS + 1200);
    }));
  }

  private cover() {
    this.phase = 'covered';
    const done = this.done; this.done = undefined; done?.();
  }

  private finish() {
    this.unmount();
    const done = this.done; this.done = undefined; done?.();
  }

  // -------------------------------------------------------------- the frame loop
  private loop() {
    cancelAnimationFrame(this.frame);
    const tick = (now: number) => {
      const t = now - this.start;
      this.draw(t);
      if (this.phase === 'leave' && t >= LEAVE_MS) {
        this.cover();
        this.draw(t);                                           // keep the light up while the page changes
        return;
      }
      if (this.phase === 'arrive' && t >= ARRIVE_MS + 450) { this.finish(); return; }
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  private draw(t: number) {
    const c = this.ctx; if (!c) return;
    c.clearRect(0, 0, this.w, this.h);
    const dark = document.documentElement.dataset['theme'] === 'dark';
    const ufo = this.scene === 'ufo';
    if (this.phase === 'leave' || this.phase === 'covered') {
      if (ufo) this.drawUfoLeave(c, Math.min(t, LEAVE_MS), dark); else this.drawLeave(c, Math.min(t, LEAVE_MS), dark);
    } else if (this.phase === 'arrive') {
      if (ufo) this.drawUfoArrive(c, t, dark); else this.drawArrive(c, t, dark);
    }
  }

  private drawLeave(c: CanvasRenderingContext2D, t: number, dark: boolean) {
    const fall = Math.min(1, t / 700);
    const ease = 1 - Math.pow(1 - fall, 3);
    const gx = this.w / 2 + Math.sin(t / 260) * 30 * (1 - fall);
    const gy = -this.h * 0.2 + ease * this.h * 0.7;
    const collapse = t < 700 ? 0 : Math.min(1, (t - 700) / 180);
    const scale = (0.35 + ease * 1.1) * (1 - collapse * 0.97);
    const spin = t / 380;

    // meteors
    if (t < 520 && Math.random() < 0.22) {
      const v = 1.1 + Math.random() * 0.8;
      this.meteors.push({ x: this.w * (0.2 + Math.random() * 0.95), y: -40, vx: -v * 0.55, vy: v, born: t });
    }
    for (const m of this.meteors) {
      const age = t - m.born, x = m.x + m.vx * age, y = m.y + m.vy * age;
      const g = c.createLinearGradient(x, y, x - m.vx * 120, y - m.vy * 120);
      g.addColorStop(0, dark ? 'rgba(255,240,210,.95)' : 'rgba(226,88,11,.9)');
      g.addColorStop(1, 'rgba(255,255,255,0)');
      c.strokeStyle = g; c.lineWidth = 2; c.beginPath(); c.moveTo(x, y); c.lineTo(x - m.vx * 120, y - m.vy * 120); c.stroke();
    }

    // the page breaks as the galaxy passes over it
    for (const target of this.targets) {
      if (!target.done && (gy + 140 * scale > target.top || t > 620)) {
        target.done = true;
        this.shatter(target.el);
      }
    }

    // dust spirals into the galaxy
    const pull = 0.0009 + fall * 0.0025;
    for (const d of this.dust) {
      const dx = gx - d.x, dy = gy - d.y, dist = Math.hypot(dx, dy) || 1;
      d.vx = (d.vx + (dx / dist) * pull * 16 + (-dy / dist) * 0.32) * 0.93;
      d.vy = (d.vy + (dy / dist) * pull * 16 + (dx / dist) * 0.32) * 0.93;
      d.x += d.vx * 16 * 0.06 + dx * 0.012 * fall;
      d.y += d.vy * 16 * 0.06 + dy * 0.012 * fall;
      if (dist < 26) d.life -= 0.08;
      this.dot(c, d.x, d.y, d.size, d.color, Math.max(0, d.life));
    }

    // the galaxy: two arms of stars, tilted
    for (const s of this.galaxy) {
      const a = s.a + spin;
      const x = gx + Math.cos(a) * s.r * scale, y = gy + Math.sin(a) * s.r * scale * 0.5;
      this.dot(c, x, y, s.size * (0.6 + scale * 0.5), s.color, 0.95);
    }
    const core = c.createRadialGradient(gx, gy, 0, gx, gy, 40 * scale + 6);
    core.addColorStop(0, 'rgba(255,250,235,1)');
    core.addColorStop(1, 'rgba(255,190,120,0)');
    c.fillStyle = core; c.beginPath(); c.arc(gx, gy, 40 * scale + 6, 0, Math.PI * 2); c.fill();

    // the collapse bursts into light that covers the screen
    if (t > 820) {
      const k = Math.min(1, (t - 820) / 130);
      const r = Math.hypot(this.w, this.h) * k * k;
      this.light(c, gx, gy, r, 1, dark);
    }
    if (t >= LEAVE_MS) { c.fillStyle = this.lightColor(dark); c.fillRect(0, 0, this.w, this.h); }
  }

  private drawArrive(c: CanvasRenderingContext2D, t: number, dark: boolean) {
    // the light fades from the edges inwards
    const fade = Math.min(1, t / 520);
    c.globalAlpha = 1 - fade;
    c.fillStyle = this.lightColor(dark);
    c.fillRect(0, 0, this.w, this.h);
    c.globalAlpha = 1;
    this.light(c, this.w / 2, this.h / 2, Math.max(30, (1 - fade) * Math.hypot(this.w, this.h) * 0.5), 1 - fade * 0.7, dark);
    // dust flies out of it and lands where the new words are
    for (const d of this.dust) {
      const local = (t - (d.t0 ?? 0)) / (d.dur ?? 500);
      if (local < 0) continue;
      const k = Math.min(1, local), e = 1 - Math.pow(1 - k, 3);
      const x = d.sx! + (d.tx! - d.sx!) * e + Math.sin(k * Math.PI) * (d.ty! - d.sy!) * 0.18;
      const y = d.sy! + (d.ty! - d.sy!) * e - Math.sin(k * Math.PI) * (d.tx! - d.sx!) * 0.18;
      const alpha = k < 1 ? 1 : Math.max(0, 1 - (local - 1) * 3);
      this.dot(c, x, y, d.size, d.color, alpha);
    }
  }

  // -------------------------------------------------------------- the flying saucer
  /** It flies in, searchlights sweep the page, its beam lifts the words up, then floods the screen with light. */
  private drawUfoLeave(c: CanvasRenderingContext2D, t: number, dark: boolean) {
    const fly = Math.min(1, t / 320), e = 1 - Math.pow(1 - fly, 3);
    const sx = -140 + e * (this.w / 2 + 140), sy = this.h * 0.2 + Math.sin(t / 90) * 4;

    // searchlights sweeping the whole page
    for (let i = 0; i < 2; i++) {
      const ex = this.w / 2 + Math.sin(t / 210 + i * 2.4) * this.w * 0.62;
      this.cone(c, sx, sy + 12, 8, ex, this.h, 80, dark ? 'rgba(255,240,200,.16)' : 'rgba(255,180,100,.18)');
    }
    // the tractor beam opens under it
    const open = Math.max(0, Math.min(1, (t - 260) / 300));
    const bw = open * this.w * 0.46;
    if (open > 0) { this.cone(c, sx, sy + 14, 30, sx, this.h, bw, dark ? 'rgba(255,246,220,.5)' : 'rgba(255,236,205,.62)');
      this.beamStars(c, sx, sy + 14, 30, bw, dark); }

    // the words caught in the beam are lifted up, letter by letter
    for (const target of this.targets) {
      if (target.done) continue;
      const r = target.el.getBoundingClientRect(), cy = r.top + r.height / 2, cx = r.left + r.width / 2;
      const half = 30 + (bw - 30) * Math.max(0, (cy - sy) / (this.h - sy));
      if ((open > 0.15 && Math.abs(cx - sx) < half + r.width / 2) || t > 700) { target.done = true; this.shatter(target.el); }
    }
    for (const d of this.dust) {
      d.vy -= 0.22;
      d.vx += (sx - d.x) * 0.004;
      d.vx *= 0.94; d.vy *= 0.97;
      d.x += d.vx + Math.sin(d.y / 18) * 0.6;
      d.y += d.vy;
      if (d.y < sy + 24) d.life -= 0.12;
      this.dot(c, d.x, d.y, d.size, d.color, Math.max(0, d.life));
    }
    this.saucer(c, sx, sy, t, dark);

    // the beam floods the screen with light
    if (t > 720) {
      const k = Math.min(1, (t - 720) / 230);
      this.light(c, sx, sy + 20, Math.hypot(this.w, this.h) * k * k, 1, dark);
    }
    if (t >= LEAVE_MS) { c.fillStyle = this.lightColor(dark); c.fillRect(0, 0, this.w, this.h); }
  }

  /** The light pulls back into the beam, the saucer drops the new words in place, then leaves. */
  private drawUfoArrive(c: CanvasRenderingContext2D, t: number, dark: boolean) {
    const fade = Math.min(1, t / 450);
    c.globalAlpha = 1 - fade; c.fillStyle = this.lightColor(dark); c.fillRect(0, 0, this.w, this.h); c.globalAlpha = 1;
    const go = Math.max(0, (t - 620) / 420), g = go * go;
    const sx = this.w / 2 + g * this.w * 0.75, sy = this.h * 0.2 - g * this.h * 0.28 + Math.sin(t / 90) * 4;
    const close = Math.max(0, Math.min(1, (t - 380) / 320));
    const bw = (1 - close) * this.w * 0.46;
    if (bw > 2) { this.cone(c, this.w / 2, this.h * 0.2 + 14, 30, this.w / 2, this.h, bw, dark ? 'rgba(255,246,220,.45)' : 'rgba(255,236,205,.55)');
      this.beamStars(c, this.w / 2, this.h * 0.2 + 14, 30, bw, dark); }
    for (const d of this.dust) {
      const local = (t - (d.t0 ?? 0)) / (d.dur ?? 500);
      if (local < 0) continue;
      const k = Math.min(1, local), e = 1 - Math.pow(1 - k, 3);
      const x = d.sx! + (d.tx! - d.sx!) * e + Math.sin(k * Math.PI * 2) * 6;
      const y = d.sy! + (d.ty! - d.sy!) * e;
      this.dot(c, x, y, d.size, d.color, k < 1 ? 1 : Math.max(0, 1 - (local - 1) * 3));
    }
    if (sx < this.w + 160) this.saucer(c, sx, sy, t, dark);
  }

  private cone(c: CanvasRenderingContext2D, x1: number, y1: number, top: number, x2: number, y2: number, bottom: number, color: string) {
    const g = c.createLinearGradient(0, y1, 0, y2);
    g.addColorStop(0, color);
    g.addColorStop(1, 'rgba(255,255,255,0)');
    c.fillStyle = g;
    c.beginPath();
    c.moveTo(x1 - top, y1); c.lineTo(x1 + top, y1); c.lineTo(x2 + bottom, y2); c.lineTo(x2 - bottom, y2);
    c.closePath(); c.fill();
  }

  /** A round ship: glass dome, metal disc, a ring of blinking lights, a glow underneath. */
  private saucer(c: CanvasRenderingContext2D, x: number, y: number, t: number, dark: boolean) {
    const glow = c.createRadialGradient(x, y + 14, 2, x, y + 14, 70);
    glow.addColorStop(0, 'rgba(255,214,150,.55)'); glow.addColorStop(1, 'rgba(255,214,150,0)');
    c.fillStyle = glow; c.beginPath(); c.ellipse(x, y + 14, 70, 22, 0, 0, Math.PI * 2); c.fill();
    const dome = c.createLinearGradient(x, y - 30, x, y);
    dome.addColorStop(0, 'rgba(190,230,255,.95)'); dome.addColorStop(1, 'rgba(90,150,210,.6)');
    c.fillStyle = dome; c.beginPath(); c.ellipse(x, y - 6, 24, 20, 0, Math.PI, 0); c.fill();
    const body = c.createLinearGradient(x, y - 12, x, y + 16);
    body.addColorStop(0, dark ? '#e2e8f0' : '#3a4560'); body.addColorStop(1, dark ? '#64748b' : '#121826');
    c.fillStyle = body; c.beginPath(); c.ellipse(x, y + 2, 64, 15, 0, 0, Math.PI * 2); c.fill();
    c.strokeStyle = dark ? 'rgba(255,255,255,.5)' : 'rgba(255,255,255,.25)'; c.lineWidth = 1; c.stroke();
    const colors = ['#ff8a3d', '#fde68a', '#7dd3fc'];
    for (let i = 0; i < 9; i++) {
      const a = (i / 9) * Math.PI * 2 + t / 300, lx = x + Math.cos(a) * 50, ly = y + 4 + Math.sin(a) * 9;
      if (Math.sin(a) < -0.2) continue;                      // the far side is hidden by the disc
      this.dot(c, lx, ly, 2.4, colors[i % 3], 0.55 + 0.45 * Math.sin(t / 70 + i));
    }
    c.globalAlpha = 1;
  }

  // -------------------------------------------------------------- pieces
  private shatter(el: Element) {
    const r = el.getBoundingClientRect();
    if (r.bottom < 0 || r.top > this.h) return;
    const color = this.colorOf(el);
    const n = Math.min(70, Math.max(5, Math.round(r.width * r.height / 240)));
    for (let k = 0; k < n; k++) {
      this.dust.push({ x: r.left + Math.random() * r.width, y: r.top + Math.random() * r.height,
        vx: (Math.random() - .5) * 2.4, vy: (Math.random() - .5) * 2.4 - 0.6, size: 1.2 + Math.random() * 2.2, color, life: 1 });
    }
    el.classList.add('cin-gone');
    this.gone.push(el);
  }

  private collect(): Element[] {
    const root = document.querySelector('mat-sidenav-content') ?? document.querySelector('app-home main')
      ?? document.querySelector('.screen') ?? document.body;
    const all = Array.from(root.querySelectorAll(TEXT)).filter(el => {
      const r = el.getBoundingClientRect();
      return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < this.h && r.right > 0 && r.left < this.w
        && getComputedStyle(el).visibility !== 'hidden';
    });
    // the outermost of nested matches only (a card, not also its title)
    const set = new Set(all);
    return all.filter(el => { for (let p = el.parentElement; p; p = p.parentElement) if (set.has(p)) return false; return true; })
      .slice(0, 90);
  }

  private colorOf(el: Element) {
    const color = getComputedStyle(el).color;
    return !color || color === 'rgba(0, 0, 0, 0)' ? '#e2580b' : color;
  }

  private makeGalaxy() {
    const dark = document.documentElement.dataset['theme'] === 'dark';
    const colors = dark ? ['#ffffff', '#fde68a', '#ff8a3d', '#c7d2fe'] : ['#e2580b', '#f59e0b', '#1c2333', '#fb923c'];
    this.galaxy = Array.from({ length: 420 }, (_, i) => {
      const arm = i % 2, t = Math.pow(Math.random(), 0.7);
      return { r: 8 + t * 170, a: arm * Math.PI + t * 4.4 + (Math.random() - .5) * 0.5,
        size: 0.8 + Math.random() * (t < 0.25 ? 2.8 : 1.6), color: colors[Math.floor(Math.random() * colors.length)] };
    });
  }

  private lightColor(dark: boolean) { return dark ? '#fff6e0' : '#fffaf1'; }

  private light(c: CanvasRenderingContext2D, x: number, y: number, r: number, alpha: number, dark: boolean) {
    const g = c.createRadialGradient(x, y, 0, x, y, Math.max(1, r));
    g.addColorStop(0, `rgba(255,255,255,${alpha})`);
    g.addColorStop(0.55, dark ? `rgba(255,236,200,${alpha})` : `rgba(255,244,226,${alpha})`);
    g.addColorStop(1, 'rgba(255,170,90,0)');
    c.fillStyle = g; c.beginPath(); c.arc(x, y, Math.max(1, r), 0, Math.PI * 2); c.fill();
  }

  /** A speck of the chart's own stars: a four-point sparkle (a plain square when it is too small to see the shape). */
  private dot(c: CanvasRenderingContext2D, x: number, y: number, size: number, color: string, alpha: number) {
    if (alpha <= 0) return;
    c.globalAlpha = alpha; c.fillStyle = color;
    if (size < 1.9) {
      c.fillRect(x - size / 2, y - size / 2, size, size);
    } else {
      const r = size * 1.6, k = r * 0.24;
      c.beginPath();
      c.moveTo(x, y - r); c.lineTo(x + k, y - k); c.lineTo(x + r, y); c.lineTo(x + k, y + k);
      c.lineTo(x, y + r); c.lineTo(x - k, y + k); c.lineTo(x - r, y); c.lineTo(x - k, y - k);
      c.closePath(); c.fill();
    }
    c.globalAlpha = 1;
  }

  /** Stars twinkling inside a beam: a few sparkles along it, re-drawn at new places each frame. */
  private beamStars(c: CanvasRenderingContext2D, x: number, y: number, top: number, bottom: number, dark: boolean) {
    const colors = dark ? ['#ffffff', '#fde68a'] : ['#e2580b', '#f59e0b'];
    for (let i = 0; i < 10; i++) {
      const k = Math.random(), half = top + (bottom - top) * k;
      this.dot(c, x + (Math.random() - .5) * 2 * half, y + k * (this.h - y), 1.9 + Math.random() * 1.6,
        colors[i % 2], 0.5 + Math.random() * 0.5);
    }
  }

  private mount() {
    if (this.canvas) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'cinema';
    canvas.setAttribute('aria-hidden', 'true');
    const ratio = Math.min(2, devicePixelRatio || 1);
    this.w = innerWidth; this.h = innerHeight;
    canvas.width = this.w * ratio; canvas.height = this.h * ratio;
    document.body.appendChild(canvas);
    this.ctx = canvas.getContext('2d') ?? undefined;
    this.ctx?.scale(ratio, ratio);
    this.canvas = canvas;
  }

  private unmount() {
    cancelAnimationFrame(this.frame);
    this.canvas?.remove();
    this.canvas = undefined; this.ctx = undefined;
    this.dust = []; this.meteors = []; this.targets = [];
    document.querySelectorAll('.cin-hidden, .cin-gone').forEach(el => el.classList.remove('cin-hidden', 'cin-gone'));
    this.phase = 'idle';
  }
}

/** Router guard on every page: the page is destroyed under the light before the router leaves it. */
export const cinemaLeave = () => inject(Cinema).leave().then(() => true);
