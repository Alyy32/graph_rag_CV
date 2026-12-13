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
import { CV_TABS, SectionTabs } from '../../shared/section-tabs';

/** The student's CVs: as many as they want (up to the limit), one per target or version. */
@Component({
  selector: 'app-resumes',
  imports: [SectionTabs, DatePipe, FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressBarModule, MatTooltipModule],
  template: `
<div class="page">
  <header class="page-head">
    <div>
      <span class="step-label">Étape 1 sur 4</span>
      <h1>Tes CV mis en forme</h1>
      <p>Autant de CV que tu veux (un par métier visé, par langue…), tous au format recommandé : une page,
        la mise en page est faite pour toi.</p>
    </div>
  </header>
  <app-section-tabs [tabs]="tabs" />

  @if (list(); as l) {
    <button class="talk" (click)="startTalking()" [disabled]="busy() || l.resumes.length >= l.max">
      <mat-icon>record_voice_over</mat-icon>
      <span><strong>Pas de CV ? Crée-le en parlant.</strong>
        <span class="small">Raconte ton parcours (au micro ou au clavier) : l'assistant écrit le CV et te pose les questions qui manquent.</span></span>
      <mat-icon class="go">arrow_forward</mat-icon>
    </button>
    <div class="actions">
      <button mat-flat-button (click)="create('blank')" [disabled]="busy() || l.resumes.length >= l.max">
        <mat-icon>note_add</mat-icon> Nouveau CV vide</button>
      <button mat-stroked-button (click)="create('sample')" [disabled]="busy() || l.resumes.length >= l.max">
        <mat-icon>auto_awesome</mat-icon> Partir de l'exemple</button>
      <span class="small muted">{{ l.resumes.length }} / {{ l.max }} CV</span>
    </div>

    <div class="panel import">
      <div class="panel-title"><mat-icon>merge</mat-icon> Assemble ton CV à partir de tout ce que tu as</div>
      <p class="small muted">Ajoute une ou plusieurs sources, puis crée le CV en un clic. Nemotron range tout
        dans le format recommandé et fusionne les doublons (le même stage vu sur LinkedIn et dans ton PDF
        n'apparaît qu'une fois). Il n'ajoute rien : chaque ligne qu'il écrit est comparée à sa source, et ce
        qui n'y figure pas est écarté — tu verras quoi.</p>

      <div class="source-grid">
        <div class="source" [class.on]="pdfs().length">
          <mat-icon>picture_as_pdf</mat-icon>
          <div class="what"><strong>CV en PDF</strong>
            <span class="small muted">Ton CV actuel, le CV téléchargé depuis Indeed (Profil → Télécharger le CV),
              Europass… 5 au plus.</span>
            @for (f of pdfs(); track $index; let i = $index) {
              <span class="chip">{{ f.name }} <mat-icon class="x" (click)="removePdf(i)">close</mat-icon></span>
            }
          </div>
          <button mat-stroked-button (click)="pdfInput.click()" [disabled]="importing() || pdfs().length >= 5">Ajouter</button>
          <input #pdfInput type="file" accept=".pdf,application/pdf" multiple hidden (change)="addPdfs($event)">
        </div>

        <div class="source" [class.on]="linkedin()">
          <mat-icon>work</mat-icon>
          <div class="what"><strong>LinkedIn</strong>
            <span class="small muted">Le plus simple : sur ton profil LinkedIn, clique sur <strong>Plus</strong> →
              <strong>Enregistrer au format PDF</strong>, puis ajoute ce PDF ici (immédiat). L'archive ZIP de tes
              données marche aussi. Ton profil n'est jamais lu en ligne.</span>
            <mat-form-field subscriptSizing="dynamic" class="li-field">
              <mat-label>Adresse de ton profil (facultatif)</mat-label>
              <input matInput [(ngModel)]="linkedinUrl" placeholder="https://www.linkedin.com/in/ton-profil" [disabled]="importing()">
            </mat-form-field>
            @if (linkedinProfile(); as url) {
              <span class="small">
                <a mat-button [href]="url" target="_blank" rel="noopener"><mat-icon>open_in_new</mat-icon> Ouvrir mon profil</a>
                puis <strong>Plus → Enregistrer au format PDF</strong>, et ajoute le PDF avec le bouton à droite.
                Le lien sera mis dans ton CV.</span>
            }
            @if (linkedin(); as f) {
              <span class="chip">{{ f.name }} <mat-icon class="x" (click)="linkedin.set(null)">close</mat-icon></span>
            }
          </div>
          <button mat-stroked-button (click)="zipInput.click()" [disabled]="importing()">{{ linkedin() ? 'Changer' : 'Ajouter' }}</button>
          <input #zipInput type="file" accept=".pdf,application/pdf,.zip,application/zip" hidden (change)="setLinkedin($event)">
        </div>

        <div class="source" [class.on]="github.trim()">
          <mat-icon>code</mat-icon>
          <div class="what"><strong>GitHub</strong>
            <span class="small muted">Tes dépôts publics deviennent des projets, leurs langages des compétences.</span>
          </div>
          <mat-form-field subscriptSizing="dynamic" class="gh-field">
            <mat-label>Nom GitHub</mat-label>
            <input matInput [(ngModel)]="github" placeholder="ton-pseudo" [disabled]="importing()">
          </mat-form-field>
        </div>

        <div class="source wide" [class.on]="text.trim()">
          <mat-icon>edit_note</mat-icon>
          <div class="what"><strong>Autre chose</strong>
            <span class="small muted">Colle ce que tu veux : une expérience, un projet, une certification,
              un ancien CV en texte…</span>
            @if (profile.hasCv() && !text.trim()) {
              <button mat-button class="use-profile" (click)="text = profile.cvText()">
                <mat-icon>person</mat-icon> Reprendre mon CV analysé</button>
            }
          </div>
          <mat-form-field subscriptSizing="dynamic" class="text-field">
            <mat-label>Texte libre</mat-label>
            <textarea matInput rows="3" [(ngModel)]="text" [disabled]="importing()"></textarea>
          </mat-form-field>
        </div>
      </div>

      <div class="go">
        <span class="small muted">{{ count() }} source(s)</span>
        <button mat-flat-button (click)="assemble()" [disabled]="importing() || full() || !count()">
          <mat-icon>auto_awesome</mat-icon> Créer mon CV</button>
      </div>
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
.talk { width: 100%; display: flex; align-items: center; gap: 16px; padding: 18px 20px; margin-bottom: var(--gap);
  border: 0; border-radius: var(--radius); cursor: pointer; text-align: left; color: var(--mat-sys-on-primary-container);
  background: var(--mat-sys-primary-container); font: inherit; }
.talk:hover { box-shadow: var(--mat-sys-level2); }
.talk > mat-icon { font-size: 32px; width: 32px; height: 32px; }
.talk span { display: flex; flex-direction: column; gap: 2px; flex: 1; }
.talk strong { font: var(--mat-sys-title-medium); }
.talk .go { font-size: 24px; width: 24px; height: 24px; }

.actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: var(--gap); }
.card { display: flex; flex-direction: column; gap: 8px; }
.open { display: flex; gap: 12px; align-items: flex-start; color: inherit; text-decoration: none; }
.open mat-icon { color: var(--mat-sys-primary); margin-top: 2px; }
.title { font: var(--mat-sys-title-medium); }
.row { display: flex; flex-wrap: wrap; gap: 2px; margin-left: -8px; }
.danger { color: var(--bad); }
.import { margin-bottom: var(--gap); }
.import .panel-title { display: flex; align-items: center; gap: 8px; }
.source-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 10px; margin: 12px 0; }
.source { display: flex; gap: 12px; align-items: flex-start; padding: 12px; border-radius: 12px;
  border: 1px dashed var(--mat-sys-outline-variant); }
.source.on { border-style: solid; border-color: var(--mat-sys-primary); background: var(--mat-sys-surface-container-low); }
.source.wide { grid-column: 1 / -1; }
.source > mat-icon { color: var(--mat-sys-primary); margin-top: 2px; }
.what { flex: 1; display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.what .chip { align-self: flex-start; }
.li-field { width: 100%; max-width: 360px; margin-top: 6px; }
.x { font-size: 16px; width: 16px; height: 16px; cursor: pointer; }
.gh-field { width: 170px; }
.text-field { flex: 1.4; }
.use-profile { align-self: flex-start; margin-left: -8px; }
.go { display: flex; justify-content: flex-end; align-items: center; gap: 12px; }
`,
})
export class ResumesPage {
  protected readonly tabs = CV_TABS;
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

  /** A CV with only what the account knows (name, e-mail, LinkedIn photo), opened on the conversation. */
  protected startTalking() {
    this.busy.set(true);
    this.api.createResume('talk', 'Mon CV').subscribe({
      next: r => { this.busy.set(false); this.router.navigate(['/cv', r.id], { state: { talk: true } }); },
      error: e => { this.busy.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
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
  protected readonly pdfs = signal<File[]>([]);
  protected readonly linkedin = signal<File | null>(null);
  protected text = '';
  protected linkedinUrl = '';
  /** The student's own profile address, cleaned: opened in their browser, put in the CV. */
  protected linkedinProfile() {
    const found = this.linkedinUrl.trim().match(/linkedin\.com\/in\/([A-Za-z0-9%_-]+)/);
    return found ? `https://www.linkedin.com/in/${found[1]}` : '';
  }
  protected count() {
    return this.pdfs().length + (this.linkedin() ? 1 : 0) + (this.github.trim() ? 1 : 0) + (this.text.trim() ? 1 : 0);
  }

  protected addPdfs(event: Event) {
    const input = event.target as HTMLInputElement;
    const files = Array.from(input.files ?? []).filter(f => f.name.toLowerCase().endsWith('.pdf'));
    input.value = '';
    this.pdfs.update(list => [...list, ...files].slice(0, 5));
  }
  protected removePdf(i: number) { this.pdfs.update(list => list.filter((_, j) => j !== i)); }

  protected setLinkedin(event: Event) {
    const input = event.target as HTMLInputElement;
    this.linkedin.set(input.files?.[0] ?? null);
    input.value = '';
  }

  /** Every source at once, merged into one new CV. */
  protected assemble() {
    const names = [...this.pdfs().map(f => f.name.replace(/\.pdf$/i, '')), this.linkedin() ? 'LinkedIn' : '',
                   this.github.trim() ? 'GitHub' : ''].filter(Boolean);
    const title = names.length ? `CV (${names.join(' + ')})` : 'CV importé';
    this.run(this.api.importResumeMix(this.pdfs(), this.linkedin(), this.github.trim(), this.text), title);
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
        const url = this.linkedinProfile();
        const links = result.data.header.links;
        if (url && !links.some(l => l.url.includes('linkedin.com')) && links.length < 4) {
          links.push({ label: 'LinkedIn', url });
        }
        this.api.createResume('blank', title, null, result.data).subscribe({
          next: created => {
            this.importing.set(false);
            this.router.navigate(['/cv', created.id], { state: { dropped: result.dropped, source: result.source,
              problems: result.problems ?? [] } });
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
