import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';

import { Api, errorText } from '../core/api';
import { HelpLink } from '../core/models';
import { Profile } from '../core/profile';

interface HelpTurn { role: 'user' | 'assistant'; content: string; links?: HelpLink[]; error?: boolean; }

/** The site assistant: a button on every page, answers "how do I…?" with links. */
@Component({
  selector: 'app-site-help',
  imports: [FormsModule, RouterLink, MatButtonModule, MatIconModule, MatInputModule, MatProgressBarModule, MatTooltipModule],
  template: `
    @if (open()) {
      <section class="help-panel" role="dialog" aria-label="Aide du site">
        <header>
          <mat-icon>support_agent</mat-icon><strong>Assistant du site</strong>
          <button mat-icon-button (click)="open.set(false)" aria-label="Fermer"><mat-icon>close</mat-icon></button>
        </header>
        <div class="turns">
          @if (!turns().length) {
            <p class="intro">Demande-moi comment faire quelque chose sur la plateforme : je te dis où aller et je te donne le lien.</p>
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
            <input matInput [(ngModel)]="input" name="q" placeholder="Comment importer mon LinkedIn ?" maxlength="1000">
          </mat-form-field>
          <button mat-icon-button type="submit" [disabled]="thinking() || !input.trim()" aria-label="Envoyer"><mat-icon>send</mat-icon></button>
        </form>
      </section>
    }
    <button mat-fab class="help-fab" (click)="open.set(!open())" [matTooltip]="open() ? 'Fermer l’aide' : 'Besoin d’aide ?'"
            aria-label="Aide du site"><mat-icon>{{ open() ? 'close' : 'help' }}</mat-icon></button>
  `,
  styles: `
    :host { position: fixed; right: 20px; bottom: 20px; z-index: 1000; display: flex; flex-direction: column; align-items: flex-end; gap: 12px; }
    .help-panel { width: min(380px, calc(100vw - 32px)); max-height: min(560px, calc(100vh - 110px)); display: flex; flex-direction: column;
      background: var(--mat-sys-surface-container-high); color: var(--mat-sys-on-surface); border-radius: 16px;
      box-shadow: 0 8px 30px rgb(0 0 0 / .35); overflow: hidden; }
    header { display: flex; align-items: center; gap: 8px; padding: 8px 8px 8px 14px; border-bottom: 1px solid var(--mat-sys-outline-variant); }
    header strong { flex: 1; }
    .turns { flex: 1; overflow: auto; padding: 10px 12px; display: flex; flex-direction: column; gap: 10px; }
    .intro { margin: 0; font: var(--mat-sys-body-medium); color: var(--mat-sys-on-surface-variant); }
    .chip { text-align: left; border: 1px solid var(--mat-sys-outline-variant); background: transparent; color: inherit;
      border-radius: 10px; padding: 6px 10px; cursor: pointer; font: var(--mat-sys-body-small); }
    .chip:hover { background: var(--mat-sys-surface-container); }
    .turn { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
    .turn.user { align-items: flex-end; }
    .bubble { max-width: 92%; padding: 8px 12px; border-radius: 14px; white-space: pre-wrap; background: var(--mat-sys-surface-container);
      font: var(--mat-sys-body-medium); }
    .turn.user .bubble { background: var(--mat-sys-primary-container); color: var(--mat-sys-on-primary-container); }
    .bubble.error { color: var(--bad, #c62828); }
    .links { display: flex; flex-wrap: wrap; gap: 6px; }
    .ask { display: flex; align-items: center; gap: 6px; padding: 6px 8px 8px 12px; border-top: 1px solid var(--mat-sys-outline-variant); }
    .grow { flex: 1; }
  `,
})
export class SiteHelp {
  private api = inject(Api);
  private router = inject(Router);
  private profile = inject(Profile);

  protected readonly open = signal(false);
  protected readonly turns = signal<HelpTurn[]>([]);
  protected readonly thinking = signal(false);
  protected input = '';
  protected readonly examples = [
    'Par où je commence ?',
    'Comment créer un CV à partir de mon LinkedIn et de mon GitHub ?',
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
