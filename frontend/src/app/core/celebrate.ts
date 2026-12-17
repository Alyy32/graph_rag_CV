import { Injectable, effect, inject, signal } from '@angular/core';

import { Auth } from './auth';
import { Profile } from './profile';

export interface Moment { title: string; text: string; icon: string }

/** The milestones worth a launch, each said once per student (an interview or an offer: once per application). */
const MOMENTS: Record<string, Moment> = {
  cv: { icon: 'description', title: 'Ton CV est à bord !',
        text: 'Les étapes suivantes s’ouvrent à toi. On décolle ensemble.' },
  'first-application': { icon: 'outgoing_mail', title: 'Première candidature envoyée !',
        text: 'C’est le pas le plus dur. Je surveille les réponses et je te dirai quand relancer.' },
  interview: { icon: 'record_voice_over', title: 'Un entretien décroché !',
        text: 'Bravo. Ouvre la candidature : on prépare ensemble les questions probables.' },
  offer: { icon: 'workspace_premium', title: 'Une offre !',
        text: 'Mission accomplie. Prends le temps de bien la lire avant de répondre.' },
};

const KEY = 'orientation-graphrag:moments:';

/**
 * The platform's small celebrations: a rocket takes off and one sentence says what the student
 * just did. Only real steps of their search, never a click, and never twice for the same thing.
 */
@Injectable({ providedIn: 'root' })
export class Celebrate {
  private auth = inject(Auth);
  private profile = inject(Profile);
  readonly now = signal<(Moment & { id: number }) | null>(null);
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    // the CV arrives while the student is here (a PDF read, the example, a CV written by talking)
    let had = this.profile.hasCv();
    effect(() => {
      const has = this.profile.hasCv();
      if (has && !had) this.once('cv');
      had = has;
    });
  }

  /** Celebrate `what` unless this student already saw it (`about` tells apart two interviews). */
  once(what: keyof typeof MOMENTS | string, about = '') {
    const moment = MOMENTS[what];
    const email = this.auth.user()?.email;
    if (!moment || !email) return;
    const seen = this.seen(email);
    const key = about ? `${what}:${about}` : what;
    if (seen.includes(key)) return;
    try { localStorage.setItem(KEY + email, JSON.stringify([...seen, key].slice(-200))); } catch { /* private mode */ }
    clearTimeout(this.timer);
    this.now.set({ ...moment, id: Date.now() });
    this.timer = setTimeout(() => this.now.set(null), 6000);
  }

  close() { clearTimeout(this.timer); this.now.set(null); }

  private seen(email: string): string[] {
    try { return JSON.parse(localStorage.getItem(KEY + email) ?? '[]'); } catch { return []; }
  }
}
