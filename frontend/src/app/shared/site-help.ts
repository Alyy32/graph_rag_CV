import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';

import { Api, errorText } from '../core/api';
import { HelpLink } from '../core/models';
import { Copilot } from '../core/copilot';
import { Profile } from '../core/profile';
import { Tour } from '../core/tour';

interface HelpTurn { role: 'user' | 'assistant'; content: string; links?: HelpLink[]; error?: boolean; }

/** The AI copilot: a button on every page, answers "how do I…?" with links; pages can open it with a question. */
@Component({
  selector: 'app-site-help',
  imports: [FormsModule, RouterLink, MatButtonModule, MatIconModule, MatInputModule, MatProgressBarModule, MatTooltipModule],
  template: `
    @if (open()) {
      <section class="help-panel" role="dialog" aria-label="Guide du site">
        <header>
          <mat-icon class="spark" aria-hidden="true">rocket_launch</mat-icon><span class="title"><strong>Ton guide</strong><small>Guide du site</small></span>
          <button mat-icon-button (click)="visit()" matTooltip="Revoir la visite guidée" aria-label="Revoir la visite guidée"><mat-icon>explore</mat-icon></button>
          <button mat-icon-button (click)="open.set(false)" aria-label="Fermer"><mat-icon>close</mat-icon></button>
        </header>
        <div class="turns">
          @if (!turns().length) {
            <p class="intro">Je connais chaque étape de la plateforme. Demande-moi par où commencer, comment faire quelque
              chose, ou quoi faire ensuite : je te réponds et je te donne le lien.</p>
            <button class="chip tour-chip" (click)="visit()"><mat-icon>explore</mat-icon> Fais-moi visiter le site</button>
            @for (q of examples; track q) { <button class="chip" (click)="ask(q)">{{ q }}</button> }
          }
          @for (t of turns(); track $index) {
            <div class="turn" [class.user]="t.role === 'user'">
              <div class="bubble" [class.error]="t.error">{{ t.content }}</div>
              @if (t.links?.length) {
                <div class="links">
                  @for (l of t.links; track l.label) {
                    @if (l.path) {
                      <a mat-stroked-button [routerLink]="l.path" (click)="compact()"><mat-icon>arrow_forward</mat-icon>{{ l.label }}</a>
                    } @else {
                      <a mat-stroked-button [href]="l.url" target="_blank" rel="noopener"><mat-icon>open_in_new</mat-icon>{{ l.label }}</a>
                    }
                  }
                </div>
              }
            </div>
          }
          @if (thinking()) { <mat-progress-bar mode="indeterminate" /> }
        </div>
        <form class="ask" (ngSubmit)="ask()">
          <mat-form-field subscriptSizing="dynamic" class="grow">
            <input matInput [(ngModel)]="input" name="q" placeholder="Comment créer mon CV sans fichier ?" maxlength="1000">
          </mat-form-field>
          <button mat-icon-button type="submit" [disabled]="thinking() || !input.trim()" aria-label="Envoyer"><mat-icon>send</mat-icon></button>
        </form>
      </section>
    }
    <button class="help-fab" [class.on]="open()" (click)="open.set(!open())" [attr.aria-label]="open() ? 'Fermer le guide' : 'Ouvrir le guide du site'">
      @if (open()) { <mat-icon>close</mat-icon> } @else { <mat-icon class="spark" aria-hidden="true">rocket_launch</mat-icon><span class="word">Guide</span> }
    </button>
  `,
  styles: `
    :host { position: fixed; right: 20px; bottom: 20px; z-index: 1000; display: flex; flex-direction: column; align-items: flex-end; gap: 12px; }
    /* on a tablet or a phone the steps bar runs along the bottom: the guide waits just above it */
    @media (max-width: 900px) { :host { bottom: 94px; right: 12px; } }
    @media (max-width: 560px) { :host { bottom: 80px; right: 10px; } }
    .help-panel { width: min(390px, calc(100vw - 32px)); max-height: min(580px, calc(100vh - 110px)); display: flex; flex-direction: column;
      background: var(--card-bg); color: var(--ink); border-radius: 10px; border: 1px solid var(--rule);
      box-shadow: 8px 8px 0 color-mix(in srgb, var(--signal) 35%, transparent); overflow: hidden;
      animation: panel-in .35s cubic-bezier(.22, 1, .36, 1); transform-origin: bottom right; }
    @keyframes panel-in { from { opacity: 0; transform: translateY(12px) scale(.96); } }
    header { display: flex; align-items: center; gap: 10px; padding: 10px 8px 10px 14px; border-bottom: 1px solid var(--rule);
      background: var(--ink); color: var(--paper); }
    header .spark { color: var(--signal); font-size: 20px; width: 20px; height: 20px; animation: twirl 4s ease-in-out infinite; }
    @keyframes twirl { 50% { transform: rotate(25deg) scale(1.1); } }
    header .title { flex: 1; display: flex; flex-direction: column; line-height: 1.15; }
    header strong { font-family: var(--display); font-size: 14px; font-weight: 600; }
    header small { font-family: var(--mono); font-size: 10px; letter-spacing: .12em; text-transform: uppercase; opacity: .7; }
    header button { color: var(--paper); }
    .turns { flex: 1; overflow: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
    .intro { margin: 0; color: var(--ink-soft); line-height: 1.5; }
    .tour-chip { display: inline-flex; align-items: center; gap: 6px; border-style: solid !important; font-weight: 600; }
    .tour-chip mat-icon { font-size: 18px; width: 18px; height: 18px; color: var(--signal); }
    .chip { text-align: left; border: 1px dashed var(--signal); background: transparent; color: var(--ink);
      border-radius: 6px; padding: 7px 10px; cursor: pointer; font: inherit; font-size: 13px; transition: background .2s; }
    .chip:hover { background: color-mix(in srgb, var(--signal) 10%, transparent); }
    .turn { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; animation: panel-in .3s ease-out; }
    .turn.user { align-items: flex-end; }
    .bubble { max-width: 92%; padding: 9px 12px; border-radius: 8px; white-space: pre-wrap; background: color-mix(in srgb, var(--signal) 8%, var(--card-bg));
      border: 1px solid var(--rule); line-height: 1.45; }
    .turn.user .bubble { background: var(--ink); color: var(--paper); border-color: var(--ink); }
    .bubble.error { color: var(--bad); }
    .links { display: flex; flex-wrap: wrap; gap: 6px; }
    .ask { display: flex; align-items: center; gap: 6px; padding: 6px 8px 8px 12px; border-top: 1px solid var(--rule); }
    .grow { flex: 1; }
    .help-fab { display: inline-flex; align-items: center; gap: 8px; height: 48px; padding: 0 18px; border-radius: 8px; cursor: pointer;
      border: 1.5px solid var(--ink); background: var(--ink); color: var(--paper); font: inherit; font-weight: 600; font-size: 15px;
      box-shadow: 4px 4px 0 var(--signal); transition: transform .12s, box-shadow .12s; }
    .help-fab:hover { transform: translate(-1px, -1px); box-shadow: 6px 6px 0 var(--signal); }
    .help-fab:active { transform: translate(3px, 3px); box-shadow: 0 0 0 var(--signal); }
    .help-fab .spark { color: var(--signal); font-size: 20px; width: 20px; height: 20px; animation: twirl 4s ease-in-out infinite; }
    .help-fab.on { padding: 0 12px; }
    /* closed: a round rocket, so it covers little of the page; the word comes back on wide screens */
    .help-fab:not(.on) { width: 52px; height: 52px; padding: 0; justify-content: center; border-radius: 50%; }
    .help-fab:not(.on) .word { display: none; }
    @media (min-width: 900px) { .help-fab:not(.on) { width: auto; height: auto; padding: 10px 16px; border-radius: 8px; }
      .help-fab:not(.on) .word { display: inline; } }
    @media (prefers-reduced-motion: reduce) { .help-panel, .turn, .spark { animation: none !important; } }
  `,
})
export class SiteHelp {
  private api = inject(Api);
  private router = inject(Router);
  private profile = inject(Profile);

  private copilot = inject(Copilot);
  private tour = inject(Tour);
  protected readonly open = this.copilot.open;

  /** Cosmo's guided visit, again: the guide closes and the tour starts from the beginning. */
  protected visit() { this.open.set(false); this.tour.start(); }

  constructor() {
    // a page asked something on the student's behalf: ask it now
    effect(() => {
      const question = this.copilot.pending();
      if (!question) return;
      this.copilot.pending.set(null);
      queueMicrotask(() => this.ask(question));
    });
  }
  protected readonly turns = signal<HelpTurn[]>([]);
  protected readonly thinking = signal(false);
  protected input = '';
  protected readonly examples = [
    'Par où je commence ?',
    'Je n’ai pas de CV : comment je fais ?',
    'Comment trouver des entreprises et leur envoyer une candidature ?',
  ];

  /** On a small screen the panel would hide the page it just linked to. */
  protected compact() { if (window.innerWidth < 700) this.open.set(false); }

  protected ask(text = this.input) {
    const question = text.trim();
    if (!question || this.thinking()) return;
    this.input = '';
    const history = this.turns().filter(t => !t.error).map(t => ({ role: t.role, content: t.content }));
    this.turns.update(list => [...list, { role: 'user', content: question }]);
    this.thinking.set(true);
    this.api.siteHelp(question, history, this.router.url, this.profile.hasCv(), this.profile.targetJob()).subscribe({
      next: state => {
        if (state.status === 'error') {
          this.thinking.set(false);
          this.turns.update(list => [...list, { role: 'assistant', content: state.error || 'Réponse impossible.', error: true }]);
        }
        if (state.status !== 'done' || !state.result) return;
        this.thinking.set(false);
        const r = state.result;
        this.turns.update(list => [...list, { role: 'assistant', content: r.message, links: r.links }]);
      },
      error: e => {
        this.thinking.set(false);
        this.turns.update(list => [...list, { role: 'assistant', content: errorText(e), error: true }]);
      },
    });
  }
}
