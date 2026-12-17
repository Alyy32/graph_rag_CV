import { Injectable, computed, effect, signal } from '@angular/core';

import { EXAMPLE_CV, EXAMPLE_JOB } from './example-cv';

import { AdvisorAnswer, CompanyBatch, CompanyRow, ExperienceResult, Objective, OfferSearch, SkillsReport } from './models';

const KEY = 'orientation-graphrag:';

function load<T>(name: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(KEY + name);
    return raw === null ? fallback : JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function save(name: string, value: unknown) {
  try { localStorage.setItem(KEY + name, JSON.stringify(value)); } catch { /* private mode */ }
}

export interface ChatMessage { role: 'user' | 'assistant'; text: string; answer?: AdvisorAnswer; error?: string }

/**
 * The student's profile, entered once and used by every page.
 *
 * The CV text stays in this browser (localStorage) so a reload does not lose
 * it; the server never writes it down. « Effacer mon profil » removes it.
 * Results are kept in memory only, so moving between pages keeps them.
 */
@Injectable({ providedIn: 'root' })
export class Profile {
  readonly cvText = signal<string>(load('cvText', ''));
  readonly titles = signal<string[]>(load('titles', []));
  readonly targetJob = signal<string>(load('targetJob', ''));
  /** The ESCO occupation the student confirmed for targetJob (null: not resolved yet). */
  readonly targetUri = signal<string | null>(load('targetUri', null));
  readonly targetTitle = signal<string>(load('targetTitle', ''));
  readonly departement = signal<string>(load('departement', ''));
  readonly fileName = signal<string>(load('fileName', ''));
  /** The « à la recherche d'un stage… » sentence of the CV, when there is one. */
  readonly objective = signal<Objective | null>(load('objective', null));

  readonly hasCv = computed(() => this.cvText().trim().length > 0);

  /** Fill the profile with the example CV, to see each step working before adding one's own. */
  useExample() {
    this.cvText.set(EXAMPLE_CV);
    this.titles.set(['Stagiaire Data']);
    if (!this.targetJob().trim()) { this.targetJob.set(EXAMPLE_JOB); this.targetUri.set(null); this.targetTitle.set(''); }
    this.fileName.set('');
    this.skills.set(null);
    this.occupations.set(null);
  }
  readonly ready = computed(() => this.hasCv() && this.targetJob().trim().length > 0);

  // results, per page, for this session
  readonly occupations = signal<ExperienceResult[] | null>(null);
  readonly skills = signal<SkillsReport | null>(null);
  readonly skillsFor = signal<string>('');
  readonly chat = signal<ChatMessage[]>([]);
  readonly batch = signal<CompanyBatch | null>(null);
  readonly ready_companies = signal<CompanyRow[]>([]);
  readonly offers = signal<OfferSearch | null>(null);

  constructor() {
    effect(() => save('cvText', this.cvText()));
    effect(() => save('titles', this.titles()));
    effect(() => save('targetJob', this.targetJob()));
    effect(() => save('targetUri', this.targetUri()));
    effect(() => save('targetTitle', this.targetTitle()));
    effect(() => save('departement', this.departement()));
    effect(() => save('fileName', this.fileName()));
    effect(() => save('objective', this.objective()));
  }

  clear() {
    this.cvText.set('');
    this.titles.set([]);
    this.targetJob.set('');
    this.targetUri.set(null);
    this.targetTitle.set('');
    this.departement.set('');
    this.fileName.set('');
    this.objective.set(null);
    this.occupations.set(null);
    this.skills.set(null);
    this.chat.set([]);
    this.batch.set(null);
    this.ready_companies.set([]);
    this.offers.set(null);
  }
}
