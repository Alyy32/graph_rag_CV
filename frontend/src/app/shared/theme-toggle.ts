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
    .toggle { width: 40px; height: 40px; border-radius: 8px; display: grid; place-items: center; cursor: pointer;
      border: 1.5px solid var(--ink); background: var(--card-bg); color: var(--ink);
      box-shadow: 3px 3px 0 var(--signal); transition: transform .12s, box-shadow .12s; }
    .toggle:hover { transform: translate(-1px, -1px); box-shadow: 4px 4px 0 var(--signal); }
    .toggle:active { transform: translate(3px, 3px); box-shadow: 0 0 0 var(--signal); }
    .toggle:hover mat-icon { transform: rotate(-25deg); }
    .toggle:focus-visible { outline: 2px solid var(--signal); outline-offset: 3px; }
    mat-icon { transition: transform .5s cubic-bezier(.34, 1.56, .64, 1); }
    .floating { position: fixed; top: 16px; inset-inline-end: 16px; z-index: 20; width: 44px; height: 44px; }
    mat-icon.sun { color: var(--signal); }
  `,
})
export class ThemeToggle {
  protected readonly theme = inject(Theme);
  readonly floating = input(false);
}
