import { Component, DestroyRef, HostListener, computed, effect, inject, signal, untracked } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { Router } from '@angular/router';

import { Auth } from '../core/auth';
import { Tour, TourStep } from '../core/tour';

interface Box { top: number; left: number; width: number; height: number }

/**
 * Cosmo's guided visit. The element he talks about is lit (the rest of the page dims), a hand shows
 * where to tap, and he speaks from a card beside it; he changes page himself, step after step.
 */
@Component({
  selector: 'app-tour',
  imports: [MatIconModule],
  template: `
    @if (tour.step(); as s) {
      <div class="veil" (click)="$event.stopPropagation()">
        @if (box(); as b) {
          <div class="spot" [style.top.px]="b.top - 8" [style.left.px]="b.left - 8"
               [style.width.px]="b.width + 16" [style.height.px]="b.height + 16"></div>
          @if (s.tap) {
            <span class="hand" aria-hidden="true" [style.top.px]="b.top + b.height / 2" [style.left.px]="b.left + b.width / 2">
              <i class="ripple"></i><mat-icon>touch_app</mat-icon></span>
          }
        } @else {
          <div class="dim"></div>
        }
      </div>
      <aside [class]="'card ' + place()" role="dialog" aria-modal="true" aria-label="Visite guidée">
        <div class="astro" aria-hidden="true">
          <svg viewBox="0 0 120 150">
            <g class="float">
              <rect x="24" y="64" width="72" height="54" rx="18" fill="#c9d1e0" />
              <rect class="arm-left" x="16" y="72" width="16" height="32" rx="8" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
              <g class="arm-wave"><rect x="88" y="54" width="16" height="34" rx="8" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
                <circle cx="96" cy="52" r="7" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" /></g>
              <rect x="40" y="114" width="16" height="22" rx="7" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
              <rect x="64" y="114" width="16" height="22" rx="7" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
              <rect x="30" y="66" width="60" height="58" rx="22" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
              <rect x="47" y="84" width="26" height="16" rx="4" fill="#e2580b" />
              <circle cx="54" cy="92" r="2.6" fill="#fff" /><circle cx="62" cy="92" r="2.6" fill="#ffd27a" />
              <line x1="60" y1="10" x2="60" y2="2" stroke="#1c2333" stroke-width="3" stroke-linecap="round" />
              <circle class="beacon" cx="60" cy="2" r="3.5" fill="#e2580b" />
              <circle cx="60" cy="42" r="32" fill="#f4f1ea" stroke="#1c2333" stroke-width="3" />
              <rect x="37" y="27" width="46" height="31" rx="15.5" fill="#1c2333" />
              <path d="M45 34 q7 -5 15 -3" stroke="#7fb0ff" stroke-width="3" stroke-linecap="round" fill="none" />
              <ellipse class="eye" cx="52" cy="44" rx="3.2" ry="4.2" fill="#9ee7ff" />
              <ellipse class="eye" cx="68" cy="44" rx="3.2" ry="4.2" fill="#9ee7ff" />
              <path d="M54 51 q6 4 12 0" stroke="#9ee7ff" stroke-width="2.4" stroke-linecap="round" fill="none" />
            </g>
          </svg>
        </div>
        @for (k of [tour.at()]; track k) {
          <div class="bubble">
            <span class="count">{{ tour.at() + 1 }} / {{ tour.steps.length }}</span>
            <strong class="title">{{ title() }}</strong>
            <p>{{ s.text }}</p>
            <div class="dots" aria-hidden="true">
              @for (x of tour.steps; track $index) { <i [class.on]="$index === tour.at()" [class.done]="$index < tour.at()"></i> }
            </div>
            <div class="row">
              @if (tour.at() === 0) {
                <button type="button" class="go" (click)="tour.next()">C’est parti</button>
                <button type="button" class="quiet" (click)="tour.stop()">Plus tard</button>
              } @else {
                <button type="button" class="ghost" (click)="tour.back()" aria-label="Étape précédente"><mat-icon>arrow_back</mat-icon></button>
                <button type="button" class="go" (click)="tour.next()">{{ last() ? 'Terminer' : 'Suivant' }}
                  <mat-icon>{{ last() ? 'rocket_launch' : 'arrow_forward' }}</mat-icon></button>
                @if (!last()) { <button type="button" class="quiet" (click)="tour.stop()">Passer la visite</button> }
              }
            </div>
          </div>
        }
      </aside>
    }`,
  styles: `
    .veil { position: fixed; inset: 0; z-index: 1100; }
    .dim { position: absolute; inset: 0; background: rgba(6, 11, 22, .62); animation: fade .3s ease both; }
    .spot { position: fixed; border-radius: 14px; border: 2px solid var(--signal, #e2580b);
      box-shadow: 0 0 0 200vmax rgba(6, 11, 22, .62), 0 0 0 6px color-mix(in srgb, var(--signal, #e2580b) 25%, transparent);
      transition: top .45s cubic-bezier(.22, 1, .36, 1), left .45s cubic-bezier(.22, 1, .36, 1),
                  width .45s cubic-bezier(.22, 1, .36, 1), height .45s cubic-bezier(.22, 1, .36, 1);
      animation: glow 1.8s ease-in-out infinite; pointer-events: none; }
    @keyframes glow { 50% { box-shadow: 0 0 0 200vmax rgba(6, 11, 22, .62), 0 0 0 12px color-mix(in srgb, var(--signal, #e2580b) 12%, transparent); } }
    @keyframes fade { from { opacity: 0; } }

    .hand { position: fixed; width: 0; height: 0; pointer-events: none; }
    .hand mat-icon { position: absolute; left: -6px; top: -4px; font-size: 40px; width: 40px; height: 40px; color: #fff;
      filter: drop-shadow(2px 2px 0 #1c2333); animation: tap 1.6s cubic-bezier(.45, .05, .55, .95) infinite; }
    .hand .ripple { position: absolute; left: -16px; top: -16px; width: 32px; height: 32px; border-radius: 50%;
      border: 2px solid #fff; opacity: 0; animation: ripple 1.6s ease-out infinite; }
    @keyframes tap { 0% { transform: translate(46px, 52px); } 45% { transform: translate(0, 0); }
                     55% { transform: translate(0, 0) scale(.86); } 65% { transform: translate(0, 0); } 100% { transform: translate(46px, 52px); } }
    @keyframes ripple { 0%, 50% { opacity: 0; transform: scale(.4); } 56% { opacity: .9; } 100% { opacity: 0; transform: scale(1.8); } }

    .card { position: fixed; z-index: 1101; display: flex; align-items: flex-end; gap: 6px; width: min(400px, calc(100vw - 20px));
      animation: card-in .5s cubic-bezier(.34, 1.56, .64, 1) both; }
    .card.end { inset-inline-end: 28px; top: 50%; translate: 0 -50%; }
    .card.start { inset-inline-start: 132px; top: 50%; translate: 0 -50%; }
    .card.above { left: 50%; top: 18px; translate: -50% 0; width: min(520px, calc(100vw - 40px)); }
    .card.below { left: 50%; bottom: 28px; translate: -50% 0; width: min(520px, calc(100vw - 40px)); }
    .card.top { left: 10px; right: 10px; top: 12px; width: auto; }
    .card.bottom { left: 10px; right: 10px; bottom: 84px; width: auto; }
    @keyframes card-in { from { opacity: 0; scale: .9; } }
    .astro { flex: none; width: 96px; margin-bottom: -6px; }
    .astro svg { width: 100%; display: block; overflow: visible; }
    .float { animation: float 3.2s ease-in-out infinite; transform-origin: 60px 80px; }
    @keyframes float { 50% { transform: translateY(-6px) rotate(-3deg); } }
    .arm-wave { transform-origin: 96px 86px; animation: wave 1.4s ease-in-out infinite; }
    @keyframes wave { 0%, 100% { transform: rotate(0deg); } 25% { transform: rotate(-22deg); } 75% { transform: rotate(12deg); } }
    .eye { transform-box: fill-box; transform-origin: center; animation: blink 4s infinite; }
    @keyframes blink { 0%, 92%, 100% { transform: scaleY(1); } 95% { transform: scaleY(.1); } }
    .beacon { animation: beacon 1.2s steps(2) infinite; }
    @keyframes beacon { 50% { opacity: .25; } }

    .bubble { position: relative; flex: 1; min-width: 0; padding: 14px 16px 12px; border-radius: 18px 18px 18px 6px;
      background: var(--card-bg, #fff); color: var(--ink, #1c2333); border: 1.5px solid var(--signal, #e2580b);
      box-shadow: 5px 5px 0 color-mix(in srgb, var(--signal, #e2580b) 40%, transparent); animation: say .35s ease both; }
    :host-context([dir=rtl]) .bubble { border-radius: 18px 18px 6px 18px; }
    @keyframes say { from { opacity: 0; transform: translateY(6px); } }
    .count { font-family: var(--mono, monospace); font-size: 11px; letter-spacing: .12em; color: var(--signal-text, #b54708); }
    .title { display: block; font-size: 16px; margin: 2px 0 4px; }
    p { margin: 0; font-size: 13.8px; line-height: 1.5; color: var(--ink-soft, inherit); }
    .dots { display: flex; gap: 4px; margin: 10px 0 8px; }
    .dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--rule, #ccc); transition: width .3s, background .3s; }
    .dots i.done { background: color-mix(in srgb, var(--signal, #e2580b) 50%, transparent); }
    .dots i.on { width: 18px; border-radius: 3px; background: var(--signal, #e2580b); }
    .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    button { font: inherit; cursor: pointer; border-radius: 10px; display: inline-flex; align-items: center; gap: 6px; }
    button mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .go { border: 0; padding: 8px 14px; background: var(--signal, #e2580b); color: #fff; font-weight: 700;
      box-shadow: 2px 2px 0 var(--ink, #1c2333); }
    .go:hover { transform: translate(-1px, -1px); box-shadow: 3px 3px 0 var(--ink, #1c2333); }
    .ghost { border: 1.5px solid var(--rule, #ccc); background: none; color: inherit; padding: 6px; }
    .quiet { border: 0; background: none; color: var(--ink-soft, inherit); padding: 6px 4px; text-decoration: underline;
      text-underline-offset: 3px; margin-inline-start: auto; font-size: 13px; }
    @media (max-width: 760px) { .astro { width: 72px; } p { font-size: 13px; } }
    @media (prefers-reduced-motion: reduce) {
      .float, .arm-wave, .eye, .beacon, .hand mat-icon, .hand .ripple, .spot, .card, .bubble { animation: none; }
      .spot { transition: none; }
    }
  `,
})
export class TourOverlay {
  protected readonly tour = inject(Tour);
  private router = inject(Router);
  private auth = inject(Auth);
  protected readonly box = signal<Box | null>(null);
  private target: Element | null = null;
  private seq = 0;
  private frame = 0;

  protected readonly last = computed(() => this.tour.at() === this.tour.steps.length - 1);
  /** the first words say the student's name when it is known */
  protected readonly title = computed(() => {
    const step = this.tour.step();
    const first = (this.auth.user()?.name ?? '').trim().split(/\s+/)[0] ?? '';
    if (this.tour.at() === 0 && first && !first.includes('@')) return `Salut ${first} ! Moi, c’est Cosmo.`;
    return step?.title ?? '';
  });
  /** beside the lit element, never on it: the side with room for the card, else above or below it */
  protected readonly place = computed(() => {
    const b = this.box();
    const width = window.innerWidth, height = window.innerHeight;
    if (width < 760) return b && b.top + b.height / 2 > height / 2 ? 'top' : 'bottom';
    if (!b) return 'end';
    const rtl = document.documentElement.dir === 'rtl';
    const NEED = 440, RAIL = 124;                  // the card, and the rail on the reading start side
    const rightRoom = width - (b.left + b.width) - 16, leftRoom = b.left - 16;
    const endRoom = rtl ? leftRoom : rightRoom;
    const startRoom = (rtl ? rightRoom : leftRoom) - RAIL;
    if (endRoom >= NEED) return 'end';
    if (startRoom >= NEED) return 'start';
    return b.top + b.height / 2 > height / 2 ? 'above' : 'below';
  });

  constructor() {
    effect(() => {
      const step = this.tour.step();
      untracked(() => this.show(step));
    });
    const measure = () => {
      cancelAnimationFrame(this.frame);
      this.frame = requestAnimationFrame(() => this.measure());
    };
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    inject(DestroyRef).onDestroy(() => {
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    });
  }

  @HostListener('document:keydown', ['$event'])
  protected key(event: KeyboardEvent) {
    if (!this.tour.active()) return;
    if (event.key === 'Escape') this.tour.stop();
    else if (event.key === 'ArrowRight' || event.key === 'Enter') { event.preventDefault(); this.tour.next(); }
    else if (event.key === 'ArrowLeft') this.tour.back();
  }

  /** Go to the step's page, wait for its element, bring it into view, light it. */
  private async show(step: TourStep | null) {
    const mine = ++this.seq;
    this.target = null;
    this.box.set(null);
    if (!step) return;
    const here = this.router.url.split(/[?#]/)[0];
    if (step.route && here !== step.route) await this.router.navigateByUrl(step.route);
    if (!step.target) return;
    for (let i = 0; i < 50; i++) {
      if (mine !== this.seq) return;
      const found = step.target.map(s => document.querySelector(s))
        .find(el => !!el && el.getBoundingClientRect().width > 0);
      if (found) {
        found.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
        await new Promise(r => setTimeout(r, 420));
        if (mine !== this.seq) return;
        this.target = found;
        this.measure();
        return;
      }
      await new Promise(r => setTimeout(r, 120));
    }
  }

  private measure() {
    if (!this.target) return;
    const r = this.target.getBoundingClientRect();
    this.box.set({ top: r.top, left: r.left, width: r.width, height: r.height });
  }
}
