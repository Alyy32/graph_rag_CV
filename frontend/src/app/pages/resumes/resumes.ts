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
      <p class="small muted">Ajoute une ou plusieurs sources, puis crée le CV en un clic. La plateforme range tout
        dans le format recommandé et fusionne les doublons (le même stage vu dans deux sources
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

    <section class="panel list">
      <div class="list-head">
        <h2><mat-icon>folder_open</mat-icon> Liste de mes CV</h2>
        <span class="small muted">{{ l.resumes.length }} / {{ l.max }}</span>
      </div>
      @if (!l.resumes.length) {
        <div class="empty">
          <svg class="astronaut" viewBox="60 30 100 150" role="img" aria-label="Un petit astronaute triste">
            <g class="float">
              <rect class="suit dark" x="74" y="88" width="64" height="56" rx="14" />
              <rect class="suit" x="80" y="96" width="56" height="58" rx="18" />
              <rect class="panel-chest" x="96" y="112" width="24" height="14" rx="3" />
              <circle class="light" cx="102" cy="119" r="2.2" /><circle class="light off" cx="110" cy="119" r="2.2" />
              <path class="suit" d="M82 108 q-18 10 -16 30 q2 8 10 4 q2 -16 12 -22z" />
              <path class="suit" d="M134 108 q16 6 18 22 q0 8 -8 6 q-2 -12 -14 -16z" />
              <rect class="suit" x="88" y="148" width="16" height="26" rx="7" transform="rotate(8 96 160)" />
              <rect class="suit" x="112" y="148" width="16" height="26" rx="7" transform="rotate(-6 120 160)" />
              <circle class="suit" cx="108" cy="70" r="34" />
              <ellipse class="visor" cx="108" cy="72" rx="24" ry="20" />
              <path class="glint" d="M94 62 q6 -8 16 -8" />
              <circle class="eye" cx="99" cy="72" r="2.6" /><circle class="eye" cx="117" cy="72" r="2.6" />
              <path class="brow" d="M93 66 l8 -4 M123 66 l-8 -4" />
              <path class="mouth" d="M100 86 q8 -6 16 0" />
              <path class="tear" d="M99 77 q-2 4 0 6 q2 -2 0 -6z" />
            </g>
          </svg>
          <div class="bubble">
            <strong>Rien ici pour l'instant…</strong>
            <span>Aucun CV dans ta liste. Pars de l'exemple ou d'un CV vide.</span>
            <div class="row">
              <button mat-flat-button (click)="create('sample')" [disabled]="busy()"><mat-icon>auto_awesome</mat-icon> L'exemple</button>
              <button mat-stroked-button (click)="create('blank')" [disabled]="busy()"><mat-icon>add</mat-icon> CV vide</button>
            </div>
          </div>
        </div>
      } @else {
        <ul class="rows">
          @for (r of l.resumes; track r.id) {
            <li>
              <a class="open" [routerLink]="['/cv', r.id]">
                <mat-icon>description</mat-icon>
                <span class="text">
                  <span class="title">{{ r.title }}</span>
                  <span class="small muted">@if (r.target_job) { {{ r.target_job }} · }modifié le {{ r.updated_at | date:'d MMM y, HH:mm' }}</span>
                </span>
              </a>
              <span class="icons">
                <a mat-icon-button [routerLink]="['/cv', r.id]" matTooltip="Modifier" aria-label="Modifier ce CV"><mat-icon>edit</mat-icon></a>
                <button mat-icon-button (click)="create('copy', r.id)" [disabled]="busy() || l.resumes.length >= l.max"
                        matTooltip="Dupliquer (à adapter pour un autre métier)" aria-label="Dupliquer ce CV"><mat-icon>content_copy</mat-icon></button>
                @if (confirm() === r.id) {
                  <button mat-stroked-button class="danger sure" (click)="remove(r.id)"><mat-icon>delete_forever</mat-icon> Supprimer ?</button>
                  <button mat-icon-button (click)="confirm.set(null)" matTooltip="Annuler" aria-label="Annuler"><mat-icon>close</mat-icon></button>
                } @else {
                  <button mat-icon-button class="danger" (click)="remove(r.id)" matTooltip="Supprimer ce CV"
                          aria-label="Supprimer ce CV"><mat-icon>delete</mat-icon></button>
                }
              </span>
            </li>
          }
        </ul>
      }
    </section>
  }
</div>`,
  styles: `
/* the list of CVs, one per row; empty: a small sad astronaut */
.list { padding: 16px 18px; }
.list-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.list-head h2 { display: flex; align-items: center; gap: 8px; margin: 0; font-family: var(--display); font-size: 17px; }
.list-head mat-icon { color: var(--signal); }
.rows { list-style: none; margin: 0; padding: 0; }
.rows li { display: flex; align-items: center; gap: 8px; padding: 8px 6px; border-top: 1px solid var(--rule); }
.rows li:first-child { border-top: 0; }
.rows li:hover { background: color-mix(in srgb, var(--signal) 6%, transparent); border-radius: 8px; }
.open { flex: 1; min-width: 0; display: flex; align-items: center; gap: 12px; color: inherit; text-decoration: none; }
.open > mat-icon { color: var(--signal); flex: none; }
.text { display: flex; flex-direction: column; min-width: 0; }
.title { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.icons { display: flex; align-items: center; gap: 2px; flex: none; }
.danger { color: var(--bad); }
.sure { border-color: color-mix(in srgb, var(--bad) 45%, transparent) !important; }
.empty { display: flex; align-items: center; gap: 14px; padding: 6px 4px; }
.astronaut { width: 64px; height: 96px; flex: none; overflow: visible; }
.astronaut .float { animation: drift 5s ease-in-out infinite; transform-origin: 108px 110px; }
@keyframes drift { 0%, 100% { transform: translateY(0) rotate(-6deg); } 50% { transform: translateY(-6px) rotate(5deg); } }
.astronaut .suit { fill: #f3e9d6; stroke: var(--ink); stroke-width: 3; }
.astronaut .suit.dark { fill: #d9cbb2; }
.astronaut .panel-chest { fill: var(--ink); }
.astronaut .light { fill: var(--signal); }
.astronaut .light.off { fill: #5d6577; }
.astronaut .visor { fill: #1c2333; stroke: var(--ink); stroke-width: 3; }
.astronaut .glint { fill: none; stroke: #fff; stroke-opacity: .55; stroke-width: 3; stroke-linecap: round; }
.astronaut .eye { fill: #f3e9d6; }
.astronaut .brow, .astronaut .mouth { fill: none; stroke: #f3e9d6; stroke-width: 2.6; stroke-linecap: round; }
.astronaut .tear { fill: #7cc4ff; animation: tear 3s ease-in infinite; }
@keyframes tear { 0%, 40% { opacity: 0; transform: translateY(0); } 60% { opacity: 1; } 100% { opacity: 0; transform: translateY(6px); } }
.bubble { position: relative; display: flex; flex-direction: column; gap: 4px; padding: 12px 14px; border-radius: 12px;
  background: var(--card-bg); border: 1px solid var(--rule); box-shadow: 3px 3px 0 color-mix(in srgb, var(--signal) 30%, transparent); }
.bubble::before { content: ''; position: absolute; left: -8px; top: 22px; width: 14px; height: 14px; background: var(--card-bg);
  border-left: 1px solid var(--rule); border-bottom: 1px solid var(--rule); transform: rotate(45deg); }
.bubble strong { font-family: var(--display); font-size: 15px; }
.bubble span { color: var(--ink-soft); font-size: 13.5px; }
.bubble .row { display: flex; gap: 8px; margin-top: 6px; flex-wrap: wrap; }
@media (prefers-reduced-motion: reduce) { .astronaut .float, .astronaut .tear { animation: none; } }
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
.source-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 10px; margin: 12px 0; }
.source { display: flex; gap: 12px; align-items: flex-start; padding: 12px; border-radius: 12px;
  border: 1px dashed var(--mat-sys-outline-variant); }
.source.on { border-style: solid; border-color: var(--mat-sys-primary); background: var(--mat-sys-surface-container-low); }
.source.wide { grid-column: 1 / -1; }
.source > mat-icon { color: var(--mat-sys-primary); margin-top: 2px; }
.what { flex: 1; display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.what .chip { align-self: flex-start; }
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

  /** A CV with only what the account knows (name, e-mail), opened on the conversation. */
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
  protected text = '';
  protected count() {
    return this.pdfs().length + (this.github.trim() ? 1 : 0) + (this.text.trim() ? 1 : 0);
  }

  protected addPdfs(event: Event) {
    const input = event.target as HTMLInputElement;
    const files = Array.from(input.files ?? []).filter(f => f.name.toLowerCase().endsWith('.pdf'));
    input.value = '';
    this.pdfs.update(list => [...list, ...files].slice(0, 5));
  }
  protected removePdf(i: number) { this.pdfs.update(list => list.filter((_, j) => j !== i)); }


  /** Every source at once, merged into one new CV. */
  protected assemble() {
    const names = [...this.pdfs().map(f => f.name.replace(/\.pdf$/i, '')),
                   this.github.trim() ? 'GitHub' : ''].filter(Boolean);
    const title = names.length ? `CV (${names.join(' + ')})` : 'CV importé';
    this.run(this.api.importResumeMix(this.pdfs(), this.github.trim(), this.text), title);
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
