import { ApplicationRef, Injectable, inject, signal } from '@angular/core';

export type ThemeChoice = 'light' | 'dark';
const KEY = 'pfe.theme';

/**
 * Light (beige, orange stars) or dark (night blue, white stars).
 *
 * Switching uses the View Transitions API: the browser takes a picture of the page,
 * the theme changes, and the new page is revealed by a circle growing from the button
 * that was clicked (clip-path on ::view-transition-new(root)). Without the API, or when
 * the system asks for less motion, the theme simply changes.
 */
@Injectable({ providedIn: 'root' })
export class Theme {
  private appRef = inject(ApplicationRef);
  readonly choice = signal<ThemeChoice>(Theme.saved());

  constructor() { Theme.paint(this.choice()); }

  get dark() { return this.choice() === 'dark'; }
  get icon() { return this.dark ? 'light_mode' : 'dark_mode'; }
  get label() { return this.dark ? 'Passer au thème clair' : 'Passer au thème sombre'; }

  toggle(event?: MouseEvent) {
    const next: ThemeChoice = this.dark ? 'light' : 'dark';
    const apply = () => {
      this.choice.set(next);
      Theme.paint(next);
      try { localStorage.setItem(KEY, next); } catch { /* private window: not remembered */ }
      this.appRef.tick();                       // the new picture must show the new icon too
    };
    const doc = document as Document & { startViewTransition?: (update: () => void) => { ready: Promise<void>; finished: Promise<void> } };
    if (!doc.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) { apply(); return; }

    // the circle starts at the button (or the top-right corner from the keyboard)
    const box = (event?.currentTarget as HTMLElement | null)?.getBoundingClientRect();
    const x = event?.clientX || (box ? box.left + box.width / 2 : innerWidth - 40);
    const y = event?.clientY || (box ? box.top + box.height / 2 : 40);
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    // the page's own transition (styles.scss) is off while the circle reveals the new theme
    document.documentElement.classList.add('theme-switching');
    const transition = doc.startViewTransition(apply);
    transition.finished.finally(() => document.documentElement.classList.remove('theme-switching'));
    transition.ready.then(() => document.documentElement.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: 650, easing: 'cubic-bezier(0.22, 1, 0.36, 1)', pseudoElement: '::view-transition-new(root)' },
    )).catch(() => { /* skipped transition: the theme is already applied */ });
  }

  /** Also run by index.html before Angular starts, so the page never flashes the wrong theme. */
  static paint(choice: ThemeChoice) {
    const root = document.documentElement;
    root.dataset['theme'] = choice;
    root.style.colorScheme = choice;
  }

  private static saved(): ThemeChoice {
    try {
      const value = localStorage.getItem(KEY);
      if (value === 'light' || value === 'dark') return value;
      if (value === 'auto') return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    } catch { /* no storage */ }
    return 'light';                             // the most readable on a projector
  }
}
