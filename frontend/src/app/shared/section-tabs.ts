import { Component, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { RouterLink, RouterLinkActive } from '@angular/router';

export interface SectionTab { path: string; label: string; icon: string; }

/** The tabs of one step: two pages that belong together (CV analysé / CV mis en forme…). */
@Component({
  selector: 'app-section-tabs',
  imports: [MatIconModule, RouterLink, RouterLinkActive],
  template: `
    <nav class="tabs" aria-label="Sous-parties">
      @for (t of tabs(); track t.path) {
        <a [routerLink]="t.path" routerLinkActive="on" [routerLinkActiveOptions]="{ exact: false }">
          <mat-icon>{{ t.icon }}</mat-icon>{{ t.label }}</a>
      }
    </nav>`,
  styles: `
    /* the two pages of a step: framed buttons, so the second one is not missed */
    .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin: -8px 0 20px; }
    a { display: inline-flex; align-items: center; gap: 8px; padding: 9px 16px; text-decoration: none; white-space: nowrap;
      color: var(--mat-sys-on-surface); border: 1.5px solid var(--mat-sys-outline-variant); border-radius: 999px;
      background: var(--mat-sys-surface-container-low); font: var(--mat-sys-label-large); font-weight: 600;
      transition: border-color .2s, background .2s, transform .2s; }
    a:hover { border-color: color-mix(in srgb, var(--signal, #e2580b) 60%, transparent); transform: translateY(-1px); }
    a.on { border-color: var(--signal, #e2580b); color: var(--signal-text, var(--mat-sys-primary));
      background: color-mix(in srgb, var(--signal, #e2580b) 10%, var(--mat-sys-surface-container-low));
      box-shadow: 2px 2px 0 color-mix(in srgb, var(--signal, #e2580b) 40%, transparent); }
    mat-icon { font-size: 18px; width: 18px; height: 18px; }
  `,
})
export class SectionTabs {
  readonly tabs = input.required<SectionTab[]>();
}

export const CV_TABS: SectionTab[] = [
  { path: '/profil', label: 'CV analysé', icon: 'description' },
  { path: '/cv', label: 'Mes CV mis en forme', icon: 'picture_as_pdf' },
];
export const STRENGTH_TABS: SectionTab[] = [
  { path: '/competences', label: 'Compétences et manques', icon: 'psychology' },
  { path: '/metiers', label: 'Mes expériences en métiers', icon: 'work' },
];
