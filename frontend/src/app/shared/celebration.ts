import { Component, inject } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';

import { Celebrate } from '../core/celebrate';

/** The launch: a rocket crosses the screen leaving a trail, stars burst around the card that says why. */
@Component({
  selector: 'app-celebration',
  imports: [MatIconModule],
  template: `
    @if (celebrate.now(); as m) {
      @for (k of [m.id]; track k) {
        <div class="sky" aria-hidden="true">
          <span class="rocket"><mat-icon>rocket_launch</mat-icon><i class="flame"></i></span>
        </div>
        <div class="card" role="status" aria-live="polite">
          <span class="burst" aria-hidden="true">@for (s of stars; track s) { <i [style.--a.deg]="s * 30"></i> }</span>
          <span class="badge"><mat-icon>{{ m.icon }}</mat-icon></span>
          <div class="words"><strong>{{ m.title }}</strong><p>{{ m.text }}</p></div>
          <button type="button" (click)="celebrate.close()" aria-label="Fermer"><mat-icon>close</mat-icon></button>
          <i class="fuse"></i>
        </div>
      }
    }`,
  styles: `
    :host { position: fixed; inset: 0; pointer-events: none; z-index: 1000; }
    .sky { position: absolute; inset: 0; overflow: hidden; }
    .rocket { position: absolute; left: -60px; bottom: -60px; display: grid; place-items: center; width: 46px; height: 46px;
      color: var(--signal, #e2580b); animation: fly 1.6s cubic-bezier(.45, .05, .55, .95) forwards; }
    .rocket mat-icon { font-size: 40px; width: 40px; height: 40px; filter: drop-shadow(2px 2px 0 rgba(0, 0, 0, .25)); }
    .flame { position: absolute; left: -2px; bottom: -2px; width: 18px; height: 18px; border-radius: 50%;
      background: radial-gradient(circle, #ffd27a 0 30%, #ff8a3d 55%, transparent 70%); filter: blur(1px); animation: flicker .12s infinite alternate; }
    @keyframes fly {
      0% { transform: translate(0, 0) rotate(0deg); opacity: 1; }
      70% { opacity: 1; }
      100% { transform: translate(calc(100vw + 120px), calc(-100vh - 120px)) rotate(0deg); opacity: 0; }
    }
    @keyframes flicker { to { transform: scale(1.35); opacity: .7; } }

    .card { position: absolute; left: 50%; bottom: 32px; transform: translateX(-50%); pointer-events: auto;
      display: flex; align-items: center; gap: 14px; width: min(480px, calc(100vw - 32px)); padding: 14px 14px 14px 16px;
      border-radius: 18px; background: var(--card-bg, #fff); color: var(--ink, inherit);
      border: 1.5px solid var(--signal, #e2580b); box-shadow: 5px 5px 0 color-mix(in srgb, var(--signal, #e2580b) 45%, transparent);
      animation: rise .55s .35s cubic-bezier(.34, 1.56, .64, 1) both; overflow: visible; }
    @keyframes rise { from { opacity: 0; transform: translate(-50%, 30px) scale(.92); } }
    .badge { flex: none; display: grid; place-items: center; width: 46px; height: 46px; border-radius: 50%;
      background: var(--signal, #e2580b); color: #fff; animation: pop .5s .6s cubic-bezier(.34, 1.56, .64, 1) both; }
    @keyframes pop { from { transform: scale(0) rotate(-40deg); } }
    .words { flex: 1; min-width: 0; }
    .words strong { display: block; font-size: 16px; }
    .words p { margin: 2px 0 0; font-size: 13.5px; color: var(--ink-soft, inherit); line-height: 1.4; }
    button { flex: none; align-self: flex-start; display: grid; place-items: center; width: 30px; height: 30px; border: 0;
      border-radius: 50%; background: none; color: inherit; cursor: pointer; }
    button:hover { background: var(--mat-sys-surface-container-high, rgba(0, 0, 0, .06)); }
    button mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .fuse { position: absolute; left: 16px; right: 16px; bottom: 6px; height: 2px; border-radius: 2px; transform-origin: left;
      background: color-mix(in srgb, var(--signal, #e2580b) 55%, transparent); animation: fuse 5.6s .4s linear both; }
    :host-context([dir=rtl]) .fuse { transform-origin: right; }
    @keyframes fuse { from { transform: scaleX(1); } to { transform: scaleX(0); } }

    .burst { position: absolute; left: 39px; top: 50%; width: 0; height: 0; }
    .burst i { position: absolute; width: 7px; height: 7px; margin: -3.5px; border-radius: 50%; background: var(--signal, #e2580b);
      transform: rotate(var(--a)) translateX(0); opacity: 0; animation: star .9s .62s ease-out both; }
    .burst i:nth-child(3n) { background: #d9a441; } .burst i:nth-child(3n + 1) { background: #f3e9d6; }
    @keyframes star { 0% { opacity: 1; transform: rotate(var(--a)) translateX(10px) scale(1); }
                      100% { opacity: 0; transform: rotate(var(--a)) translateX(64px) scale(.4); } }

    @media (prefers-reduced-motion: reduce) {
      .sky, .burst { display: none; }
      .card, .badge, .fuse { animation: none; }
    }
  `,
})
export class Celebration {
  protected readonly celebrate = inject(Celebrate);
  protected readonly stars = Array.from({ length: 12 }, (_, i) => i);
}
