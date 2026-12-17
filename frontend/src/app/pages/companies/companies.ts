import { intlLocale } from '../../core/i18n';
import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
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
import { Celebrate } from '../../core/celebrate';
import { Profile } from '../../core/profile';
import { Scout } from '../../core/scout';
import { Feedback } from '../../shared/feedback';
import { TargetJob } from '../../shared/target-job';
import { CompanyMap } from './company-map';
import { LetterDialog } from './letter-dialog';

const KINDS: Record<string, string> = {
  recrutement: 'adresse de recrutement', nominative: 'contact recrutement', generale: 'adresse générale',
};
const LEVELS: Record<number, string> = { 1: 'Par e-mail', 2: 'Sur leur site', 3: 'Du registre' };

/**
 * One list of every company in the student's field (our SIRENE base + what the
 * graph verified), nearest first. A row opens its details and every action:
 * the letter, the standard e-mail, "j'ai postulé", a bounced address.
 */
@Component({
  selector: 'app-companies',
  imports: [FormsModule, RouterLink, MatButtonModule, MatDialogModule, MatFormFieldModule, MatIconModule,
    MatInputModule, MatProgressBarModule, MatSelectModule, MatTooltipModule, Feedback, TargetJob, NgTemplateOutlet,
    CompanyMap],
  templateUrl: './companies.html',
  styleUrl: './companies.scss',
})
export class CompaniesPage {
  protected readonly profile = inject(Profile);
  private scout = inject(Scout);
  private api = inject(Api);
  private dialog = inject(MatDialog);
  private snack = inject(MatSnackBar);
  private celebrate = inject(Celebrate);

  // ------------------------------------------------------------ the list
  protected readonly catalogue = signal<Catalogue | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal('');
  /** a search has started (or answered): the search bar leaves the middle of the screen for the top */
  protected readonly landed = computed(() => !!this.catalogue() || this.loading() || !!this.error());
  protected readonly level = signal<0 | 1 | 2 | 3>(0);
  protected readonly query = signal('');
  protected readonly open = signal<string | null>(null);
  protected readonly levelFilters: { value: 0 | 1 | 2 | 3; label: string }[] = [
    { value: 0, label: 'Toutes' }, { value: 1, label: 'Par e-mail' }, { value: 2, label: 'Sur leur site' }];
  /** Filters and search run on the server, over the whole list; the page shows what it returns. */
  protected readonly rows = computed<CatalogueRow[]>(() => this.catalogue()?.companies ?? []);
  private typing?: ReturnType<typeof setTimeout>;
  protected setLevel(value: 0 | 1 | 2 | 3) { this.level.set(this.level() === value ? 0 : value); this.load(1); }
  protected setQuery(text: string) {
    this.query.set(text);
    clearTimeout(this.typing);
    this.typing = setTimeout(() => this.load(1), 350);
  }
  protected levelName(level: number) { return LEVELS[level]; }
  protected kind(k: string) { return KINDS[k] ?? 'adresse'; }
  protected bandNames(c: Catalogue) { return Object.keys(c.bands).filter(b => c.bands[b]); }
  /** The list, or the same companies on a map (the page's 50 nearest, with the same filters). */
  protected readonly view = signal<'list' | 'map'>('list');
  protected readonly selectedRow = computed(() => this.rows().find(r => r.siren === this.open()) ?? null);
  protected toggle(siren: string) { this.open.set(this.open() === siren ? null : siren); }

  /** Only the latest request may fill the list: a slower, older answer (the job chosen, then the
   *  departement typed) used to arrive last and replace the right one. */
  private latest?: Subscription;
  protected load(page = 1) {
    const target = this.profile.targetJob().trim();
    if (!target) { this.snack.open('Indique ton métier visé.', 'OK', { duration: 4000 }); return; }
    this.latest?.unsubscribe();
    // found in the background while the student was on their CV: shown at once
    const early = page <= 1 && !this.level() && !this.query().trim()
      ? this.scout.ready(target, this.profile.targetUri(), this.profile.departement()) : null;
    if (early) { this.loading.set(false); this.error.set(''); this.catalogue.set(early); this.open.set(null); return; }
    this.loading.set(true);
    this.error.set('');
    this.latest = this.api.companyCatalogue(target, this.profile.targetUri(), this.profile.departement(),
      Math.max(1, page), 50, this.level(), this.query().trim()).subscribe({
      next: c => { this.loading.set(false); this.catalogue.set(c); this.open.set(null); },
      error: e => { this.loading.set(false); this.error.set(errorText(e)); },
    });
  }

  // ------------------------------------------------------------ place
  protected readonly countries = signal<{ code: string; name: string }[]>([]);
  /** Abroad, the country code travels in the département field ("DE", "TN"…). */
  protected readonly country = computed(() => {
    const value = (this.profile.departement() || '').toUpperCase();
    return this.countries().some(c => c.code === value) ? value : 'FR';
  });
  protected setCountry(code: string) { this.profile.departement.set(code === 'FR' ? '' : code); }

  // ------------------------------------------------------------ actions on a company
  protected readonly applied = signal<Set<string>>(new Set());
  protected readonly reported = signal<Set<string>>(new Set());

  /** The shape the letter dialog and the application tracker take. */
  private asCompanyRow(r: CatalogueRow): CompanyRow {
    return {
      company: {
        siren: r.siren, name: r.name, display_name: r.name, city: r.town, address: r.address,
        headcount: r.headcount, website: r.website, email: r.email, email_kind: r.email_kind,
        source_page: r.apply_page, naf: r.naf, departement: r.departement, official_page: r.official_page,
      },
      path: {
        occupation: r.occupation, occupation_fr: r.occupation, occupation_uri: this.profile.targetUri() ?? '',
        sector: r.naf, sector_label: r.naf_label || r.suggested_sector || '', naf: r.naf,
        shared_skills: [], skills_fr: [], weight: 1,
      },
      standard_mailto: r.mailto,
    };
  }

  protected write(r: CatalogueRow) {
    if (!this.profile.hasCv()) {
      this.snack.open('La lettre s’écrit à partir de ton CV : ajoute-le à l’étape 1.', 'OK', { duration: 5000 });
      return;
    }
    this.dialog.open(LetterDialog, {
      data: { row: this.asCompanyRow(r), targetJob: this.profile.targetJob().trim(), cvText: this.profile.cvText() },
      width: '820px', maxWidth: '96vw', autoFocus: false,
    }).afterClosed().subscribe(sent => { if (sent) this.loadApplied(); });
  }

  protected markSent(r: CatalogueRow) {
    this.api.addApplication(this.asCompanyRow(r), this.profile.targetJob().trim() || 'stage').subscribe({
      next: () => {
        this.loadApplied(); this.snack.open('Ajoutée à tes candidatures.', 'OK', { duration: 3500 });
        this.celebrate.once('first-application');
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected reportInvalid(siren: string) {
    this.reported.update(s => new Set(s).add(siren));
    this.api.reportInvalidAddress(siren).subscribe({
      next: job => {
        if (job.status === 'done') this.snack.open('Merci : l’entreprise a été revérifiée sur son site.', 'OK', { duration: 5000 });
        if (job.status === 'error') this.snack.open(job.error ?? 'Vérification impossible.', 'OK', { duration: 6000 });
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  private loadApplied() {
    this.api.applications().subscribe({
      next: view => this.applied.set(new Set(view.items.map(i => i.siren))),
      error: () => undefined,
    });
  }

  // ------------------------------------------------------------ more addresses (live check)
  protected readonly checking = signal(false);
  protected readonly checkStep = signal('');
  protected readonly checkFound = signal(0);
  protected readonly checkTried = signal(0);
  private running?: Subscription;

  /** Visit the sites of nearby companies not checked yet; the list is reloaded after. */
  protected checkMore() {
    const target = this.profile.targetJob().trim();
    if (!target || !this.profile.targetUri()) {
      this.snack.open('Précise ton métier visé d’abord.', 'OK', { duration: 4000 });
      return;
    }
    this.running?.unsubscribe();
    this.checking.set(true);
    this.checkFound.set(0); this.checkTried.set(0);
    this.running = this.api.searchCompanies(target, this.profile.departement(), this.profile.cvText(),
      this.profile.targetUri()).subscribe({
      next: job => {
        this.checkStep.set(job.progress.step ?? '');
        this.checkFound.set(job.progress.found ?? 0);
        this.checkTried.set(job.progress.tried ?? 0);
        if (job.status === 'error') this.snack.open(job.error ?? 'Vérification impossible.', 'OK', { duration: 6000 });
        if (job.status !== 'running') {
          this.checking.set(false);
          if (job.status === 'done') this.load(this.catalogue()?.page ?? 1);
        }
      },
      error: e => { this.checking.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  // ------------------------------------------------------------ add a company, freshness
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
        this.addResult.set({ ok: true, text: `${c.display_name} ajoutée : ${c.email || c.website}. `
          + 'Elle apparaît dans les listes de son secteur.' });
        this.addSite = ''; this.addName = '';
      },
      error: e => { this.adding.set(false); this.addResult.set({ ok: false, text: errorText(e) }); },
    });
  }

  protected readonly freshness = signal<Freshness | null>(null);
  protected day(value?: string | null) {
    return value ? new Date(value).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'long', year: 'numeric' }) : '—';
  }

  constructor() {
    this.loadApplied();
    this.api.companyCountries().subscribe({ next: list => this.countries.set(list), error: () => undefined });
    this.api.companyFreshness().subscribe({ next: f => this.freshness.set(f), error: () => undefined });
    // the list appears by itself as soon as the job is known (and again when it or the place changes)
    effect(() => {
      const ready = !!this.profile.targetUri() && !!this.profile.targetJob().trim();
      this.profile.departement();
      if (ready) untracked(() => this.load(1));
    });
  }
}
