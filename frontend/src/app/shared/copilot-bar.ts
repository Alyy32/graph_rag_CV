import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatIconModule } from '@angular/material/icon';
import { NavigationEnd, Router } from '@angular/router';
import { filter, map } from 'rxjs';

import { Copilot } from '../core/copilot';
import { I18n, numberLocale } from '../core/i18n';
import { Scout } from '../core/scout';
import { Auth } from '../core/auth';
import { Profile } from '../core/profile';

const LAST_SEEN = 'orientation-graphrag:lastSeen';
const GREETED = 'orientation-graphrag:greeted';

/**
 * How the copilot says hello, once per visit: by first name, as the hour asks
 * (or « content de te revoir » after a long absence). Empty when it already did.
 */
function greeting(name: string | undefined): string {
  const first = (name ?? '').trim().split(/\s+/)[0] ?? '';
  const n = first && !first.includes('@') ? first : '';
  let last = 0, greeted = false;
  try {
    last = Number(localStorage.getItem(LAST_SEEN) ?? 0);
    localStorage.setItem(LAST_SEEN, String(Date.now()));
    greeted = sessionStorage.getItem(GREETED) === '1';
    sessionStorage.setItem(GREETED, '1');
  } catch { /* private mode: say hello anyway */ }
  if (greeted) return '';
  const hour = new Date().getHours();
  if (last && Date.now() - last > 12 * 3600 * 1000) return n ? `Content de te revoir, ${n} !` : 'Content de te revoir !';
  if (hour >= 23 || hour < 5) return n ? `Encore debout, ${n} ?` : 'Encore debout ?';
  if (hour >= 18) return n ? `Bonsoir ${n} !` : 'Bonsoir !';
  return n ? `Bonjour ${n} !` : 'Bonjour !';
}

interface Guidance {
  text: string;
  action?: { label: string; icon: string; go: () => void };
  ask?: { label: string; go: () => void };
}

/**
 * The copilot at the top of each step: where the student is, what to do next, said in one or two
 * sentences that type themselves out, with the action as a button. It reads only the student's
 * progress (CV, target job, skills measured); the questions go to the copilot or the advisor.
 */
@Component({
  selector: 'app-copilot-bar',
  imports: [MatIconModule],
  template: `
    @if (guidance(); as g) {
      <aside class="bar" aria-live="polite">
        <span class="avatar" aria-hidden="true"><mat-icon>rocket_launch</mat-icon></span>
        <div class="body">
          <span class="who">Conseils</span>
          <p translate="no">{{ typed() }}<span class="caret" [class.done]="typed().length >= said().length"></span></p>
          @if (g.action || g.ask) {
            <div class="actions" [class.show]="typed().length >= said().length">
              @if (g.action; as a) { <button class="go" (click)="a.go()"><mat-icon>{{ a.icon }}</mat-icon> {{ a.label }}</button> }
              @if (g.ask; as q) { <button class="ask" (click)="q.go()"><mat-icon aria-hidden="true">forum</mat-icon> {{ q.label }}</button> }
            </div>
          }
        </div>
        <button class="close" (click)="hide()" aria-label="Masquer ce conseil sur cette page"><mat-icon>close</mat-icon></button>
      </aside>
    }`,
  styles: `
    :host { display: block; }
    .bar { position: relative; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; max-width: 1180px; margin: 16px auto 0; box-sizing: border-box;
      padding: 10px 40px 10px 12px; border-radius: 8px; border: 1px solid var(--rule); border-left: 4px solid var(--signal);
      background: var(--card-bg); box-shadow: var(--card-shadow); animation: bar-in .5s cubic-bezier(.22, 1, .36, 1); }
    /* tablet and phone: the language button sits over the banner's end, so the words keep clear of it */
    @media (max-width: 900px) {
      .bar { padding-inline-end: 64px; }
      .close { top: auto; bottom: 8px; }
    }
    @media (min-width: 721px) { .bar { margin-inline: 24px; } }
    @media (min-width: 1229px) { .bar { margin-inline: auto; } }
    @keyframes bar-in { from { opacity: 0; transform: translateY(-8px); } }
    .avatar { flex: none; width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center;
      background: var(--ink); color: var(--signal); animation: think 3.2s ease-in-out infinite; }
    @keyframes think { 50% { transform: rotate(20deg) scale(1.08); } }
    .body { flex: 1; min-width: 260px; display: flex; align-items: center; gap: 6px 16px; flex-wrap: wrap; }
    .body p { flex: 1 1 380px; font-size: 14px; }
    .who { display: none; font-family: var(--mono); font-size: 10.5px; letter-spacing: .16em; text-transform: uppercase; color: var(--signal-text); }
    p { margin: 3px 0 0; color: var(--ink); line-height: 1.5; }
    .caret { display: inline-block; width: 7px; height: 1em; margin-left: 2px; vertical-align: -2px; background: var(--signal);
      animation: blink .8s steps(1) infinite; }
    .caret.done { animation: blink .8s steps(1) 3 forwards; }
    @keyframes blink { 50% { opacity: 0; } }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 0; opacity: 0; transform: translateY(4px); transition: opacity .4s, transform .4s; }
    .actions.show { opacity: 1; transform: none; }
    .actions button { display: inline-flex; align-items: center; gap: 6px; padding: 7px 12px; border-radius: 6px; cursor: pointer; font: inherit;
      font-size: 13px; font-weight: 600; transition: transform .12s, box-shadow .12s; }
    .go { border: 1.5px solid var(--ink); background: var(--btn-bg); color: var(--btn-fg); box-shadow: 3px 3px 0 var(--btn-shadow); }
    .go:hover { transform: translate(-1px, -1px); box-shadow: 4px 4px 0 var(--btn-shadow); }
    .go:active { transform: translate(3px, 3px); box-shadow: none; }
    .go mat-icon { font-size: 17px; width: 17px; height: 17px; }
    .ask { border: 1px dashed var(--signal); background: transparent; color: var(--ink); }
    .ask mat-icon { color: var(--signal); font-size: 17px; width: 17px; height: 17px; }
    .ask:hover { background: color-mix(in srgb, var(--signal) 10%, transparent); }
    .close { position: absolute; top: 8px; right: 6px; border: 0; background: transparent; color: var(--ink-soft); cursor: pointer;
      width: 30px; height: 30px; border-radius: 6px; display: grid; place-items: center; }
    .close:hover { background: color-mix(in srgb, var(--signal) 10%, transparent); }
    .close mat-icon { font-size: 18px; width: 18px; height: 18px; }
    @media (prefers-reduced-motion: reduce) { .bar, .avatar, .caret { animation: none; } .actions { transition: none; } }
  `,
})
export class CopilotBar {
  private router = inject(Router);
  private profile = inject(Profile);
  private copilot = inject(Copilot);
  private scout = inject(Scout);
  private auth = inject(Auth);
  private i18n = inject(I18n);
  /** the sentence in the interface's language: translated whole, then typed (a half-typed sentence matches nothing) */
  protected readonly said = computed(() => {
    const text = this.i18n.t(this.guidance()?.text ?? '');
    // on the first page of the visit, the copilot says hello first, by name
    const hello = this.hello && this.page() === this.firstPage ? this.i18n.t(this.hello) : '';
    return text && hello ? `${hello} ${text}` : text;
  });

  private readonly url = toSignal(this.router.events.pipe(
    filter((e): e is NavigationEnd => e instanceof NavigationEnd), map(e => e.urlAfterRedirects)),
    { initialValue: this.router.url });
  private readonly page = computed(() => this.url().split(/[?#]/)[0].split('/')[1] ?? '');
  private readonly hidden = signal<Set<string>>(new Set());
  private readonly firstPage = this.page();
  private readonly hello = greeting(this.auth.user()?.name);

  /** What the scout found in the background, said while the student is still on their CV. */
  private readonly scouted = computed<Guidance | null>(() => {
    const p = this.profile;
    const found = this.scout.ready(p.targetJob(), p.targetUri(), p.departement());
    if (!found || !found.total) return null;
    const byMail = found.levels['1'] ?? 0, bySite = found.levels['2'] ?? 0;
    const nearest = found.companies.find(c => c.distance_km !== null);
    const go = () => this.router.navigate(['/entreprises']);
    const text = nearest
      ? `J’ai déjà trouvé ${byMail} entreprises qui recrutent par e-mail et ${bySite} où postuler sur leur site. `
        + `La plus proche : ${nearest.name}, à ${nearest.distance_km!.toLocaleString(numberLocale())} km.`
      : `J’ai déjà trouvé ${byMail} entreprises qui recrutent par e-mail et ${bySite} où postuler sur leur site.`;
    return { text, action: { label: 'Voir où postuler', icon: 'apartment', go },
             ask: { label: 'Faire relire mon CV', go: () => this.router.navigate(['/cv']) } };
  });

  protected readonly guidance = computed<Guidance | null>(() => {
    const page = this.page();
    if (this.hidden().has(page)) return null;
    const p = this.profile;
    const job = p.targetJob().trim();
    const go = (path: string, state?: object) => () => this.router.navigate([path], state ? { state } : undefined);
    const ask = (q: string) => () => this.copilot.ask(q);
    const advise = (q: string) => go('/conseiller', { question: q });
    switch (page) {
      case 'profil':
        if (!p.hasCv()) return {
          text: 'Bienvenue à bord ! On commence par ton CV : dépose ton PDF, colle le texte… ou, si tu n’en as pas, '
            + 'raconte-moi ton parcours et je l’écris avec toi.',
          action: { label: 'Créer mon CV en parlant', icon: 'mic', go: go('/cv') },
          ask: { label: 'Par où je commence ?', go: ask('Par où je commence ?') } };
        if (!job) return {
          text: 'J’ai lu ton CV. Dis-moi maintenant le métier que tu vises : je compare tes compétences au référentiel '
            + 'européen et je trouve les entreprises qui recrutent dans ce domaine.',
          ask: { label: 'Quel métier viser avec mon CV ?', go: advise('Quels métiers correspondent le mieux à mon CV ?') } };
        if (this.scouted()) return this.scouted()!;
        return {
          text: `Ton cap est fixé : ${job}. Je peux relire ton CV ligne par ligne comme un recruteur, ou te montrer ce que `
            + 'tu as déjà et ce qui te manque.',
          action: { label: 'Voir mes compétences', icon: 'arrow_forward', go: go('/competences') },
          ask: { label: 'Faire relire mon CV', go: go('/cv') } };
      case 'cv':
        if (this.url().split('/').length > 2) return null;          // the editor has its own review
        if (!this.auth.user()?.has_photo) return {
          text: 'Ajoute une photo de profil : je la place toute seule dans tes CV, et dans chaque nouveau CV. '
            + 'Tu pourras toujours en mettre une autre sur un CV en particulier.',
          action: { label: 'Ajouter ma photo', icon: 'add_a_photo', go: go('/compte') },
          ask: { label: 'Une photo est-elle obligatoire ?', go: ask('Faut-il une photo sur un CV de stage en France ?') } };
        if (this.scouted()) return this.scouted()!;
        return {
          text: 'Ouvre un CV : je le relis ligne par ligne, je note chaque section et je te propose une meilleure version '
            + 'de chaque ligne. Tu acceptes ce qui te plaît.',
          ask: { label: 'Comment créer mon CV sans fichier ?', go: ask('Comment créer mon CV sans fichier ?') } };
      case 'competences': case 'metiers': {
        if (!p.ready()) return {
          text: 'Pour mesurer tes compétences, il me faut ton CV et le métier que tu vises.',
          action: { label: 'Compléter mon profil', icon: 'arrow_back', go: go('/profil') } };
        const gap = p.skills()?.gap;
        if (gap) return {
          text: `Ton CV couvre ${Math.round((gap.coverage_with_deduced ?? gap.coverage) * 100)} % des compétences essentielles de `
            + `« ${gap.occupation.title} ». Les phrases citées sous chaque compétence déduite viennent de ton CV : relis-les.`,
          action: { label: 'Trouver où postuler', icon: 'arrow_forward', go: go('/entreprises') },
          ask: { label: 'Lesquelles acquérir en premier ?', go: advise(`Parmi les compétences qui me manquent pour ${job}, lesquelles acquérir en premier, et comment ?`) } };
        return {
          text: `Je compare ton CV aux compétences de « ${job} » et je repère celles que ton expérience prouve sans les nommer.`,
          ask: { label: 'Qu’est-ce que mon expérience prouve ?', go: advise('Qu’est-ce que mon expérience démontre que je n’ai pas écrit ?') } };
      }
      case 'entreprises':
        return {
          text: 'Commence par les entreprises « par e-mail » : elles publient une adresse de candidature. Ouvre-en une, '
            + 'j’écris ton e-mail à partir de ton CV et de leur site.',
          action: { label: 'Connecter ma boîte mail', icon: 'forward_to_inbox', go: go('/messagerie') },
          ask: { label: 'Comment postuler ?', go: ask('Comment trouver des entreprises et leur envoyer une candidature ?') } };
      case 'candidatures':
        return {
          text: 'Je suis tes candidatures et je te dis quand relancer. Avant un entretien, je prépare avec toi les questions '
            + 'probables et des idées de réponse tirées de ton CV.',
          action: { label: 'Lire les réponses', icon: 'forward_to_inbox', go: go('/messagerie') },
          ask: { label: 'Comment préparer un entretien ?', go: advise(`Comment préparer un entretien pour un stage de ${job || 'mon domaine'} ?`) } };
      case 'compte':
        if (!this.auth.user()?.has_photo) return {
          text: 'Une photo nette, de face, sur un fond simple : je la place dans tes CV dès que tu l’ajoutes.',
          ask: { label: 'Une photo est-elle obligatoire ?', go: ask('Faut-il une photo sur un CV de stage en France ?') } };
        return {
          text: 'Ta photo est dans tes CV. Pour un CV en particulier, change-la dans l’éditeur de ce CV.',
          action: { label: 'Voir mes CV', icon: 'description', go: go('/cv') } };
      case 'messagerie':
        return {
          text: 'Ici, ta boîte ne montre que tes candidatures et les réponses des entreprises. Je lis chaque réponse pour toi : '
            + 'ce qu’ils veulent, ce que tu dois faire, et un brouillon. Quand tu écris, fais une pause : je propose la suite (Tab).',
          ask: { label: 'Comment relancer poliment ?', go: advise('Comment relancer poliment une entreprise qui n’a pas répondu à ma candidature spontanée ?') } };
      default:
        return null;
    }
  });

  /** The sentence, typed out letter by letter (all at once when motion is reduced). */
  protected readonly typed = signal('');

  constructor() {
    let timer: ReturnType<typeof setInterval> | undefined;
    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
    effect(() => {
      const text = this.said();
      clearInterval(timer);
      if (calm || !text) { this.typed.set(text); return; }
      let i = 0;
      this.typed.set('');
      timer = setInterval(() => {
        i = Math.min(text.length, i + 2);
        this.typed.set(text.slice(0, i));
        if (i >= text.length) clearInterval(timer);
      }, 22);
    });
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  protected hide() { this.hidden.update(s => new Set(s).add(this.page())); }
}
