import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';

import { Api, errorText } from '../../core/api';
import { ResumeList } from '../../core/models';

/** The student's CVs: as many as they want (up to the limit), one per target or version. */
@Component({
  selector: 'app-resumes',
  imports: [DatePipe, RouterLink, MatButtonModule, MatIconModule, MatTooltipModule],
  template: `
<div class="page">
  <header class="page-head">
    <div>
      <h1>Mes CV</h1>
      <p>Crée autant de CV que tu veux : un par métier visé, par langue ou par entreprise. Tous suivent
        le <strong>format recommandé</strong> de la plateforme (une page, sections fixes) ; tu remplis le
        contenu, la mise en page est faite pour toi.</p>
    </div>
  </header>

  @if (list(); as l) {
    <div class="actions">
      <button mat-flat-button (click)="create('blank')" [disabled]="busy() || l.resumes.length >= l.max">
        <mat-icon>note_add</mat-icon> Nouveau CV vide</button>
      <button mat-stroked-button (click)="create('sample')" [disabled]="busy() || l.resumes.length >= l.max">
        <mat-icon>auto_awesome</mat-icon> Partir de l'exemple</button>
      <span class="small muted">{{ l.resumes.length }} / {{ l.max }} CV</span>
    </div>

    @if (!l.resumes.length) {
      <div class="panel empty">
        <mat-icon>description</mat-icon>
        <p>Aucun CV pour l'instant. Pars de l'exemple pour voir le format, ou d'un CV vide.</p>
      </div>
    } @else {
      <div class="grid grid-3">
        @for (r of l.resumes; track r.id) {
          <div class="panel card">
            <a class="open" [routerLink]="['/cv', r.id]">
              <mat-icon>description</mat-icon>
              <div>
                <div class="title">{{ r.title }}</div>
                @if (r.target_job) { <div class="small muted">Visé : {{ r.target_job }}</div> }
                <div class="small muted">Modifié le {{ r.updated_at | date:'d MMM y, HH:mm' }}</div>
              </div>
            </a>
            <div class="row">
              <a mat-button [routerLink]="['/cv', r.id]"><mat-icon>edit</mat-icon> Modifier</a>
              <button mat-button (click)="create('copy', r.id)" [disabled]="busy() || l.resumes.length >= l.max"
                      matTooltip="Une copie à adapter pour un autre métier ou une autre entreprise">
                <mat-icon>content_copy</mat-icon> Dupliquer</button>
              <button mat-button class="danger" (click)="remove(r.id)">
                <mat-icon>delete</mat-icon> {{ confirm() === r.id ? 'Confirmer' : 'Supprimer' }}</button>
            </div>
          </div>
        }
      </div>
    }
  }
</div>`,
  styles: `
.actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: var(--gap); }
.card { display: flex; flex-direction: column; gap: 8px; }
.open { display: flex; gap: 12px; align-items: flex-start; color: inherit; text-decoration: none; }
.open mat-icon { color: var(--mat-sys-primary); margin-top: 2px; }
.title { font: var(--mat-sys-title-medium); }
.row { display: flex; flex-wrap: wrap; gap: 2px; margin-left: -8px; }
.danger { color: var(--bad); }
`,
})
export class ResumesPage {
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  private router = inject(Router);
  protected readonly list = signal<ResumeList | null>(null);
  protected readonly busy = signal(false);
  protected readonly confirm = signal<string | null>(null);

  constructor() { this.load(); }

  private load() {
    this.api.resumes().subscribe({
      next: l => this.list.set(l),
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected create(start: 'blank' | 'sample' | 'copy', copyOf: string | null = null) {
    this.busy.set(true);
    this.api.createResume(start, start === 'sample' ? 'CV exemple' : '', copyOf).subscribe({
      next: r => { this.busy.set(false); this.router.navigate(['/cv', r.id]); },
      error: e => { this.busy.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected remove(id: string) {
    if (this.confirm() !== id) { this.confirm.set(id); return; }
    this.api.deleteResume(id).subscribe({
      next: () => { this.confirm.set(null); this.load(); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }
}
