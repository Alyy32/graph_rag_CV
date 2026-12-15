import { Component, ElementRef, OnDestroy, effect, inject, input, model, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatIconModule } from '@angular/material/icon';
import { Subscription } from 'rxjs';

import { Api } from '../core/api';
import { MailFix } from '../core/models';
import { Profile } from '../core/profile';

/**
 * Where an e-mail is written, with the copilot: after a short pause it proposes the next words in grey
 * after the cursor (Tab takes them, Esc dismisses), and "Améliorer" lists fixes the student accepts one by one.
 * Both are checked on the server: nothing the CV or the text does not already say.
 */
@Component({
  selector: 'app-ai-composer',
  imports: [FormsModule, MatIconModule],
  template: `
    <div class="field" [class.thinking]="thinking()">
      <div class="mirror" aria-hidden="true" #mirror><span class="typed">{{ text() }}</span><span class="ghost">{{ ghost() }}</span></div>
      <textarea #area [rows]="rows()" [placeholder]="placeholder()" [ngModel]="text()" (ngModelChange)="typed($event)"
                (keydown)="key($event)" (scroll)="sync()" (click)="clearGhost()" aria-describedby="composer-hint"></textarea>
    </div>
    <div class="bar">
      <span id="composer-hint" class="hint">
        @if (ghost()) { <kbd>Tab</kbd> pour accepter la suggestion · <kbd>Échap</kbd> pour l'ignorer }
        @else if (thinking()) { <span class="dot"></span> Le copilote réfléchit à la suite… }
        @else { <mat-icon>rocket_launch</mat-icon> Fais une pause : le copilote propose la suite }
      </span>
      <button type="button" class="improve" (click)="improve()" [disabled]="fixing() || text().trim().length < 20">
        <mat-icon>auto_fix_high</mat-icon> {{ fixing() ? 'Relecture…' : 'Améliorer avec l’IA' }}</button>
    </div>
    @if (fixes().length) {
      <ul class="fixes">
        @for (f of fixes(); track f.id) {
          <li>
            <span class="kind">{{ f.kind }}</span>
            <span class="change"><s>{{ f.before }}</s> <mat-icon>arrow_forward</mat-icon> <strong>{{ f.after }}</strong></span>
            <span class="why">{{ f.why }}</span>
            <span class="acts">
              <button type="button" (click)="apply(f)"><mat-icon>check</mat-icon> Appliquer</button>
              <button type="button" class="ghost-btn" (click)="drop(f)">Ignorer</button>
            </span>
          </li>
        }
      </ul>
      @if (fixes().length > 1) { <button type="button" class="all" (click)="applyAll()">Tout appliquer ({{ fixes().length }})</button> }
    } @else if (fixedNone()) {
      <p class="none"><mat-icon>verified</mat-icon> Rien à corriger : ton e-mail est clair et poli.</p>
    }`,
  styles: `
    :host { display: block; }
    .field { position: relative; border: 1px solid var(--rule); border-radius: 8px; background: var(--field-bg);
      transition: box-shadow .2s, border-color .2s; }
    .field:focus-within { border-color: var(--signal); box-shadow: 3px 3px 0 color-mix(in srgb, var(--signal) 30%, transparent); }
    .field.thinking { border-color: color-mix(in srgb, var(--signal) 55%, transparent); }
    textarea, .mirror { box-sizing: border-box; width: 100%; margin: 0; padding: 12px 14px; font: inherit; font-size: 14.5px;
      line-height: 1.6; letter-spacing: normal; white-space: pre-wrap; overflow-wrap: break-word; }
    textarea { position: relative; display: block; resize: vertical; border: 0; outline: none; background: transparent; color: var(--ink); min-height: 140px; }
    .mirror { position: absolute; inset: 0; overflow: hidden; pointer-events: none; color: transparent; }
    .ghost { color: color-mix(in srgb, var(--ink-soft) 70%, transparent); background: color-mix(in srgb, var(--signal) 10%, transparent);
      border-radius: 3px; }
    .bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 8px; flex-wrap: wrap; }
    .hint { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--ink-soft); }
    .hint mat-icon { font-size: 16px; width: 16px; height: 16px; color: var(--signal); }
    kbd { font-family: var(--mono); font-size: 11px; padding: 1px 6px; border-radius: 4px; border: 1px solid var(--rule); background: var(--card-bg); }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--signal); animation: blink .9s ease-in-out infinite alternate; }
    @keyframes blink { from { opacity: .25; transform: scale(.7); } }
    .improve, .fixes button, .all { display: inline-flex; align-items: center; gap: 6px; padding: 7px 12px; border-radius: 6px; cursor: pointer;
      font: inherit; font-size: 13px; font-weight: 600; border: 1.5px solid var(--ink); background: var(--card-bg); color: var(--ink); }
    .improve mat-icon, .fixes mat-icon { font-size: 17px; width: 17px; height: 17px; }
    .improve:hover:not(:disabled) { background: color-mix(in srgb, var(--signal) 12%, transparent); }
    .improve:disabled { opacity: .5; cursor: default; }
    .fixes { list-style: none; margin: 12px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
    .fixes li { display: grid; grid-template-columns: auto 1fr auto; gap: 4px 12px; align-items: center; padding: 10px 12px;
      border-radius: 8px; border: 1px solid var(--rule); background: var(--card-bg); animation: in .3s ease-out both; }
    @keyframes in { from { opacity: 0; transform: translateY(6px); } }
    .kind { font-family: var(--mono); font-size: 10.5px; letter-spacing: .1em; text-transform: uppercase; color: var(--signal-text); }
    .change { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .change s { color: var(--ink-soft); text-decoration-color: color-mix(in srgb, var(--bad) 60%, transparent); }
    .change mat-icon { color: var(--signal); }
    .why { grid-column: 2; font-size: 12.5px; color: var(--ink-soft); }
    .acts { grid-row: 1 / span 2; grid-column: 3; display: flex; gap: 6px; }
    .fixes .ghost-btn { border-color: transparent; background: transparent; color: var(--ink-soft); }
    .all { margin-top: 8px; background: var(--btn-bg); color: var(--btn-fg); border-color: var(--btn-bg); }
    .none { display: flex; align-items: center; gap: 6px; margin: 10px 0 0; color: var(--ok); font-size: 13px; }
    .none mat-icon { font-size: 17px; width: 17px; height: 17px; }
  `,
})
export class AiComposer implements OnDestroy {
  private api = inject(Api);
  private profile = inject(Profile);
  readonly text = model('');
  readonly company = input('');
  readonly targetJob = input('');
  /** the message being answered: the copilot may reuse what it says (a date, a name) */
  readonly context = input('');
  readonly placeholder = input('Écris ton message…');
  readonly rows = input(9);

  protected readonly ghost = signal('');
  protected readonly thinking = signal(false);
  protected readonly fixing = signal(false);
  protected readonly fixes = signal<MailFix[]>([]);
  protected readonly fixedNone = signal(false);
  private area = viewChild<ElementRef<HTMLTextAreaElement>>('area');
  private mirror = viewChild<ElementRef<HTMLDivElement>>('mirror');
  private timer?: ReturnType<typeof setTimeout>;
  private pending?: Subscription;

  constructor() {
    effect(() => { this.text(); queueMicrotask(() => this.sync()); });
  }

  protected typed(value: string) {
    this.text.set(value);
    this.clearGhost();
    this.fixedNone.set(false);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.suggest(), 1100);
  }

  /** after a pause with the cursor at the end of the text, the copilot proposes what comes next */
  private suggest() {
    const area = this.area()?.nativeElement;
    const text = this.text();
    if (!area || area.selectionStart !== text.length || text.trim().length < 12 || /\s{2,}$/.test(text)) return;
    this.thinking.set(true);
    this.pending?.unsubscribe();
    this.pending = this.api.mailComplete(text, this.company(), this.targetJob(), this.profile.cvText(), this.context()).subscribe({
      next: job => {
        if (job.status === 'running') return;
        this.thinking.set(false);
        // only if the student has not typed meanwhile
        if (job.status === 'done' && job.result?.continuation && this.text() === text) this.ghost.set(job.result.continuation);
      },
      error: () => this.thinking.set(false),
    });
  }

  protected key(event: KeyboardEvent) {
    if (event.key === 'Tab' && this.ghost()) {
      event.preventDefault();
      this.text.set(this.text() + this.ghost());
      this.ghost.set('');
      queueMicrotask(() => { const a = this.area()?.nativeElement; if (a) { a.selectionStart = a.selectionEnd = a.value.length; } });
    } else if (event.key === 'Escape') {
      this.clearGhost();
    }
  }

  protected clearGhost() {
    this.ghost.set('');
    this.thinking.set(false);
    this.pending?.unsubscribe();
  }

  protected sync() {
    const a = this.area()?.nativeElement, m = this.mirror()?.nativeElement;
    if (a && m) m.scrollTop = a.scrollTop;
  }

  protected improve() {
    this.fixing.set(true);
    this.fixes.set([]);
    this.fixedNone.set(false);
    this.api.mailFix(this.text(), this.company(), this.targetJob(), this.profile.cvText(), this.context()).subscribe({
      next: job => {
        if (job.status === 'running') return;
        this.fixing.set(false);
        const list = job.result?.fixes ?? [];
        this.fixes.set(list);
        this.fixedNone.set(job.status === 'done' && !list.length);
      },
      error: () => this.fixing.set(false),
    });
  }

  protected apply(f: MailFix) {
    if (this.text().includes(f.before)) this.text.set(this.text().replace(f.before, f.after));
    this.drop(f);
  }
  protected drop(f: MailFix) { this.fixes.update(list => list.filter(x => x.id !== f.id)); }
  protected applyAll() { for (const f of [...this.fixes()]) this.apply(f); }

  ngOnDestroy() { clearTimeout(this.timer); this.pending?.unsubscribe(); }
}
