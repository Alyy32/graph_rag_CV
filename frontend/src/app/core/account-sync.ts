import { HttpClient } from '@angular/common/http';
import { Injectable, computed, effect, inject, signal } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { catchError, debounceTime, filter, of, skip, switchMap } from 'rxjs';

import { Auth } from './auth';
import { Objective } from './models';
import { Profile } from './profile';

interface SavedProfile {
  target_job?: string; target_uri?: string | null; target_title?: string; departement?: string;
  objective?: Objective | null; file_name?: string; cv_text?: string;
}

const OWNER = 'orientation-graphrag:owner';

/**
 * Keeps the profile on the account: loaded at login, saved as it changes.
 *
 * The CV text is sent to the server only when the student chose to keep it
 * on their account; otherwise it stays in this browser. When another account
 * logs in on the same browser, the previous one's profile is wiped first.
 */
@Injectable({ providedIn: 'root' })
export class AccountSync {
  private http = inject(HttpClient);
  private auth = inject(Auth);
  private profile = inject(Profile);
  private loaded = signal(false);

  private readonly snapshot = computed(() => ({
    target_job: this.profile.targetJob(), target_uri: this.profile.targetUri(),
    target_title: this.profile.targetTitle(), departement: this.profile.departement(),
    objective: this.profile.objective(), file_name: this.profile.fileName(),
    ...(this.auth.user()?.keep_cv ? { cv_text: this.profile.cvText() } : {}),
  }));

  constructor() {
    effect(() => {
      const user = this.auth.user();
      this.loaded.set(false);
      if (!user) return;
      let previous: string | null = null;
      try { previous = localStorage.getItem(OWNER); localStorage.setItem(OWNER, user.id); } catch { /* private mode */ }
      if (previous && previous !== user.id) this.profile.clear();
      this.http.get<SavedProfile>('/api/me/profile').pipe(catchError(() => of({} as SavedProfile)))
        .subscribe(saved => { this.apply(saved); this.loaded.set(true); });
    });

    toObservable(this.snapshot).pipe(
      filter(() => this.loaded() && !!this.auth.user()),
      skip(1),
      debounceTime(800),
      switchMap(body => this.http.put('/api/me/profile', body).pipe(catchError(() => of(null)))),
    ).subscribe();
  }

  /** The account's saved profile wins over what this browser had, field by field. */
  private apply(saved: SavedProfile) {
    const p = this.profile;
    if (saved.target_job) p.targetJob.set(saved.target_job);
    if (saved.target_uri) p.targetUri.set(saved.target_uri);
    if (saved.target_title) p.targetTitle.set(saved.target_title);
    if (saved.departement) p.departement.set(saved.departement);
    if (saved.objective) p.objective.set(saved.objective);
    if (saved.file_name) p.fileName.set(saved.file_name);
    if (saved.cv_text) p.cvText.set(saved.cv_text);
  }

  /** Change whether the CV is kept on the account (false deletes the stored copy). */
  setKeepCv(keep: boolean) {
    const body = { keep_cv: keep, ...(keep ? { cv_text: this.profile.cvText() } : {}) };
    return this.http.put('/api/me/profile', body);
  }

  /** At logout: nothing of this account stays in the browser. */
  forget() {
    this.profile.clear();
    try { localStorage.removeItem(OWNER); } catch { /* private mode */ }
  }
}
