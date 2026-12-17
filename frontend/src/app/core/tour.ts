import { Injectable, computed, inject, signal } from '@angular/core';

import { Auth } from './auth';

/** One stop of the visit: the page, what Cosmo points at (the first selector found), and what he says. */
export interface TourStep {
  route?: string;
  target?: string[];
  title: string;
  text: string;
  /** an animated hand taps the lit element */
  tap?: boolean;
}

export const TOUR: TourStep[] = [
  { title: 'Salut ! Moi, c’est Cosmo.',
    text: 'Ton copilote de mission. En quatre étapes, on passe de ton CV à tes premières réponses d’entreprises. '
      + 'Je te fais faire le tour ? Promis, ça prend une minute.' },
  { target: ['nav.rail .orbit'], title: 'Ta carte de mission',
    text: 'Ces quatre planètes, ce sont tes étapes : 1 ton CV, 2 tes compétences, 3 où postuler, 4 tes candidatures. '
      + 'Une coche verte s’allume quand une étape est faite.' },
  { route: '/profil', target: ['.drop'], tap: true, title: 'Étape 1 : ton CV',
    text: 'Dépose ton CV en PDF ici. Je le lis une fois, et tout le reste du site s’en sert.' },
  { route: '/profil', target: ['app-target-job.target', '.objective'], tap: true, title: 'Le métier que tu vises',
    text: 'Écris-le ici, par exemple « data scientist » ou « ingénieur mécanique ». Je le relie au référentiel européen : '
      + 'compétences, secteurs et entreprises en découlent.' },
  { route: '/cv', target: ['.talk'], tap: true, title: 'Pas de CV ? Pas de panique',
    text: 'Raconte ton parcours au micro ou au clavier : j’écris le CV avec toi et je te pose les questions qui manquent.' },
  { route: '/cv', target: ['.actions'], tap: true, title: 'Tes CV mis en forme',
    text: 'Crée-les ici. Dans l’éditeur, je relis chaque ligne, et tu peux me donner une photo, un PDF ou une présentation.' },
  { route: '/competences', target: ['app-section-tabs', '.toolbar'], title: 'Étape 2 : tes compétences',
    text: 'Ce que ton CV prouve pour ce métier, ce que ton expérience démontre sans le dire, et ce qui te manque encore.' },
  { route: '/entreprises', target: ['.toolbar'], tap: true, title: 'Étape 3 : où postuler',
    text: 'Toutes les entreprises de ton domaine, les plus proches d’abord. « Par e-mail » : elles publient une adresse, '
      + 'tu peux leur écrire tout de suite.' },
  { route: '/messagerie', target: ['.providers .provider', '.connected'], tap: true, title: 'Ta boîte mail, à bord',
    text: 'Connecte Gmail, Outlook ou une autre boîte : tes e-mails partent de ton adresse avec ton CV, '
      + 'et je lis les réponses pour toi.' },
  { route: '/candidatures', target: ['.kpis'], title: 'Étape 4 : le suivi',
    text: 'Chaque candidature envoyée arrive ici. Sans réponse au bout de 10 jours, je te propose une relance.' },
  { target: ['app-site-help .help-fab'], tap: true, title: 'Une question ? Je suis là',
    text: 'Le Guide reste en bas de l’écran : demande-moi où cliquer, à tout moment. Bonne mission !' },
];

const DONE = 'orientation-graphrag:tour-done:';

/** The guided visit: which stop is shown, and whether this student has already seen it. */
@Injectable({ providedIn: 'root' })
export class Tour {
  private auth = inject(Auth);
  readonly steps = TOUR;
  readonly at = signal(-1);
  readonly active = computed(() => this.at() >= 0);
  readonly step = computed(() => this.steps[this.at()] ?? null);

  /** First visit of this student: the tour starts on its own, once. */
  offerOnce() {
    const email = this.auth.user()?.email;
    if (!email || this.active()) return;
    try { if (localStorage.getItem(DONE + email)) return; } catch { return; }
    this.start();
  }

  start() { this.at.set(0); }
  next() { this.at() >= this.steps.length - 1 ? this.stop() : this.at.update(i => i + 1); }
  back() { this.at.update(i => Math.max(0, i - 1)); }

  stop() {
    this.at.set(-1);
    const email = this.auth.user()?.email;
    try { if (email) localStorage.setItem(DONE + email, new Date().toISOString()); } catch { /* private mode */ }
  }
}
