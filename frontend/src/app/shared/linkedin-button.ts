import { HttpClient } from '@angular/common/http';
import { Component, inject, input, signal } from '@angular/core';

/**
 * "Continuer avec LinkedIn": LinkedIn's official sign-in. Shown only when the
 * server has a LinkedIn app set up. LinkedIn gives the name, e-mail and photo:
 * the account opens and the photo goes into the student's CVs.
 */
@Component({
  selector: 'app-linkedin-button',
  template: `
    @if (enabled()) {
      <a class="linkedin" [href]="'/api/auth/linkedin?suite=' + encode(suite())">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M20.45 20.45h-3.56v-5.57c0-1.33-.02-3.04-1.85-3.04-1.86 0-2.14 1.45-2.14 2.94v5.67H9.34V9h3.42v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28zM5.34 7.43a2.07 2.07 0 1 1 0-4.13 2.07 2.07 0 0 1 0 4.13zM7.12 20.45H3.56V9h3.56v11.45zM22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0z"/></svg>
        Continuer avec LinkedIn</a>
      <div class="or"><span>ou</span></div>
    }`,
  styles: `
    .linkedin { display: flex; align-items: center; justify-content: center; gap: 10px; height: 48px; border-radius: 24px;
      background: #0a66c2; color: #fff; text-decoration: none; font: var(--mat-sys-label-large); font-size: 15px; }
    .linkedin:hover { background: #004182; }
    svg { width: 20px; height: 20px; }
    .or { display: flex; align-items: center; gap: 10px; margin: 16px 0; color: var(--mat-sys-on-surface-variant);
      font: var(--mat-sys-body-small); }
    .or::before, .or::after { content: ''; flex: 1; border-top: 1px solid var(--mat-sys-outline-variant); }
  `,
})
export class LinkedInButton {
  readonly suite = input('/profil');
  protected readonly enabled = signal(false);
  protected encode(value: string) { return encodeURIComponent(value || '/profil'); }

  constructor() {
    inject(HttpClient).get<{ linkedin: boolean }>('/api/auth/providers').subscribe({
      next: p => this.enabled.set(!!p.linkedin), error: () => this.enabled.set(false),
    });
  }
}
