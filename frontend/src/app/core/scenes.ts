import type { Block, Stage } from './cinema';
import { ease, rgba } from './cinema';

/**
 * The nine shots of the page transitions (the engine is cinema.ts). Each page has its own:
 *   home → galaxy · its sections → aurora · sign-in → black hole · sign-up → supernova
 *   Mon CV → meteor shower · Mes CV → comet · Mes atouts → constellation
 *   Où postuler / offres → hyperspace · candidatures → flying saucer · conseiller → aurora
 *   any other page → supernova.
 * Colours follow the theme: ink, orange and gold on paper; cream, gold and violet glowing on the night.
 */
export type SceneName = 'galaxy' | 'aurora' | 'blackhole' | 'supernova' | 'meteors' | 'comet' | 'constellation' | 'warp' | 'ufo';

export interface Scene {
  leaveMs: number;
  arriveMs: number;
  coverColor(s: Stage): string;
  start?(s: Stage): void;
  leave(s: Stage, t: number, dt: number): void;
  move?(s: Stage, i: number, t: number, dt: number): void;
  after?(s: Stage, t: number, dt: number): void;
  arriveStart?(s: Stage): void;
  /** where speck i of block b starts when the new page is built: [x, y, delay ms, duration ms] */
  origin(s: Stage, i: number, b: Block): [number, number, number, number];
  path?(s: Stage, i: number, k: number): void;
  arrive(s: Stage, t: number, dt: number): void;
}

export function sceneFor(url: string): SceneName {
  const page = url.split(/[?#]/)[0].split('/')[1] ?? '';
  const map: Record<string, SceneName> = {
    '': 'galaxy', connexion: 'blackhole', inscription: 'supernova', profil: 'meteors', cv: 'comet',
    competences: 'constellation', metiers: 'constellation', entreprises: 'warp', offres: 'warp',
    candidatures: 'ufo', conseiller: 'aurora',
  };
  return map[page] ?? 'supernova';
}

// ------------------------------------------------------------------ shared pieces
const T = (s: Stage) => s.dark
  ? { ink: '#efe5d2', accent: '#ff8a3d', gold: '#fde68a', violet: '#c7d2fe', star: '#ffffff', core: '#fff3d6' }
  : { ink: '#1c2333', accent: '#e2580b', gold: '#f59e0b', violet: '#4d566a', star: '#1c2333', core: '#ffffff' };
const R = Math.random;
const clamp = (k: number) => Math.max(0, Math.min(1, k));
const dist = (s: Stage, b: Block) => Math.hypot(b.cx - s.w / 2, b.cy - s.h / 2);
/** the new page's light (or night) lifts, the specks are already on their way */
function lift(s: Stage, t: number, ms = 320) { s.fill(s.top, s.light, 1 - ease.out(clamp(t / ms))); }

/** a four-point sparkle, the chart's own star */
function sparkle(c: CanvasRenderingContext2D, x: number, y: number, r: number, color: string, alpha = 1) {
  if (r <= 0 || alpha <= 0) return;
  const k = r * 0.22;
  c.globalAlpha = Math.min(1, alpha); c.fillStyle = color;
  c.beginPath();
  c.moveTo(x, y - r); c.lineTo(x + k, y - k); c.lineTo(x + r, y); c.lineTo(x + k, y + k);
  c.lineTo(x, y + r); c.lineTo(x - k, y + k); c.lineTo(x - r, y); c.lineTo(x - k, y - k);
  c.closePath(); c.fill(); c.globalAlpha = 1;
}

/** a glowing body with a tapered tail behind it (meteors, the comet) */
function streak(s: Stage, x: number, y: number, vx: number, vy: number, len: number, width: number, head: string, tail: string, alpha = 1) {
  const c = s.top, sp = Math.hypot(vx, vy) || 1, ux = vx / sp, uy = vy / sp, px = -uy, py = ux;
  const bx = x - ux * len, by = y - uy * len;
  const g = c.createLinearGradient(x, y, bx, by);
  g.addColorStop(0, rgba(head, alpha)); g.addColorStop(0.25, rgba(tail, alpha * 0.7)); g.addColorStop(1, rgba(tail, 0));
  c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
  c.fillStyle = g; c.beginPath();
  c.moveTo(x + px * width, y + py * width); c.lineTo(bx, by); c.lineTo(x - px * width, y - py * width);
  c.arc(x, y, width, Math.atan2(-py, -px), Math.atan2(py, px)); c.closePath(); c.fill(); c.restore();
  s.glow(c, x, y, width * 4, head, alpha);
  c.globalAlpha = alpha; c.fillStyle = '#ffffff'; c.beginPath(); c.arc(x, y, width * 0.55, 0, Math.PI * 2); c.fill(); c.globalAlpha = 1;
}

/** embers left on the trail canvas (they fade with the trails) */
function embers(s: Stage, x: number, y: number, n: number, spread: number, color: string) {
  const c = s.fx;
  c.fillStyle = color;
  for (let k = 0; k < n; k++) c.fillRect(x + (R() - .5) * spread, y + (R() - .5) * spread, 1.6, 1.6);
}

/** default motion of a free speck: drag, a little gravity, a slow fade */
function drift(s: Stage, i: number, dt: number, gravity = 0, fade = 1300) {
  s.vy[i] += gravity * dt; s.vx[i] *= Math.pow(0.996, dt); s.vy[i] *= Math.pow(0.996, dt);
  s.x[i] += s.vx[i] * dt; s.y[i] += s.vy[i] * dt; s.life[i] -= dt / fade;
}

// ================================================================== 1. meteor shower (Mon CV)
interface Meteor { x0: number; y0: number; vx: number; vy: number; born: number; hit: number; target?: Block; done: boolean; size: number }
const meteors: Scene = {
  leaveMs: 1180, arriveMs: 1050,
  coverColor: s => s.light,
  start(s) {
    s.memo['meteors'] = []; s.memo['impacts'] = []; s.memo['next'] = 0;
    s.memo['queue'] = [...s.blocks].sort(() => R() - .5);
  },
  leave(s, t) {
    const list = s.memo['meteors'] as Meteor[], impacts = s.memo['impacts'] as { x: number; y: number; t: number; big?: boolean }[];
    const queue = s.memo['queue'] as Block[];
    while (t >= (s.memo['next'] as number) && t < 760) {
      const target = queue.find(b => !b.released && !list.some(m => m.target === b));
      const tx = target ? target.cx : R() * s.w, ty = target ? target.cy : R() * s.h * 0.8;
      const speed = 1.7 + R() * 0.5, vx = -0.42 * speed, vy = 0.9 * speed, fly = 240 + R() * 80;
      list.push({ x0: tx - vx * fly, y0: ty - vy * fly, vx, vy, born: t, hit: t + fly, target, done: false, size: 2.2 + R() * 1.6 });
      s.memo['next'] = (s.memo['next'] as number) + 55 + R() * 40;
    }
    // the final meteor, bigger, aimed at the centre
    if (!s.memo['big'] && t > 640) {
      const fly = 360, vx = -1.0, vy = 1.35;
      list.push({ x0: s.w / 2 - vx * fly, y0: s.h / 2 - vy * fly, vx, vy, born: t, hit: t + fly, done: false, size: 7 });
      s.memo['big'] = true;
    }
    const p = T(s);
    for (const m of list) {
      if (m.done) continue;
      const age = Math.min(t, m.hit) - m.born, x = m.x0 + m.vx * age, y = m.y0 + m.vy * age;
      if (t >= m.hit) {
        m.done = true;
        impacts.push({ x, y, t, big: m.size > 5 });
        const kick = (i: number): [number, number] => {
          const dx = s.x[i] - x, dy = s.y[i] - y, d = Math.hypot(dx, dy) || 1, f = 0.18 + R() * 0.5;
          return [dx / d * f, dy / d * f - 0.28];
        };
        if (m.target) s.release(m.target, kick);
        if (m.size > 5) s.releaseAll(kick);
        continue;
      }
      streak(s, x, y, m.vx, m.vy, 120 + m.size * 30, m.size, p.core, p.accent);
      embers(s, x - m.vx * 10, y - m.vy * 10, 3, 10, p.gold);
    }
    for (const im of impacts) {
      const a = t - im.t, k = a / (im.big ? 420 : 300);
      if (k > 1) continue;
      s.top.strokeStyle = rgba(p.gold, 1 - k); s.top.lineWidth = im.big ? 4 : 2;
      s.top.beginPath(); s.top.arc(im.x, im.y, a * (im.big ? 0.9 : 0.32), 0, Math.PI * 2); s.top.stroke();
      s.glow(s.top, im.x, im.y, (im.big ? 120 : 40) * (1 - k * 0.5), p.gold, 1 - k);
    }
    const big = impacts.find(i => i.big);
    if (big) s.burst(s.top, big.x, big.y, ease.in(clamp((t - big.t) / 190)));
  },
  move(s, i, t, dt) { drift(s, i, dt, 0.0011, 1400); },
  origin(s, i, b) {
    const fall = 80 + R() * 260;
    return [s.tx[i] + 0.42 / 0.9 * (s.ty[i] + fall), -fall, Math.min(520, b.order * 14) + R() * 160, 430 + R() * 220];
  },
  path(s, i, k) {
    const e = ease.inOut(k);
    s.x[i] = s.sx[i] + (s.tx[i] - s.sx[i]) * e; s.y[i] = s.sy[i] + (s.ty[i] - s.sy[i]) * e;
  },
  arrive(s, t) {
    lift(s, t);
    if (t < 650 && R() < 0.35) {
      const x = R() * s.w * 1.2, a = t / 650;
      streak(s, x - a * 200, -20 + a * s.h * 0.5, -0.6, 1.3, 140, 2, T(s).core, T(s).accent, 1 - a);
    }
  },
};

// ================================================================== 2. galaxy (home)
interface Star { r: number; a: number; size: number; color: string; tw: number }
const galaxy: Scene = {
  leaveMs: 1150, arriveMs: 1050,
  coverColor: s => s.light,
  start(s) {
    const p = T(s);
    s.memo['stars'] = Array.from({ length: 1200 }, (_, i) => {
      const arm = i % 3, u = Math.pow(R(), 0.65);
      const color = u < 0.15 ? p.core : u < 0.45 ? p.gold : u < 0.8 ? p.accent : (R() < .5 ? p.violet : p.ink);
      return { r: 6 + u * 200, a: arm * (Math.PI * 2 / 3) + u * 5 + (R() - .5) * (0.35 + u * 0.5), size: 0.6 + R() * (u < .2 ? 2 : 1.3), color, tw: R() * 6 } as Star;
    });
  },
  leave(s, t) {
    const fall = ease.out(clamp(t / 760)), collapse = ease.in(clamp((t - 760) / 180));
    const gx = s.w / 2 + Math.sin(t / 280) * 24 * (1 - fall), gy = -s.h * 0.25 + fall * s.h * 0.75;
    const scale = (0.35 + fall * 1.15) * (1 - collapse * 0.97), spin = t / 360;
    s.memo['g'] = [gx, gy, scale];
    for (const b of s.blocks) if (!b.released && (gy + 160 * scale > b.cy || t > 720)) s.release(b, () => [(R() - .5) * 0.25, (R() - .5) * 0.25]);
    const c = s.top;
    s.glow(c, gx, gy, 260 * scale, T(s).accent, 0.35);
    for (const st of s.memo['stars'] as Star[]) {
      const a = st.a + spin * (1.4 - st.r / 220), x = gx + Math.cos(a) * st.r * scale, y = gy + Math.sin(a) * st.r * scale * 0.42;
      c.globalAlpha = 0.65 + 0.35 * Math.sin(t / 90 + st.tw); c.fillStyle = st.color;
      c.fillRect(x - st.size / 2, y - st.size / 2, st.size * (0.7 + scale * 0.4), st.size * (0.7 + scale * 0.4));
    }
    c.globalAlpha = 1;
    s.glow(c, gx, gy, 70 * scale + 8, T(s).core, 1);
    sparkle(c, gx, gy, 18 * scale + 4, T(s).core, 0.9);
    s.burst(c, gx, gy, ease.in(clamp((t - 930) / 220)));
  },
  move(s, i, t, dt) {
    const [gx, gy, scale] = (s.memo['g'] as number[]) ?? [s.w / 2, s.h / 2, 1];
    const dx = gx - s.x[i], dy = gy - s.y[i], d = Math.hypot(dx, dy) || 1;
    s.vx[i] += (dx / d * 0.0011 - dy / d * 0.0014) * dt; s.vy[i] += (dy / d * 0.0011 + dx / d * 0.0014) * dt;
    s.vx[i] *= Math.pow(0.992, dt); s.vy[i] *= Math.pow(0.992, dt);
    s.x[i] += s.vx[i] * dt; s.y[i] += s.vy[i] * dt;
    if (d < 26 * scale + 6) s.life[i] -= dt / 90;
  },
  origin(s, i, b) {
    const a = R() * Math.PI * 2, r = R() * 30;
    return [s.w / 2 + Math.cos(a) * r, s.h / 2 + Math.sin(a) * r * 0.45, 80 + Math.min(480, b.order * 12) + R() * 160, 560 + R() * 260];
  },
  path(s, i, k) {
    const e = ease.out(k), th = (1 - e) * 2.6;
    const dx = (s.sx[i] - s.tx[i]) * (1 - e), dy = (s.sy[i] - s.ty[i]) * (1 - e);
    s.x[i] = s.tx[i] + dx * Math.cos(th) - dy * Math.sin(th); s.y[i] = s.ty[i] + dx * Math.sin(th) + dy * Math.cos(th);
  },
  arrive(s, t) {
    lift(s, t, 380);
    const k = clamp(t / 600);
    if (k < 1) { s.glow(s.top, s.w / 2, s.h / 2, 140 * (1 - k), T(s).core, 1 - k); sparkle(s.top, s.w / 2, s.h / 2, 26 * (1 - k), T(s).core, 1 - k); }
  },
};

// ================================================================== 3. comet (Mes CV)
function cometAt(s: Stage, u: number, back = false): [number, number] {
  const k = back ? 1 - u : u;
  const ax = -140, ay = s.h * 0.16, cx = s.w * 0.45, cy = -s.h * 0.05, bx = s.w + 180, by = s.h * 0.74;
  const x = (1 - k) * (1 - k) * ax + 2 * (1 - k) * k * cx + k * k * bx, y = (1 - k) * (1 - k) * ay + 2 * (1 - k) * k * cy + k * k * by;
  return [x, y];
}
function drawComet(s: Stage, u: number, back: boolean, alpha = 1) {
  const [x, y] = cometAt(s, u, back), [x2, y2] = cometAt(s, Math.min(1, u + 0.01), back);
  const vx = (x2 - x) || 0.01, vy = y2 - y, p = T(s);
  // ion tail: thin and straight, dust tail: wide and curved
  const sp = Math.hypot(vx, vy) || 1;
  s.top.save(); s.top.strokeStyle = rgba(p.violet, 0.5 * alpha); s.top.lineWidth = 1.5;
  s.top.beginPath(); s.top.moveTo(x, y); s.top.lineTo(x - vx / sp * 420, y - vy / sp * 420 - 30); s.top.stroke(); s.top.restore();
  streak(s, x, y, vx, vy, 300, 13, p.core, p.gold, alpha);
  streak(s, x, y, vx, vy + sp * 0.18, 220, 8, p.gold, p.accent, alpha * 0.8);
  embers(s, x - vx / sp * 30, y - vy / sp * 30, 8, 26, p.gold);
}
const comet: Scene = {
  leaveMs: 1120, arriveMs: 1100,
  coverColor: s => s.light,
  leave(s, t) {
    const u = ease.inOut(clamp(t / 880)), [hx, hy] = cometAt(s, u);
    s.memo['h'] = [hx, hy];
    for (const b of s.blocks) if (!b.released && (hx > b.x - 30 || t > 860)) {
      s.release(b, () => [0.55 + R() * 0.5, 0.12 + (R() - .5) * 0.5]);
    }
    if (u < 1) drawComet(s, u, false);
    s.burst(s.top, Math.min(hx, s.w - 40), Math.min(hy, s.h - 40), ease.in(clamp((t - 900) / 210)));
  },
  move(s, i, t, dt) {
    const [hx, hy] = (s.memo['h'] as number[]) ?? [s.w, s.h / 2];
    s.vx[i] += (hx - s.x[i]) * 0.0000045 * dt; s.vy[i] += (hy - s.y[i]) * 0.0000045 * dt;
    drift(s, i, dt, 0, 1200);
  },
  arriveStart(s) {
    // when the comet, coming back, passes over each x
    const table: number[] = [];
    for (let k = 0; k <= 100; k++) table.push(cometAt(s, ease.inOut(k / 100), true)[0]);
    s.memo['table'] = table;
  },
  origin(s, i) {
    const table = s.memo['table'] as number[];
    let k = 0;
    while (k < 100 && table[k] > s.tx[i]) k++;
    const u = ease.inOut(k / 100), [x, y] = cometAt(s, u, true);
    return [x + (R() - .5) * 18, y + (R() - .5) * 18, (k / 100) * 850 + R() * 60, 380 + R() * 220];
  },
  path(s, i, k) {
    const e = ease.out(k);
    s.x[i] = s.sx[i] + (s.tx[i] - s.sx[i]) * e; s.y[i] = s.sy[i] + (s.ty[i] - s.sy[i]) * e + Math.sin(k * Math.PI) * 26;
  },
  arrive(s, t) {
    lift(s, t, 280);
    const u = clamp(t / 850);
    if (u < 1) drawComet(s, ease.inOut(u), true);
  },
};

// ================================================================== 4. hyperspace (Où postuler)
interface Ray { a: number; r: number; v: number; color: string }
function drawRays(s: Stage, dt: number, speed: number, alpha: number) {
  const c = s.top, max = Math.hypot(s.w, s.h) * 0.6;
  c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
  c.lineCap = 'round';
  for (const r of s.memo['rays'] as Ray[]) {
    r.r += r.v * speed * dt * 0.35;
    if (r.r > max) r.r = 10 + R() * 40;
    const len = Math.min(r.r * 0.9, 6 + speed * speed * 3 * r.v), cos = Math.cos(r.a), sin = Math.sin(r.a);
    c.strokeStyle = rgba(r.color, alpha * Math.min(1, r.r / 120)); c.lineWidth = 0.8 + r.v * 1.2;
    c.beginPath(); c.moveTo(s.w / 2 + cos * (r.r - len), s.h / 2 + sin * (r.r - len)); c.lineTo(s.w / 2 + cos * r.r, s.h / 2 + sin * r.r); c.stroke();
  }
  c.restore();
}
const warp: Scene = {
  leaveMs: 1050, arriveMs: 1000,
  coverColor: s => s.light,
  start(s) {
    s.streaks = true;
    const p = T(s);
    s.memo['rays'] = Array.from({ length: 360 }, () => ({ a: R() * Math.PI * 2, r: 20 + R() * Math.hypot(s.w, s.h) * 0.5, v: 0.4 + R() * 0.8,
      color: [p.ink, p.accent, p.gold, p.violet][Math.floor(R() * 4)] }) as Ray);
  },
  leave(s, t, dt) {
    const max = Math.hypot(s.w, s.h) / 2, speedUp = 1 + ease.in(clamp(t / 900)) * 9;
    for (const b of s.blocks) if (!b.released && t > 80 + dist(s, b) / max * 380) {
      s.release(b, i => { const dx = s.x[i] - s.w / 2, dy = s.y[i] - s.h / 2, d = Math.hypot(dx, dy) || 1; return [dx / d * 0.08, dy / d * 0.08]; });
    }
    drawRays(s, dt, speedUp, 1);
    s.glow(s.top, s.w / 2, s.h / 2, 40 + t * 0.12, T(s).core, clamp(t / 700));
    s.burst(s.top, s.w / 2, s.h / 2, ease.in(clamp((t - 820) / 230)));
  },
  move(s, i, t, dt) {
    const dx = s.x[i] - s.w / 2, dy = s.y[i] - s.h / 2, d = Math.hypot(dx, dy) || 1, a = 0.0009 + d * 0.0000075;
    s.vx[i] += dx / d * a * dt; s.vy[i] += dy / d * a * dt;
    s.x[i] += s.vx[i] * dt; s.y[i] += s.vy[i] * dt;
    if (s.x[i] < -40 || s.x[i] > s.w + 40 || s.y[i] < -40 || s.y[i] > s.h + 40) s.life[i] = 0;
  },
  arriveStart(s) { s.streaks = true; },
  origin(s, i) {
    const max = Math.hypot(s.w, s.h) / 2, dx = s.tx[i] - s.w / 2, dy = s.ty[i] - s.h / 2, d = Math.hypot(dx, dy);
    return [s.w / 2 + dx * 0.06, s.h / 2 + dy * 0.06, R() * 140 + d / max * 160, 520 + R() * 200];
  },
  path(s, i, k) {
    const e = 1 - Math.pow(2, -10 * k);
    s.x[i] = s.sx[i] + (s.tx[i] - s.sx[i]) * e; s.y[i] = s.sy[i] + (s.ty[i] - s.sy[i]) * e;
  },
  arrive(s, t, dt) {
    lift(s, t, 260);
    const slow = 1 - clamp(t / 700);
    if (slow > 0) drawRays(s, dt, 1 + slow * 8, slow);
  },
};

// ================================================================== 5. black hole (sign-in)
interface DiskBit { r: number; a: number; v: number; color: string; size: number }
const holeColor = (s: Stage) => s.dark ? '#02040a' : '#141a28';
function drawHole(s: Stage, x: number, y: number, R0: number, t: number, alpha = 1) {
  const c = s.top, p = T(s);
  const bits = s.memo['disk'] as DiskBit[];
  const disk = (front: boolean) => {
    for (const d of bits) {
      const a = d.a + t * d.v * 0.004, sy = Math.sin(a);
      if ((sy > 0) !== front) continue;
      c.globalAlpha = alpha * (0.5 + 0.5 * Math.abs(sy)); c.fillStyle = d.color;
      c.fillRect(x + Math.cos(a) * d.r * R0 - d.size / 2, y + sy * d.r * R0 * 0.3 - d.size / 2, d.size, d.size);
    }
    c.globalAlpha = 1;
  };
  disk(false);
  s.glow(c, x, y, R0 * 2.6, p.gold, 0.55 * alpha);
  const g = c.createRadialGradient(x, y, R0 * 0.6, x, y, R0 * 1.25);
  g.addColorStop(0, rgba(holeColor(s), alpha)); g.addColorStop(0.82, rgba(holeColor(s), alpha)); g.addColorStop(1, rgba(holeColor(s), 0));
  c.fillStyle = g; c.beginPath(); c.arc(x, y, R0 * 1.25, 0, Math.PI * 2); c.fill();
  c.strokeStyle = rgba(p.core, 0.8 * alpha); c.lineWidth = 1.5; c.beginPath(); c.arc(x, y, R0 * 1.02, 0, Math.PI * 2); c.stroke();
  disk(true);
}
const blackhole: Scene = {
  leaveMs: 1200, arriveMs: 1150,
  coverColor: holeColor,
  start(s) {
    s.streaks = true;
    const p = T(s);
    s.memo['disk'] = Array.from({ length: 520 }, () => ({ r: 1.4 + Math.pow(R(), 1.6) * 2.2, a: R() * Math.PI * 2, v: 0.6 + R(),
      color: [p.core, p.gold, p.accent][Math.floor(R() * 3)], size: 1 + R() * 1.6 }) as DiskBit);
    s.memo['mass'] = 0;
  },
  leave(s, t) {
    const max = Math.hypot(s.w, s.h) / 2;
    for (const b of s.blocks) if (!b.released && t > 60 + dist(s, b) / max * 420) {
      s.release(b, i => { const dx = s.x[i] - s.w / 2, dy = s.y[i] - s.h / 2, d = Math.hypot(dx, dy) || 1; return [-dy / d * 0.22, dx / d * 0.22]; });
    }
    const grow = ease.in(clamp((t - 860) / 340));
    const R0 = 26 + Math.min(40, (s.memo['mass'] as number) * 0.01) + grow * max * 1.3;
    s.memo['R'] = R0;
    drawHole(s, s.w / 2, s.h / 2, R0, t);
  },
  move(s, i, t, dt) {
    const dx = s.w / 2 - s.x[i], dy = s.h / 2 - s.y[i], d = Math.hypot(dx, dy) || 1, R0 = (s.memo['R'] as number) ?? 30;
    const pull = 0.00065 + 90 / (d * d + 2000);
    s.vx[i] += (dx / d * pull + -dy / d * pull * 0.9) * dt; s.vy[i] += (dy / d * pull + dx / d * pull * 0.9) * dt;
    s.vx[i] *= Math.pow(0.996, dt); s.vy[i] *= Math.pow(0.996, dt);
    s.x[i] += s.vx[i] * dt; s.y[i] += s.vy[i] * dt;
    if (d < R0 * 1.1) { s.life[i] = 0; s.memo['mass'] = (s.memo['mass'] as number) + 1; }
  },
  arriveStart(s) { s.streaks = true; },
  origin(s, i, b) {
    const a = R() * Math.PI * 2;
    return [s.w / 2 + Math.cos(a) * 6, s.h / 2 + Math.sin(a) * 6, 160 + Math.min(420, b.order * 10) + R() * 140, 600 + R() * 260];
  },
  path(s, i, k) {
    const e = ease.out(k), th = (1 - e) * 3.2;
    const dx = (s.sx[i] - s.tx[i]) * (1 - e), dy = (s.sy[i] - s.ty[i]) * (1 - e);
    s.x[i] = s.tx[i] + dx * Math.cos(th) - dy * Math.sin(th); s.y[i] = s.ty[i] + dx * Math.sin(th) + dy * Math.cos(th);
  },
  arrive(s, t) {
    // the white hole: the darkness tears open from the centre in a flash of light
    const k = ease.out(clamp(t / 520)), max = Math.hypot(s.w, s.h) / 2;
    const c = s.top;
    c.save();
    c.fillStyle = holeColor(s); c.globalAlpha = 1 - clamp((t - 300) / 400);
    c.beginPath(); c.rect(0, 0, s.w, s.h); c.arc(s.w / 2, s.h / 2, k * max * 1.2, 0, Math.PI * 2, true); c.fill();
    c.restore();
    s.glow(c, s.w / 2, s.h / 2, 60 + k * 260, T(s).core, 1 - k);
    c.strokeStyle = rgba(T(s).gold, 1 - k); c.lineWidth = 3;
    c.beginPath(); c.arc(s.w / 2, s.h / 2, k * max * 1.2, 0, Math.PI * 2); c.stroke();
  },
};

// ================================================================== 6. supernova (sign-up, other pages)
const supernova: Scene = {
  leaveMs: 1180, arriveMs: 1080,
  coverColor: s => s.light,
  leave(s, t) {
    const p = T(s), c = s.top, x = s.w / 2, y = s.h / 2;
    const swell = t < 640 ? 8 + ease.out(t / 640) * 34 + Math.sin(t / 40) * 3 : t < 720 ? 42 - ease.in((t - 640) / 80) * 36 : 0;
    if (t < 720) {
      s.glow(c, x, y, swell * 6, p.accent, 0.5); s.glow(c, x, y, swell * 2.2, p.gold, 0.9);
      sparkle(c, x, y, swell * 1.4, p.core, 1);
    }
    if (t >= 720) {
      const rw = (t - 720) * 1.7, k = clamp((t - 720) / 460);
      for (const b of s.blocks) if (!b.released && rw >= dist(s, b)) {
        s.release(b, i => { const dx = s.x[i] - x, dy = s.y[i] - y, d = Math.hypot(dx, dy) || 1, f = 0.55 + R() * 0.5; return [dx / d * f, dy / d * f]; });
      }
      c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
      for (const [w, col, a] of [[14, p.accent, 0.35], [6, p.gold, 0.7], [2, p.core, 1]] as [number, string, number][]) {
        c.strokeStyle = rgba(col, a * (1 - k)); c.lineWidth = w; c.beginPath(); c.arc(x, y, rw, 0, Math.PI * 2); c.stroke();
      }
      c.restore();
      s.glow(c, x, y, 180 * (1 - k) + 20, p.core, 1 - k);
    }
    if (t > 1000) s.releaseAll(() => [(R() - .5), (R() - .5)]);
    s.burst(c, x, y, ease.in(clamp((t - 960) / 220)));
  },
  move(s, i, t, dt) { drift(s, i, dt, 0, 900); },
  origin(s, i, b) {
    const dx = s.tx[i] - s.w / 2, dy = s.ty[i] - s.h / 2, d = Math.hypot(dx, dy) || 1, far = Math.max(s.w, s.h) * 0.62 + R() * 220;
    return [s.tx[i] + dx / d * far, s.ty[i] + dy / d * far, Math.min(380, b.order * 8) + R() * 200, 520 + R() * 220];
  },
  arrive(s, t) {
    lift(s, t, 300);
    const k = clamp(t / 700), rw = (1 - ease.out(k)) * Math.hypot(s.w, s.h) * 0.6;
    if (k < 1) {
      s.top.strokeStyle = rgba(T(s).gold, 0.8 * (1 - k)); s.top.lineWidth = 3;
      s.top.beginPath(); s.top.arc(s.w / 2, s.h / 2, rw, 0, Math.PI * 2); s.top.stroke();
    }
    if (t > 600) { const q = clamp((t - 600) / 400); s.glow(s.top, s.w / 2, s.h / 2, 60 * (1 - q), T(s).core, 1 - q); }
  },
};

// ================================================================== 7. constellation (Mes atouts)
interface Node { x: number; y: number; links: number[] }
function drawSky(s: Stage, glowK: number, linkK: number, alpha: number) {
  const nodes = s.memo['nodes'] as Node[], c = s.top, p = T(s);
  c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
  c.lineWidth = 1.1;
  nodes.forEach((n, i) => n.links.forEach(j => {
    if (j < i) return;
    const m = nodes[j], k = clamp(linkK * 1.6 - ((i * 7 + j) % 10) / 16);
    if (k <= 0) return;
    c.strokeStyle = rgba(p.gold, 0.75 * alpha);
    c.beginPath(); c.moveTo(n.x, n.y); c.lineTo(n.x + (m.x - n.x) * k, n.y + (m.y - n.y) * k); c.stroke();
  }));
  c.restore();
  for (const n of nodes) { s.glow(c, n.x, n.y, 14 + glowK * 26, p.gold, 0.6 * alpha); sparkle(c, n.x, n.y, 4 + glowK * 7, p.core, alpha); }
}
const constellation: Scene = {
  leaveMs: 1180, arriveMs: 1120,
  coverColor: s => s.light,
  start(s) {
    const nodes: Node[] = Array.from({ length: 30 }, () => ({ x: s.w * (0.08 + R() * 0.84), y: s.h * (0.1 + R() * 0.8), links: [] }));
    nodes.forEach((n, i) => {
      const near = nodes.map((m, j) => [Math.hypot(m.x - n.x, m.y - n.y), j]).sort((a, b) => a[0] - b[0]).slice(1, 3);
      near.forEach(([, j]) => { if (!n.links.includes(j)) n.links.push(j); if (!nodes[j].links.includes(i)) nodes[j].links.push(i); });
    });
    s.memo['nodes'] = nodes;
  },
  leave(s, t) {
    for (const b of s.blocks) if (!b.released && t > b.order * 10) s.release(b, () => [(R() - .5) * 0.3, -0.1 - R() * 0.2]);
    drawSky(s, clamp((t - 200) / 600), clamp((t - 380) / 480), clamp(t / 300));
    s.burst(s.top, s.w / 2, s.h / 2, ease.in(clamp((t - 940) / 240)));
  },
  move(s, i, t, dt) {
    const n = (s.memo['nodes'] as Node[])[i % 30];
    const k = Math.min(1, dt * (0.002 + clamp(t / 700) * 0.008));
    s.vx[i] *= 0.9; s.vy[i] *= 0.9;
    s.x[i] += (n.x - s.x[i]) * k + s.vx[i] * dt; s.y[i] += (n.y - s.y[i]) * k + s.vy[i] * dt;
  },
  origin(s, i, b) {
    const n = (s.memo['nodes'] as Node[])[i % 30];
    return [n.x + (R() - .5) * 8, n.y + (R() - .5) * 8, 160 + Math.min(420, b.order * 12) + R() * 160, 480 + R() * 240];
  },
  path(s, i, k) {
    const e = ease.inOut(k), mx = (s.sx[i] + s.tx[i]) / 2 + (s.ty[i] - s.sy[i]) * 0.2, my = (s.sy[i] + s.ty[i]) / 2 - (s.tx[i] - s.sx[i]) * 0.2;
    s.x[i] = (1 - e) * (1 - e) * s.sx[i] + 2 * (1 - e) * e * mx + e * e * s.tx[i];
    s.y[i] = (1 - e) * (1 - e) * s.sy[i] + 2 * (1 - e) * e * my + e * e * s.ty[i];
  },
  arrive(s, t) {
    lift(s, t, 280);
    const k = clamp(t / 760);
    if (k < 1) drawSky(s, 1 - k, 1 - k, 1 - k);
  },
};

// ================================================================== 8. flying saucer (candidatures)
function cone(s: Stage, x: number, y: number, top: number, bottom: number, color: string, alpha: number) {
  const c = s.top, g = c.createLinearGradient(0, y, 0, s.h);
  g.addColorStop(0, rgba(color, 0.6 * alpha)); g.addColorStop(1, rgba(color, 0));
  c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
  c.fillStyle = g; c.beginPath(); c.moveTo(x - top, y); c.lineTo(x + top, y); c.lineTo(x + bottom, s.h); c.lineTo(x - bottom, s.h); c.closePath(); c.fill();
  c.restore();
}
function saucer(s: Stage, x: number, y: number, t: number, beam: number) {
  const c = s.top, p = T(s);
  if (beam > 0) {
    cone(s, x, y + 12, 26, beam * s.w * 0.42, s.dark ? '#fff3d6' : '#ffe2bd', 1);
    // scan bands rising up the beam
    c.save(); if (s.dark) c.globalCompositeOperation = 'lighter';
    for (let k = 0; k < 6; k++) {
      const f = ((t / 900 + k / 6) % 1), yy = s.h - f * (s.h - y), half = 26 + (beam * s.w * 0.42 - 26) * ((yy - y) / (s.h - y));
      c.strokeStyle = rgba(p.gold, 0.35 * (1 - f) * beam); c.lineWidth = 2;
      c.beginPath(); c.moveTo(x - half, yy); c.lineTo(x + half, yy); c.stroke();
    }
    c.restore();
  }
  s.glow(c, x, y + 10, 110, p.gold, 0.4);
  const dome = c.createLinearGradient(x, y - 34, x, y);
  dome.addColorStop(0, 'rgba(200,236,255,.95)'); dome.addColorStop(1, 'rgba(90,150,210,.55)');
  c.fillStyle = dome; c.beginPath(); c.ellipse(x, y - 6, 28, 24, 0, Math.PI, 0); c.fill();
  c.fillStyle = 'rgba(255,255,255,.6)'; c.beginPath(); c.ellipse(x - 9, y - 18, 6, 3, -0.5, 0, Math.PI * 2); c.fill();
  const body = c.createLinearGradient(x, y - 14, x, y + 18);
  body.addColorStop(0, s.dark ? '#f1f5f9' : '#4a5672'); body.addColorStop(0.5, s.dark ? '#94a3b8' : '#232b3e'); body.addColorStop(1, s.dark ? '#475569' : '#0d121c');
  c.fillStyle = body; c.beginPath(); c.ellipse(x, y + 2, 74, 17, 0, 0, Math.PI * 2); c.fill();
  c.strokeStyle = 'rgba(255,255,255,.35)'; c.lineWidth = 1; c.beginPath(); c.ellipse(x, y, 70, 13, 0, Math.PI, 0); c.stroke();
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2 + t / 260, lx = x + Math.cos(a) * 58, ly = y + 5 + Math.sin(a) * 10;
    if (Math.sin(a) < -0.15) continue;
    const on = 0.5 + 0.5 * Math.sin(t / 60 + i * 1.7);
    s.glow(c, lx, ly, 9, [p.accent, p.gold, p.violet][i % 3], on * 0.8);
    sparkle(c, lx, ly, 3, [p.accent, p.gold, '#7dd3fc'][i % 3], 0.4 + on * 0.6);
  }
}
const ufo: Scene = {
  leaveMs: 1150, arriveMs: 1150,
  coverColor: s => s.light,
  leave(s, t) {
    const fly = ease.out(clamp(t / 360)), x = -160 + fly * (s.w / 2 + 160), y = s.h * 0.2 + Math.sin(t / 110) * 5;
    s.memo['u'] = [x, y];
    const beam = clamp((t - 300) / 320);
    // searchlights sweep the page first
    for (let k = 0; k < 2; k++) {
      const ex = s.w / 2 + Math.sin(t / 230 + k * 2.4) * s.w * 0.6, c = s.top, g = c.createLinearGradient(0, y, 0, s.h);
      g.addColorStop(0, rgba(T(s).gold, 0.22 * (1 - beam))); g.addColorStop(1, rgba(T(s).gold, 0));
      c.fillStyle = g; c.beginPath(); c.moveTo(x - 6, y + 12); c.lineTo(x + 6, y + 12); c.lineTo(ex + 70, s.h); c.lineTo(ex - 70, s.h); c.closePath(); c.fill();
    }
    for (const b of s.blocks) {
      if (b.released) continue;
      const half = 26 + (beam * s.w * 0.42 - 26) * Math.max(0, (b.cy - y) / (s.h - y));
      if ((beam > 0.2 && Math.abs(b.cx - x) < half + b.w / 2) || t > 800) s.release(b, () => [(R() - .5) * 0.1, -0.05 - R() * 0.1]);
    }
    saucer(s, x, y, t, beam);
    s.burst(s.top, x, y + 30, ease.in(clamp((t - 880) / 260)));
  },
  move(s, i, t, dt) {
    const [x, y] = (s.memo['u'] as number[]) ?? [s.w / 2, s.h * 0.2];
    s.vy[i] -= 0.0011 * dt; s.vx[i] += (x - s.x[i]) * 0.0000075 * dt;
    s.vx[i] *= Math.pow(0.994, dt);
    s.x[i] += s.vx[i] * dt + Math.sin(s.y[i] / 22 + t / 120) * 0.5; s.y[i] += s.vy[i] * dt;
    if (s.y[i] < y + 20) s.life[i] -= dt / 80;
  },
  origin(s, i, b) {
    return [s.w / 2 + (R() - .5) * 40, s.h * 0.2 + 20, 120 + Math.min(500, b.order * 14) + R() * 160, 460 + R() * 240];
  },
  path(s, i, k) {
    const e = ease.out(k);
    s.x[i] = s.sx[i] + (s.tx[i] - s.sx[i]) * e + Math.sin(k * 9) * 6 * (1 - k); s.y[i] = s.sy[i] + (s.ty[i] - s.sy[i]) * e;
  },
  arrive(s, t) {
    lift(s, t, 300);
    const go = ease.in(clamp((t - 760) / 420)), x = s.w / 2 + go * s.w * 0.8, y = s.h * 0.2 - go * s.h * 0.35 + Math.sin(t / 110) * 5;
    saucer(s, x, y, t, 1 - clamp((t - 520) / 260));
  },
};

// ================================================================== 9. aurora wave (conseiller, home sections)
function front(s: Stage, y: number, t: number, x0: number) { return x0 + Math.sin(y * 0.011 + t * 0.006) * 46 + Math.sin(y * 0.027 - t * 0.004) * 18; }
function curtain(s: Stage, t: number, x0: number, dir: 1 | -1) {
  // the lit band at the front, the covered side behind it
  const c = s.top, p = T(s), step = 16;
  c.save();
  c.fillStyle = s.light; c.beginPath();
  c.moveTo(dir > 0 ? -10 : s.w + 10, -10);
  for (let y = -10; y <= s.h + 10; y += step) c.lineTo(front(s, y, t, x0) - dir * 40, y);
  c.lineTo(dir > 0 ? -10 : s.w + 10, s.h + 10); c.closePath(); c.fill();
  if (s.dark) c.globalCompositeOperation = 'lighter';
  for (const [w, col, a] of [[220, p.accent, 0.35], [120, p.gold, 0.5], [40, p.core, 0.8], [12, '#ffffff', 0.9]] as [number, string, number][]) {
    c.beginPath();
    for (let y = -10; y <= s.h + 10; y += step) { const x = front(s, y, t, x0); if (y < 0) c.moveTo(x, y); else c.lineTo(x, y); }
    for (let y = s.h + 10; y >= -10; y -= step) c.lineTo(front(s, y, t, x0) - dir * w, y);
    c.closePath();
    const g = c.createLinearGradient(x0, 0, x0 - dir * w, 0);
    g.addColorStop(0, rgba(col, a)); g.addColorStop(1, rgba(col, 0));
    c.fillStyle = g; c.fill();
  }
  c.restore();
}
const aurora: Scene = {
  leaveMs: 1000, arriveMs: 1050,
  coverColor: s => s.light,
  leave(s, t) {
    const x0 = -60 + ease.inOut(clamp(t / 950)) * (s.w + 360);
    s.memo['x0'] = x0;
    for (const b of s.blocks) if (!b.released && front(s, b.cy, t, x0) > b.x) s.release(b, () => [0.25 + R() * 0.25, -0.2 - R() * 0.3]);
    curtain(s, t, x0, 1);
  },
  move(s, i, t, dt) {
    const x0 = (s.memo['x0'] as number) ?? 0;
    s.vx[i] += (front(s, s.y[i], t, x0) - 20 - s.x[i]) * 0.0000045 * dt;
    drift(s, i, dt, -0.0002, 800);
  },
  origin(s, i) {
    // the wave comes back from the right: the speck leaves it as it passes over its letter
    const span = s.w + 420, u = clamp((s.w + 300 - s.tx[i]) / span);
    let lo = 0, hi = 1;
    for (let k = 0; k < 14; k++) { const m = (lo + hi) / 2; if (ease.inOut(m) < u) lo = m; else hi = m; }
    return [s.tx[i] + 30 + R() * 40, s.ty[i] + (R() - .5) * 50, lo * 950, 260 + R() * 160];
  },
  arrive(s, t) {
    const x0 = s.w + 300 - ease.inOut(clamp(t / 950)) * (s.w + 420);
    if (t < 1000) curtain(s, t, x0, 1);
  },
};

export const SCENES: Record<SceneName, Scene> = { galaxy, aurora, blackhole, supernova, meteors, comet, constellation, warp, ufo };
