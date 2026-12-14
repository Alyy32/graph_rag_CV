import { Component, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';

import { Api, errorText } from '../../core/api';
import { InterviewPrep } from '../../core/models';

export interface InterviewData { id: string; name: string; targetJob: string; cvText: string; }

/** The interview, prepared: likely questions with answers from the CV, the company, what to ask. */
@Component({
  selector: 'app-interview-dialog',
  imports: [MatButtonModule, MatDialogModule, MatIconModule, MatProgressBarModule],
  template: `
    <h2 mat-dialog-title>Préparer l'entretien — {{ data.name }}</h2>
    <mat-dialog-content>
      @if (busy()) {
        <p class="muted">{{ step() || 'Préparation' }}… (environ 30 secondes)</p>
        <mat-progress-bar mode="indeterminate" />
      }
      @if (error()) { <div class="notice bad"><mat-icon>error</mat-icon>{{ error() }}</div> }
      @if (prep(); as p) {
        @if (p.company.length) {
          <h3><mat-icon>apartment</mat-icon> L'entreprise, d'après son site</h3>
          <ul>@for (f of p.company; track f) { <li>{{ f }}</li> }</ul>
        } @else {
          <p class="small muted">Son site n'a pas pu être lu : regarde sa page « à propos » avant l'entretien.</p>
        }
        <h3><mat-icon>quiz</mat-icon> Les questions probables</h3>
        <ol class="questions">
          @for (q of p.questions; track q.question) {
            <li>
              <strong>{{ q.question }}</strong>
              <div class="small muted">Ce qu'on cherche : {{ q.why }}</div>
              @if (q.hint) {
                <div class="hint"><mat-icon>lightbulb</mat-icon><span>{{ q.hint }}
                  <span class="from small">Dans ton CV : « {{ q.from_cv }} »</span></span></div>
              }
            </li>
          }
        </ol>
        @if (p.ask_them.length) {
          <h3><mat-icon>record_voice_over</mat-icon> Ce que tu peux leur demander</h3>
          <ul>@for (q of p.ask_them; track q) { <li>{{ q }}</li> }</ul>
        }
        @if (p.tips.length) {
          <h3><mat-icon>tips_and_updates</mat-icon> Conseils</h3>
          <ul>@for (t of p.tips; track t) { <li>{{ t }}</li> }</ul>
        }
        <p class="small muted">Les faits sur l'entreprise viennent de son site, les idées de réponse d'une ligne de ton CV
          (citée) : rien n'est inventé.@if (p.dropped.length) { {{ p.dropped.length }} idée(s) écartée(s) car elles citaient
          un outil ou un nom absent de ton CV. }</p>
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      @if (prep()) { <button mat-button (click)="run()"><mat-icon>refresh</mat-icon> Autres questions</button> }
      <button mat-flat-button mat-dialog-close>Fermer</button>
    </mat-dialog-actions>`,
  styles: `
    h3 { display: flex; align-items: center; gap: 8px; font: var(--mat-sys-title-small); margin: 18px 0 6px; }
    h3 mat-icon { color: var(--mat-sys-primary); font-size: 20px; width: 20px; height: 20px; }
    ul, ol { margin: 0; padding-left: 22px; display: flex; flex-direction: column; gap: 6px; }
    .questions li { margin-bottom: 6px; }
    .hint { display: flex; gap: 8px; margin-top: 6px; padding: 8px 10px; border-radius: 10px;
      background: var(--mat-sys-surface-container); }
    .hint mat-icon { color: var(--warn); font-size: 18px; width: 18px; height: 18px; flex: none; }
    .from { display: block; margin-top: 4px; color: var(--mat-sys-on-surface-variant); font-style: italic; }
  `,
})
export class InterviewDialog {
  protected readonly data = inject<InterviewData>(MAT_DIALOG_DATA);
  private api = inject(Api);
  protected readonly prep = signal<InterviewPrep | null>(null);
  protected readonly busy = signal(false);
  protected readonly step = signal('');
  protected readonly error = signal('');

  constructor() { this.run(); }

  protected run() {
    this.busy.set(true);
    this.error.set('');
    this.api.prepareInterview(this.data.id, this.data.cvText).subscribe({
      next: job => {
        if (job.progress?.step) this.step.set(job.progress.step);
        if (job.status === 'error') { this.busy.set(false); this.error.set(job.error ?? 'Préparation impossible.'); }
        if (job.status === 'done' && job.result) { this.busy.set(false); this.prep.set(job.result); }
      },
      error: e => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }
}
