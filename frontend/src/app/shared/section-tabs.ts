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
    .tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--mat-sys-outline-variant); margin: -8px 0 20px;
      overflow-x: auto; }
    a { display: inline-flex; align-items: center; gap: 6px; padding: 10px 14px; text-decoration: none; white-space: nowrap;
      color: var(--mat-sys-on-surface-variant); border-bottom: 2px solid transparent; font: var(--mat-sys-label-large); }
    a:hover { color: var(--mat-sys-on-surface); }
    a.on { color: var(--mat-sys-primary); border-bottom-color: var(--mat-sys-primary); }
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
