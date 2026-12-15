import { Injectable, effect, inject, signal, untracked } from '@angular/core';
import { Subscription } from 'rxjs';

import { Api } from './api';
import { Auth } from './auth';
import { Catalogue } from './models';
import { Profile } from './profile';

/** What the scout looked for: the list is reused only for exactly this search. */
export interface ScoutKey { job: string; uri: string | null; departement: string; }

/**
 * The companies, found before the student asks. As soon as there is a CV and a target job (and again
 * when either the job or the departement changes), the first page of "Où postuler" is fetched in the
 * background: the copilot can say what was found while the student is still on their CV, and the
 * page opens filled.
 */
@Injectable({ providedIn: 'root' })
export class Scout {
  private api = inject(Api);
  private auth = inject(Auth);
  private profile = inject(Profile);

  readonly found = signal<Catalogue | null>(null);
  readonly key = signal<ScoutKey | null>(null);
  readonly searching = signal(false);
  private pending?: Subscription;
  private timer?: ReturnType<typeof setTimeout>;

  constructor() {
    effect(() => {
      const signedIn = !!this.auth.user();
      const job = this.profile.targetJob().trim();
      const uri = this.profile.targetUri();
      const departement = (this.profile.departement() || '').trim().toUpperCase();
      const hasCv = this.profile.hasCv();
      clearTimeout(this.timer);
      if (!signedIn || !hasCv || job.length < 3) return;
      // the student may still be typing the job: wait for a pause
      this.timer = setTimeout(() => untracked(() => this.look({ job, uri, departement })), 1500);
    });
  }

  /** The list for this search, if the scout already has it. */
  ready(job: string, uri: string | null, departement: string): Catalogue | null {
    const k = this.key();
    const same = !!k && k.job === job.trim() && k.uri === uri && k.departement === (departement || '').trim().toUpperCase();
    return same ? this.found() : null;
  }

  private look(key: ScoutKey) {
    const k = this.key();
    if (k && k.job === key.job && k.uri === key.uri && k.departement === key.departement && this.found()) return;
    this.pending?.unsubscribe();
    this.searching.set(true);
    this.pending = this.api.companyCatalogue(key.job, key.uri, key.departement, 1, 50).subscribe({
      next: catalogue => { this.searching.set(false); this.key.set(key); this.found.set(catalogue); },
      error: () => this.searching.set(false),             // the page will ask again itself
    });
  }
}
