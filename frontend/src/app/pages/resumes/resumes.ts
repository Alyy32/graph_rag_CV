import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';

import { Observable } from 'rxjs';

import { Api, errorText } from '../../core/api';
import { Job, ResumeImport, ResumeList } from '../../core/models';
import { Profile } from '../../core/profile';

/** The student's CVs: as many as they want (up to the limit), one per target or version. */
@Component({
  selector: 'app-resumes',
  imports: [DatePipe, FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressBarModule, MatTooltipModule],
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

    <div class="panel import">
      <div class="panel-title">Créer un CV à partir de ce que tu as déjà</div>
      <p class="small muted">Nemotron range ton contenu dans le format recommandé, sans rien ajouter :
        chaque ligne qu'il écrit est comparée à ta source, et ce qui n'y figure pas est écarté
        (tu verras quoi).</p>
      <div class="sources">
        <button mat-stroked-button (click)="pdfInput.click()" [disabled]="importing() || full()">
          <mat-icon>picture_as_pdf</mat-icon> Mon CV actuel (PDF)</button>
        <input #pdfInput type="file" accept=".pdf,application/pdf" hidden (change)="fromPdf($event)">
        @if (profile.hasCv()) {
          <button mat-stroked-button (click)="fromText(profile.cvText(), 'CV importé')" [disabled]="importing() || full()">
            <mat-icon>person</mat-icon> Le CV de Mon profil</button>
        }
        <button mat-stroked-button (click)="zipInput.click()" [disabled]="importing() || full()"
                matTooltip="LinkedIn → Préférences → Confidentialité des données → Obtenir une copie de vos données">
          <mat-icon>work</mat-icon> Export LinkedIn (.zip)</button>
        <input #zipInput type="file" accept=".zip,application/zip" hidden (change)="fromLinkedin($event)">
        <span class="github">
          <mat-form-field subscriptSizing="dynamic" class="gh-field">
            <mat-label>Nom GitHub</mat-label>
            <input matInput [(ngModel)]="github" (keyup.enter)="fromGithub()" placeholder="ton-pseudo">
          </mat-form-field>
          <button mat-stroked-button (click)="fromGithub()" [disabled]="importing() || full() || !github.trim()">
            <mat-icon>code</mat-icon> Depuis GitHub</button>
        </span>
      </div>
      <p class="small muted hint">LinkedIn : télécharge toi-même l'export de tes données (Préférences →
        Confidentialité des données → Obtenir une copie de vos données). La plateforme ne lit jamais ton profil
        en ligne. GitHub : seuls tes dépôts publics sont lus.</p>
      @if (importing()) {
        <mat-progress-bar mode="indeterminate" />
        <p class="small">{{ step() || 'Import en cours' }}…</p>
      }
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
.import { margin-bottom: var(--gap); }
.sources { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 8px 0; }
.github { display: inline-flex; gap: 8px; align-items: center; }
.gh-field { width: 170px; }
.hint { margin: 4px 0 0; }
`,
})
export class ResumesPage {
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  private router = inject(Router);
  protected readonly list = signal<ResumeList | null>(null);
  protected readonly busy = signal(false);
  protected readonly confirm = signal<string | null>(null);
  protected readonly profile = inject(Profile);
  protected readonly importing = signal(false);
  protected readonly step = signal('');
  protected readonly full = computed(() => { const l = this.list(); return !!l && l.resumes.length >= l.max; });
  protected github = '';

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

  // ------------------------------------------------------------ imports
  protected fromPdf(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.importing.set(true);
    this.step.set('Lecture du PDF');
    this.api.readPdf(file).subscribe({
      next: r => {
        if (!r.text.trim()) {
          this.importing.set(false);
          this.snack.open('Aucun texte lisible dans ce PDF (scanné ?). Colle son texte dans Mon profil.', 'OK', { duration: 6000 });
          return;
        }
        this.fromText(r.text, file.name.replace(/\.pdf$/i, ''));
      },
      error: e => { this.importing.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected fromText(text: string, title: string) {
    this.run(this.api.importResumeText(text), title);
  }

  protected fromLinkedin(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.run(this.api.importResumeLinkedin(file), 'CV depuis LinkedIn');
  }

  protected fromGithub() {
    const name = this.github.trim();
    if (name) this.run(this.api.importResumeGithub(name), `CV avec mes projets GitHub`);
  }

  /** Follow the import, then save it as a new CV and open it with what was left out. */
  private run(job: Observable<Job<ResumeImport>>, title: string) {
    this.importing.set(true);
    job.subscribe({
      next: state => {
        if (state.progress?.step) this.step.set(state.progress.step);
        if (state.status === 'error') {
          this.importing.set(false);
          this.snack.open(state.error || 'Import impossible.', 'OK', { duration: 8000 });
        }
        const result = state.result;
        if (state.status !== 'done' || !result) return;
        this.api.createResume('blank', title, null, result.data).subscribe({
          next: created => {
            this.importing.set(false);
            this.router.navigate(['/cv', created.id], { state: { dropped: result.dropped, source: result.source } });
          },
          error: e => { this.importing.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
        });
      },
      error: e => { this.importing.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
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
