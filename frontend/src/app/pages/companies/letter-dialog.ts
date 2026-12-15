import { Clipboard } from '@angular/cdk/clipboard';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';

import { Api, errorText, openMail } from '../../core/api';
import { CompanyRow, Letter } from '../../core/models';

export interface LetterData { row: CompanyRow; targetJob: string; cvText: string }

const SAFE_MAILTO = 1900;

export function mailtoWith(email: string, targetJob: string, body: string): string {
  return `mailto:${email}?subject=${encodeURIComponent('Candidature spontanée — ' + targetJob)}`
    + `&body=${encodeURIComponent(body)}`;
}

@Component({
  selector: 'app-letter-dialog',
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatIconModule, MatProgressBarModule],
  template: `
    <h2 mat-dialog-title>Lettre pour {{ data.row.company.display_name }}</h2>
    <mat-dialog-content class="content">
      @if (writing()) {
        <div class="writing">
          <mat-icon>edit_note</mat-icon>
          <p>Le modèle de langage lit le site de l'entreprise et ton CV, puis écrit la lettre…</p>
          <mat-progress-bar mode="indeterminate" />
          <span class="small muted">{{ seconds() }} s · 15 à 40 s en général</span>
        </div>
      } @else if (error()) {
        <div class="notice bad"><mat-icon>error</mat-icon>{{ error() }}</div>
      } @else if (letter(); as l) {
        @if (l.generic) {
          <div class="notice warn small"><mat-icon>info</mat-icon>Le modèle n'a pas pu écrire la lettre ({{ l.error }}) : voici la lettre standard.</div>
        } @else if (l.unsupported.length) {
          <div class="notice warn small"><mat-icon>warning</mat-icon>
            <span>À vérifier : <strong>{{ l.unsupported.join(', ') }}</strong> — ces mots ne sont ni dans ton CV ni sur le site de l'entreprise.</span></div>
        } @else {
          <div class="notice ok small"><mat-icon>verified</mat-icon>Chaque nom, sigle et chiffre vient de ton CV ou du site de l'entreprise. Relis quand même : c'est un brouillon.</div>
        }
        <textarea class="editor" [ngModel]="text()" (ngModelChange)="text.set($event)" rows="16"></textarea>
        @if (tooLong()) {
          <div class="small warn-text">Lettre longue : certaines messageries la coupent. Si elle arrive tronquée, utilise « Copier ».</div>
        }
        @if (!l.generic) {
          <details class="sources small">
            <summary>Sources utilisées par le modèle</summary>
            <strong>Sur le site de l'entreprise</strong>
            <ul>@for (f of l.site_facts_used; track f) { <li>{{ f }}</li> } @empty { <li class="muted">aucune phrase lisible : la lettre parle du secteur</li> }</ul>
            <strong>Dans ton CV</strong>
            <ul>@for (f of l.cv_lines_used; track f) { <li>{{ f }}</li> }</ul>
          </details>
        }
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <span class="small muted to">À : {{ data.row.company.email }}</span>
      <button mat-button mat-dialog-close>Fermer</button>
      <button mat-stroked-button (click)="copy()" [disabled]="!text()"><mat-icon>content_copy</mat-icon> Copier</button>
      <button mat-flat-button (click)="send()" [disabled]="!text() || sending()"><mat-icon>send</mat-icon> Envoyer</button>
    </mat-dialog-actions>`,
  styles: [`
    .content { min-width: min(720px, 86vw); }
    .writing { text-align: center; padding: 24px 8px; display: flex; flex-direction: column; gap: 10px; align-items: center; }
    .writing mat-icon { font-size: 40px; width: 40px; height: 40px; color: var(--mat-sys-primary); }
    .writing mat-progress-bar { width: 100%; }
    .editor { display: block; width: 100%; box-sizing: border-box; margin-top: 12px; padding: 14px; border-radius: 12px; font: inherit;
      line-height: 1.55; color: inherit; background: var(--mat-sys-surface-container-low);
      border: 1px solid var(--mat-sys-outline-variant); resize: vertical; }
    .sources { margin-top: 10px; } .sources ul { margin: 4px 0 8px; padding-left: 18px; }
    .warn-text { color: var(--warn); }
    .to { margin-right: auto; padding-left: 8px; }`],
})
export class LetterDialog {
  protected readonly data = inject<LetterData>(MAT_DIALOG_DATA);
  private ref = inject(MatDialogRef<LetterDialog, boolean>);
  private api = inject(Api);
  private clipboard = inject(Clipboard);
  private snack = inject(MatSnackBar);

  protected readonly writing = signal(true);
  protected readonly seconds = signal(0);
  protected readonly error = signal('');
  protected readonly letter = signal<Letter | null>(null);
  protected readonly text = signal('');
  protected readonly sending = signal(false);

  constructor() {
    this.api.letter(this.data.row, this.data.targetJob, this.data.cvText).subscribe({
      next: job => {
        this.seconds.set(Math.round(job.seconds));
        if (job.status === 'done' && job.result) { this.letter.set(job.result); this.text.set(job.result.text); }
        if (job.status === 'error') this.error.set(job.error ?? 'échec');
        if (job.status !== 'running') this.writing.set(false);
      },
      error: e => { this.writing.set(false); this.error.set(errorText(e)); },
    });
  }

  protected tooLong() {
    return mailtoWith(this.data.row.company.email, this.data.targetJob, this.text()).length > SAFE_MAILTO;
  }

  protected copy() {
    this.clipboard.copy(this.text());
    this.snack.open('Lettre copiée.', undefined, { duration: 2500 });
  }

  /** Opens the student's own mail app with the letter, and adds the application to the tracker. */
  protected send() {
    this.sending.set(true);
    openMail(mailtoWith(this.data.row.company.email, this.data.targetJob, this.text()));
    const personalised = !!this.letter() && !this.letter()!.generic;
    this.api.addApplication(this.data.row, this.data.targetJob, this.text(), personalised).subscribe({
      next: () => {
        this.snack.open('Ajoutée à tes candidatures. Relance proposée dans 10 jours sans réponse.', 'OK', { duration: 5000 });
        this.ref.close(true);
      },
      error: e => { this.sending.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }
}
