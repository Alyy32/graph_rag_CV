import { Component, inject, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';

import { Theme } from '../core/theme';

/** The sun / moon button: the new theme grows in a circle from it. */
@Component({
  selector: 'app-theme-toggle',
  imports: [MatIconModule, MatTooltipModule],
  template: `
    <button type="button" class="toggle" [class.floating]="floating()" (click)="theme.toggle($event)"
            [matTooltip]="theme.label" [attr.aria-label]="theme.label">
      <mat-icon [class.sun]="theme.dark">{{ theme.icon }}</mat-icon>
    </button>`,
  styles: `
    .toggle { width: 40px; height: 40px; border-radius: 50%; display: grid; place-items: center; cursor: pointer;
      border: 1px solid var(--mat-sys-outline-variant); background: var(--mat-sys-surface); color: var(--mat-sys-on-surface-variant);
      transition: transform .2s, box-shadow .2s; }
    .toggle:hover { transform: rotate(-15deg); box-shadow: var(--mat-sys-level2); }
    .toggle:focus-visible { outline: 2px solid var(--mat-sys-primary); outline-offset: 2px; }
    .floating { position: fixed; top: 16px; right: 16px; z-index: 20; width: 44px; height: 44px; border-radius: 14px;
      box-shadow: var(--mat-sys-level2); }
    mat-icon.sun { color: #f59e0b; }
  `,
})
export class ThemeToggle {
  protected readonly theme = inject(Theme);
  readonly floating = input(false);
}
