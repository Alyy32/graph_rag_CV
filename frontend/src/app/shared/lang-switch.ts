import { Component, ElementRef, HostListener, inject, input, signal } from '@angular/core';

import { I18n, LANGS, Lang } from '../core/i18n';

/** FR · EN · ع : the language of the interface, remembered in this browser. */
@Component({
  selector: 'app-lang-switch',
  template: `
    <div class="wrap" [class.floating]="floating()" [class.below]="below()" translate="no">
      <button type="button" class="toggle" (click)="open.set(!open())" [attr.aria-expanded]="open()"
              aria-haspopup="menu" aria-label="Langue · Language · اللغة">{{ current().short }}</button>
      @if (open()) {
        <div class="menu" role="menu">
          @for (l of langs; track l.id) {
            <button type="button" role="menuitemradio" [attr.aria-checked]="l.id === i18n.lang()" [class.on]="l.id === i18n.lang()"
                    [attr.lang]="l.id" (click)="pick(l.id)"><b>{{ l.short }}</b>{{ l.label }}</button>
          }
        </div>
      }
    </div>`,
  styles: `
    :host { display: inline-block; }
    .wrap { position: relative; }
    .toggle { width: 40px; height: 40px; border-radius: 8px; display: grid; place-items: center; cursor: pointer; font: inherit;
      font-family: var(--mono); font-weight: 600; font-size: 13px; border: 1.5px solid var(--ink); background: var(--card-bg); color: var(--ink);
      box-shadow: 3px 3px 0 var(--signal); transition: transform .12s, box-shadow .12s; }
    .toggle:hover { transform: translate(-1px, -1px); box-shadow: 4px 4px 0 var(--signal); }
    .toggle:focus-visible { outline: 2px solid var(--signal); outline-offset: 3px; }
    .floating { position: fixed; top: 16px; inset-inline-end: 70px; z-index: 20; }
    .floating .toggle { width: 44px; height: 44px; }
    .menu { position: absolute; z-index: 40; bottom: calc(100% + 8px); inset-inline-start: 0; min-width: 150px; padding: 6px; border-radius: 8px;
      background: var(--card-bg); border: 1px solid var(--rule); box-shadow: 4px 4px 0 color-mix(in srgb, var(--signal) 40%, transparent);
      display: flex; flex-direction: column; gap: 2px; animation: pop .18s ease-out; }
    .below .menu { bottom: auto; top: calc(100% + 8px); inset-inline-start: auto; inset-inline-end: 0; }
    .floating .menu { bottom: auto; top: calc(100% + 8px); inset-inline-start: auto; inset-inline-end: 0; }
    @keyframes pop { from { opacity: 0; transform: translateY(4px); } }
    .menu button { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border: 0; border-radius: 6px; background: none;
      color: var(--ink); font: inherit; font-size: 14px; cursor: pointer; text-align: start; }
    .menu button b { width: 22px; font-family: var(--mono); font-size: 12px; color: var(--signal-text); }
    .menu button:hover { background: color-mix(in srgb, var(--signal) 10%, transparent); }
    .menu button.on { background: var(--ink); color: var(--paper); }
    .menu button.on b { color: var(--signal); }
  `,
})
export class LangSwitch {
  protected readonly i18n = inject(I18n);
  private host = inject(ElementRef<HTMLElement>);
  readonly floating = input(false);
  /** in a top bar: the menu opens downward */
  readonly below = input(false);
  protected readonly open = signal(false);
  protected readonly langs = LANGS;

  protected current() { return LANGS.find(l => l.id === this.i18n.lang()) ?? LANGS[0]; }

  protected pick(lang: Lang) {
    this.open.set(false);
    if (lang === this.i18n.lang()) return;
    // the page loads again in the new language: dates, numbers and the whole text follow it
    try { localStorage.setItem('orientation-graphrag:lang', lang); } catch { /* private mode */ }
    location.reload();
  }

  @HostListener('document:click', ['$event'])
  protected outside(event: MouseEvent) {
    if (this.open() && !this.host.nativeElement.contains(event.target as Node)) this.open.set(false);
  }

  @HostListener('document:keydown.escape')
  protected escape() { this.open.set(false); }
}
