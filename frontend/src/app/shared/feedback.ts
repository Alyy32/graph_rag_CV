import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';

import { Api } from '../core/api';

/** 👍 / 👎 and a comment. Only the context given here is sent -- never the CV. */
@Component({
  selector: 'app-feedback',
  imports: [FormsModule, MatButtonModule, MatIconModule, MatInputModule],
  template: `
    <div class="feedback">
      @if (sent()) {
        <span class="muted"><mat-icon>favorite</mat-icon> Merci, ton avis est enregistré.</span>
      } @else {
        <span class="question">{{ question() }}</span>
        <button mat-stroked-button (click)="send(true)"><mat-icon>thumb_up</mat-icon> Utile</button>
        <button mat-stroked-button (click)="send(false)"><mat-icon>thumb_down</mat-icon> Pas utile</button>
        <input class="comment" placeholder="Un commentaire ? (facultatif)" [ngModel]="comment()"
               (ngModelChange)="comment.set($event)" maxlength="500">
      }
    </div>`,
  styles: [`
    .feedback { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 14px 16px;
      border-radius: var(--radius); background: var(--mat-sys-surface-container-low); margin-top: 24px; }
    .question { font: var(--mat-sys-label-large); margin-right: 4px; }
    .comment { flex: 1; min-width: 200px; padding: 9px 12px; border-radius: 10px; font: inherit; color: inherit;
      border: 1px solid var(--mat-sys-outline-variant); background: var(--mat-sys-surface); }
    mat-icon { vertical-align: middle; }`],
})
export class Feedback {
  private api = inject(Api);
  readonly tab = input.required<'conseiller' | 'entreprises' | 'competences'>();
  readonly question = input('Cette page t’a-t-elle aidé ?');
  readonly context = input<Record<string, unknown>>({});
  protected readonly sent = signal(false);
  protected readonly comment = signal('');

  protected send(useful: boolean) {
    this.api.feedback(this.tab(), useful, this.comment(), this.context()).subscribe({
      next: () => this.sent.set(true), error: () => this.sent.set(true),
    });
  }
}
