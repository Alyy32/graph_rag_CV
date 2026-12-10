import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';

import { Api, errorText } from '../../core/api';
import { Catalogue, CatalogueRow, CompanyRow, Freshness } from '../../core/models';
import { Profile } from '../../core/profile';
import { Feedback } from '../../shared/feedback';
import { TargetJob } from '../../shared/target-job';
import { LetterDialog } from './letter-dialog';

const KINDS: Record<string, string> = {
  recrutement: 'Adresse de recrutement', nominative: 'Contact recrutement', generale: 'Adresse générale',
};

@Component({
  selector: 'app-companies',
  imports: [FormsModule, RouterLink, MatButtonModule, MatDialogModule, MatFormFieldModule, MatIconModule,
    MatInputModule, MatProgressBarModule, MatSelectModule, MatTooltipModule, Feedback, TargetJob],
  templateUrl: './companies.html',
  styleUrl: './companies.scss',
})
export class CompaniesPage {
  protected readonly profile = inject(Profile);
  private api = inject(Api);
  private dialog = inject(MatDialog);
  private snack = inject(MatSnackBar);

  protected readonly searching = signal(false);
  protected readonly step = signal('');
  protected readonly found = signal(0);
  protected readonly tried = signal(0);
  protected readonly seconds = signal(0);
  protected readonly error = signal('');
  protected readonly applied = signal<Set<string>>(new Set());
  private running?: Subscription;

  /** The batch on screen: the final one, or what the graph held while collecting. */
  protected readonly rows = computed<CompanyRow[]>(() =>
    this.searching() || !this.profile.batch() ? this.profile.ready_companies() : this.profile.batch()!.companies);

  // ------------------------------------------------- country, added companies
  protected readonly countries = signal<{ code: string; name: string }[]>([]);
  /** Abroad, the country code travels in the département field ("DE", "TN"…). */
  protected readonly country = computed(() => {
    const value = (this.profile.departement() || '').toUpperCase();
    return this.countries().some(c => c.code === value) ? value : 'FR';
  });
  protected setCountry(code: string) { this.profile.departement.set(code === 'FR' ? '' : code); }
  protected countryName(code?: string) { return this.countries().find(c => c.code === code)?.name ?? code ?? ''; }

  // ------------------------------------------------- freshness, bounced addresses
  protected readonly freshness = signal<Freshness | null>(null);
  protected readonly reported = signal<Set<string>>(new Set());
  protected day(value?: string | null) {
    return value ? new Date(value).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' }) : '—';
  }
  protected reportInvalid(siren: string) {
    this.reported.update(s => new Set(s).add(siren));
    this.api.reportInvalidAddress(siren).subscribe({
      next: job => {
        if (job.status === 'done') {
          this.snack.open('Merci : l’entreprise a été revérifiée sur son site.', 'OK', { duration: 5000 });
          this.api.companyFreshness().subscribe({ next: f => this.freshness.set(f), error: () => undefined });
        }
        if (job.status === 'error') this.snack.open(job.error ?? 'Vérification impossible.', 'OK', { duration: 6000 });
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  // ------------------------------------------------- full list (catalogue)
  protected readonly catalogue = signal<Catalogue | null>(null);
  protected readonly catLoading = signal(false);
  protected readonly catError = signal('');
  protected readonly catLevel = signal<0 | 1 | 2 | 3>(0);
  protected readonly levelFilters: { value: 0 | 1 | 2 | 3; label: string }[] = [
    { value: 0, label: 'Toutes' }, { value: 1, label: 'Par e-mail' }, { value: 2, label: 'Sur leur site' },
    { value: 3, label: 'Du registre' }];
  protected readonly catRows = computed<CatalogueRow[]>(() =>
    (this.catalogue()?.companies ?? []).filter(r => !this.catLevel() || r.level === this.catLevel()));
  protected levelName(level: number) {
    return { 1: 'Par e-mail', 2: 'Sur leur site', 3: 'Du registre' }[level as 1 | 2 | 3];
  }
  protected bandNames(c: Catalogue) { return Object.keys(c.bands).filter(b => c.bands[b]); }
  protected loadCatalogue(page: number) {
    const target = this.profile.targetJob().trim();
    if (!target) { this.snack.open('Indique ton métier visé.', 'OK', { duration: 4000 }); return; }
    this.catLoading.set(true);
    this.catError.set('');
    this.api.companyCatalogue(target, this.profile.targetUri(), this.profile.departement(), Math.max(1, page)).subscribe({
      next: c => { this.catLoading.set(false); this.catalogue.set(c); },
      error: e => { this.catLoading.set(false); this.catError.set(errorText(e)); },
    });
  }

  protected readonly addOpen = signal(false);
  protected readonly adding = signal(false);
  protected readonly addResult = signal<{ ok: boolean; text: string } | null>(null);
  protected addSite = '';
  protected addName = '';
  protected addCompany() {
    this.adding.set(true);
    this.addResult.set(null);
    this.api.addCompany(this.addSite.trim(), this.addName.trim(), this.country(), this.profile.targetJob().trim(),
      this.profile.targetUri()).subscribe({
      next: job => {
        if (job.status === 'error') {
          this.adding.set(false);
          this.addResult.set({ ok: false, text: job.error ?? 'Ajout impossible.' });
        }
        if (job.status !== 'done' || !job.result) return;
        this.adding.set(false);
        const c = job.result.company;
        this.addResult.set({ ok: true, text: `${c.display_name} ajoutée : ${c.email} (publiée sur ${c.source_page}). `
          + 'Elle apparaîtra dans les recherches de son secteur.' });
        this.addSite = ''; this.addName = '';
      },
      error: e => { this.adding.set(false); this.addResult.set({ ok: false, text: errorText(e) }); },
    });
  }

  constructor() {
    this.loadApplied();
    this.api.companyCountries().subscribe({ next: list => this.countries.set(list), error: () => undefined });
    this.api.companyFreshness().subscribe({ next: f => this.freshness.set(f), error: () => undefined });
  }

  protected kind(k: string) { return KINDS[k] ?? 'Adresse'; }

  protected search() {
    const target = this.profile.targetJob().trim();
    if (!target) { this.snack.open('Indique ton métier visé.', 'OK', { duration: 4000 }); return; }
    this.running?.unsubscribe();
    this.searching.set(true);
    this.error.set('');
    this.found.set(0); this.tried.set(0); this.seconds.set(0);
    this.profile.ready_companies.set([]);
    if (!this.profile.targetUri()) {
      this.snack.open('Précise ton métier visé : il ne correspond encore à aucun métier.', 'OK', { duration: 5000 });
      return;
    }
    this.running = this.api.searchCompanies(target, this.profile.departement(), this.profile.cvText(),
      this.profile.targetUri()).subscribe({
      next: job => {
        this.step.set(job.progress.step ?? '');
        this.found.set(job.progress.found ?? 0);
        this.tried.set(job.progress.tried ?? 0);
        this.seconds.set(Math.round(job.seconds));
        if (job.partial) this.profile.ready_companies.set(job.partial.ready);
        if (job.status === 'done' && job.result) this.profile.batch.set(job.result);
        if (job.status === 'error') this.error.set(job.error ?? 'échec');
        if (job.status !== 'running') this.searching.set(false);
      },
      error: e => { this.searching.set(false); this.error.set(errorText(e)); },
    });
  }

  protected reset() {
    this.api.resetCompanies().subscribe(() =>
      this.snack.open('Historique effacé : les prochaines recherches peuvent reproposer les mêmes entreprises.', 'OK', { duration: 5000 }));
  }

  protected write(row: CompanyRow) {
    if (!this.profile.hasCv()) {
      this.snack.open('La lettre s’écrit à partir de ton CV : importe-le dans Mon profil.', 'OK', { duration: 5000 });
      return;
    }
    this.dialog.open(LetterDialog, {
      data: { row, targetJob: this.profile.targetJob().trim(), cvText: this.profile.cvText() },
      width: '820px', maxWidth: '96vw', autoFocus: false,
    }).afterClosed().subscribe(sent => { if (sent) this.loadApplied(); });
  }

  /** For an application sent with the card's standard letter. */
  protected markSent(row: CompanyRow) {
    this.api.addApplication(row, this.profile.targetJob().trim() || 'stage').subscribe({
      next: () => { this.loadApplied(); this.snack.open('Ajoutée à tes candidatures.', 'OK', { duration: 3500 }); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  private loadApplied() {
    this.api.applications().subscribe({
      next: view => this.applied.set(new Set(view.items.map(i => i.siren))),
      error: () => undefined,
    });
  }
}
