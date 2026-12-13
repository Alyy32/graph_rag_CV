import { Injectable, effect, signal } from '@angular/core';

export type ThemeChoice = 'light' | 'dark' | 'auto';
const KEY = 'pfe.theme';
const NEXT: Record<ThemeChoice, ThemeChoice> = { light: 'dark', dark: 'auto', auto: 'light' };

/** Light, dark or the system's: light by default, the most readable on a projector. */
@Injectable({ providedIn: 'root' })
export class Theme {
  readonly choice = signal<ThemeChoice>(Theme.saved());

  constructor() {
    effect(() => {
      const choice = this.choice();
      document.documentElement.style.colorScheme = choice === 'auto' ? 'light dark' : choice;
      try { localStorage.setItem(KEY, choice); } catch { /* private window: not remembered */ }
    });
  }

  cycle() { this.choice.set(NEXT[this.choice()]); }

  get icon() { return { light: 'light_mode', dark: 'dark_mode', auto: 'contrast' }[this.choice()]; }
  get label() { return { light: 'Thème clair', dark: 'Thème sombre', auto: 'Thème du système' }[this.choice()]; }

  private static saved(): ThemeChoice {
    try {
      const value = localStorage.getItem(KEY);
      if (value === 'light' || value === 'dark' || value === 'auto') return value;
    } catch { /* no storage */ }
    return 'light';
  }
}
