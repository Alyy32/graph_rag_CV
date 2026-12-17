import { Clipboard } from '@angular/cdk/clipboard';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';

import { Api, errorText, openMail } from '../../core/api';
import { Celebrate } from '../../core/celebrate';
import { CompanyRow, Letter, MailStatus, ResumeSummary } from '../../core/models';
import { AiComposer } from '../../shared/ai-composer';
import { RouterLink } from '@angular/router';

export interface LetterData { row: CompanyRow; targetJob: string; cvText: string }

const SAFE_MAILTO = 1900;

export function mailtoWith(email: string, targetJob: string, body: string): string {
  return `mailto:${email}?subject=${encodeURIComponent('Candidature spontanée — ' + targetJob)}`
    + `&body=${encodeURIComponent(body)}`;
}

@Component({
  selector: 'app-letter-dialog',
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatIconModule, MatProgressBarModule, AiComposer, RouterLink],
  template: `
    <h2 mat-dialog-title>Lettre pour {{ data.row.company.display_name }}</h2>
    <mat-dialog-content class="content">
      @if (writing()) {
        <div class="writing">
          <mat-icon>edit_note</mat-icon>
          <p>La plateforme lit le site de l'entreprise et ton CV, puis écrit la lettre…</p>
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
        <app-ai-composer class="editor" [(text)]="text" [company]="data.row.company.display_name" [targetJob]="data.targetJob" [rows]="14" />
        @if (mail()?.connected) {
          <div class="via">
            <label class="small">Objet <input [ngModel]="subject()" (ngModelChange)="subject.set($event)"></label>
            <label class="small">CV joint en PDF
              <select [ngModel]="resumeId()" (ngModelChange)="resumeId.set($event)">
                <option value="">Aucun</option>
                @for (r of resumes(); track r.id) { <option [value]="r.id">{{ r.title }}</option> }
              </select></label>
          </div>
        } @else if (mail()) {
          <div class="notice small"><mat-icon>forward_to_inbox</mat-icon>
            <span>Connecte ta boîte dans la <a routerLink="/messagerie" mat-dialog-close>Messagerie</a> : la lettre partira de ton adresse avec ton CV en PDF, et les réponses seront suivies pour toi.</span></div>
        }
        @if (!mail()?.connected && tooLong()) {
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
      <button mat-flat-button (click)="send()" [disabled]="!text() || sending()"><mat-icon>send</mat-icon>
        {{ sending() ? 'Envoi…' : mail()?.connected ? 'Envoyer depuis ma boîte' : 'Envoyer' }}</button>
    </mat-dialog-actions>`,
  styles: [`
    .content { min-width: min(720px, 86vw); }
    .writing { text-align: center; padding: 24px 8px; display: flex; flex-direction: column; gap: 10px; align-items: center; }
    .writing mat-icon { font-size: 40px; width: 40px; height: 40px; color: var(--mat-sys-primary); }
    .writing mat-progress-bar { width: 100%; }
    .editor { display: block; margin-top: 12px; }
    .via { display: grid; grid-template-columns: 1fr 240px; gap: 12px; margin-top: 12px; }
    .via label { display: flex; flex-direction: column; gap: 4px; font-weight: 600; }
    .via input, .via select { font: inherit; font-weight: 400; padding: 8px 10px; border-radius: 7px; border: 1px solid var(--rule); background: var(--field-bg); color: var(--ink); }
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
  private celebrate = inject(Celebrate);

  protected readonly writing = signal(true);
  protected readonly seconds = signal(0);
  protected readonly error = signal('');
  protected readonly letter = signal<Letter | null>(null);
  protected readonly text = signal('');
  protected readonly sending = signal(false);
  protected readonly mail = signal<MailStatus | null>(null);
  protected readonly resumes = signal<ResumeSummary[]>([]);
  protected readonly resumeId = signal('');
  protected readonly subject = signal('Candidature spontanée — ' + this.data.targetJob);

  constructor() {
    this.api.mailStatus().subscribe({ next: s => this.mail.set(s), error: () => {} });
    this.api.resumes().subscribe({ next: list => {
      this.resumes.set(list.resumes);
      const best = list.resumes.find(r => r.target_job === this.data.targetJob) ?? list.resumes[0];
      if (best) this.resumeId.set(best.id);
    }, error: () => {} });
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

  /** From the connected mailbox (with the CV attached) when there is one, else the mail app; tracked either way. */
  protected send() {
    this.sending.set(true);
    const personalisedLetter = !!this.letter() && !this.letter()!.generic;
    if (this.mail()?.connected) {
      this.api.mailSend(this.data.row.company, this.data.targetJob, this.subject(), this.text(), this.resumeId(), personalisedLetter).subscribe({
        next: () => {
          this.snack.open('Envoyée depuis ta boîte. Tu suivras la réponse dans la Messagerie.', 'OK', { duration: 5000 });
          this.celebrate.once('first-application');
          this.ref.close(true);
        },
        error: e => { this.sending.set(false); this.snack.open(errorText(e), 'OK', { duration: 8000 }); },
      });
      return;
    }
    openMail(mailtoWith(this.data.row.company.email, this.data.targetJob, this.text()));
    const personalised = !!this.letter() && !this.letter()!.generic;
    this.api.addApplication(this.data.row, this.data.targetJob, this.text(), personalised).subscribe({
      next: () => {
        this.snack.open('Ajoutée à tes candidatures. Relance proposée dans 10 jours sans réponse.', 'OK', { duration: 5000 });
        this.celebrate.once('first-application');
        this.ref.close(true);
      },
      error: e => { this.sending.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }
}
