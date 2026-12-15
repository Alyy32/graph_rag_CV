import { computed, Component, DestroyRef, ElementRef, afterNextRender, effect, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { I18n, numberLocale } from '../../core/i18n';
import { LangSwitch } from '../../shared/lang-switch';
import { ThemeToggle } from '../../shared/theme-toggle';
import { RouterLink } from '@angular/router';
import { catchError, of } from 'rxjs';

import { Api } from '../../core/api';
import { Cinema } from '../../core/cinema';

/** What the platform does, before signing in: four steps drawn as a constellation, and where results come from. */
@Component({
  selector: 'app-home',
  imports: [MatButtonModule, MatIconModule, RouterLink, LangSwitch, ThemeToggle],
  templateUrl: './home.html',
  styleUrl: './home.scss',
})
export class HomePage {
  private api = inject(Api);
  private host = inject(ElementRef<HTMLElement>);
  private destroyRef = inject(DestroyRef);
  private cinema = inject(Cinema);

  /** The graph's real size, read live (the band is hidden if the API does not answer). */
  protected readonly health = toSignal(this.api.health().pipe(catchError(() => of(null))), { initialValue: null });
  /** The same figures, counted up from 0 when the band comes into view. */
  protected readonly shown = signal<number[]>([0, 0, 0]);
  private statsSeen = signal(false);

  private i18n = inject(I18n);
  /** the title word by word (they rise one after the other), in the interface's language */
  protected readonly title = computed(() => {
    const text = this.i18n.t('De ton CV à ta candidature, en quatre étapes.');
    const words = text.split(' ');
    return { text, lead: words.slice(0, -2), stress: words.slice(-2) };
  });

  /** The four steps, and where each sits in the constellation (an SVG of 480 x 420). */
  protected readonly steps = [
    { title: 'Ton CV', stage: 'Décollage', x: 70, y: 330, lx: 18, ly: 34,
      text: 'Dépose ton PDF ou colle le texte. Pas encore de CV ? Raconte ton parcours à voix haute : la plateforme le met en forme.' },
    { title: 'Tes compétences', stage: 'Navigation', x: 190, y: 205, lx: -116, ly: -4,
      text: 'Tes compétences comparées au métier que tu vises : ce que tu as, ce que ton expérience prouve, ce qui manque encore.' },
    { title: 'Où postuler', stage: 'Destinations', x: 318, y: 262, lx: 18, ly: 30,
      text: 'Les entreprises de ton domaine, les plus proches d\'abord, en liste ou sur une carte, avec leur adresse de candidature.' },
    { title: 'Ta candidature', stage: 'Atterrissage', x: 410, y: 92, lx: -150, ly: -12,
      text: 'Une lettre écrite à partir de ton CV et du site de l\'entreprise, le suivi, les relances et la préparation de l\'entretien.' },
  ];
  protected readonly route = this.steps.map((s, i) => `${i ? 'L' : 'M'}${s.x} ${s.y}`).join(' ');
  /** Small stars that are not steps: the rest of the sky. */
  protected readonly dust = Array.from({ length: 26 }, (_, i) => ({
    x: (i * 137.5) % 470 + 5, y: (i * 89.3) % 400 + 10, r: i % 5 === 0 ? 1.8 : 1, d: (i % 7) * .6 }));

  /** What the AI copilot does, step by step. */
  protected readonly abilities = [
    { icon: 'rate_review', title: 'Relit ton CV ligne par ligne',
      text: 'une note par section, une meilleure version de chaque ligne ; tu acceptes, modifies ou ignores.' },
    { icon: 'record_voice_over', title: 'Écrit ton CV avec toi',
      text: 'pas de fichier ? Raconte ton parcours au micro, il le met en forme et te demande ce qui manque.' },
    { icon: 'edit_note', title: 'Rédige tes lettres',
      text: 'à partir de ton CV et du site de l’entreprise, chaque fait cité vient de l’un ou de l’autre.' },
    { icon: 'psychology_alt', title: 'Prépare tes entretiens',
      text: 'les questions probables, des idées de réponse tirées d’une ligne de ton CV, quoi leur demander.' },
    { icon: 'explore', title: 'Te guide à chaque étape',
      text: 'il te dit quoi faire ensuite et répond à tes questions, avec le lien vers la bonne page.' },
  ];

  protected readonly proofs = [
    { source: 'ESCO', seal: 'Référentiel européen', title: 'Des compétences prouvées',
      text: 'Chaque compétence vient du référentiel européen ESCO, avec la phrase de ton CV qui la montre.' },
    { source: 'SIRENE', seal: 'Registre officiel', title: 'De vraies entreprises',
      text: 'Elles viennent du registre officiel des entreprises ; une adresse e-mail n\'est donnée que si l\'entreprise la publie sur son site.' },
    { source: 'TOI', seal: 'Ton profil', title: 'Tes données restent à toi',
      text: 'Ton CV n\'est gardé que si tu le choisis. Supprime ton compte : tout part avec.' },
  ];

  constructor() {
    // count up once the figures are both loaded and visible
    effect(() => {
      const g = this.health()?.graph;
      if (!g || !this.statsSeen()) return;
      this.countUp([g.occupations, g.skills, g.relations]);
    });
    afterNextRender(() => { this.watchScroll(); this.parallax(); this.stardust(); });
  }

  /** Sections fade in as they reach the screen; the figures start counting. */
  private watchScroll() {
    const root = this.host.nativeElement as HTMLElement;
    if (typeof IntersectionObserver === 'undefined') {
      root.querySelectorAll('[data-reveal]').forEach(el => el.classList.add('seen'));
      this.statsSeen.set(true);
      return;
    }
    const seen = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add('seen');
        if ((entry.target as HTMLElement).dataset['reveal'] === 'stats') this.statsSeen.set(true);
        seen.unobserve(entry.target);
      }
    }, { threshold: .2 });
    const watch = () => root.querySelectorAll('[data-reveal]:not(.seen)').forEach(el => seen.observe(el));
    watch();
    const later = new MutationObserver(watch);            // the stats band appears once the API answers
    later.observe(root, { childList: true, subtree: true });
    this.destroyRef.onDestroy(() => { seen.disconnect(); later.disconnect(); });
  }

  /** The sky moves slower than the page: near stars faster than far ones, as if travelling. */
  private parallax() {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const host = this.host.nativeElement as HTMLElement;
    let queued = false;
    const onScroll = () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { host.style.setProperty('--scroll', String(scrollY)); queued = false; });
    };
    addEventListener('scroll', onScroll, { passive: true });
    this.destroyRef.onDestroy(() => removeEventListener('scroll', onScroll));
  }

  /** A trail of stardust behind the mouse (not on touch screens, not when motion is reduced). */
  private stardust() {
    if (!matchMedia('(pointer: fine)').matches || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const host = this.host.nativeElement as HTMLElement;
    let last = 0;
    const onMove = (e: PointerEvent) => {
      const now = performance.now();
      if (now - last < 45) return;
      last = now;
      const dust = document.createElement('span');
      dust.className = 'stardust';
      dust.textContent = Math.random() < .5 ? '+' : '•';
      dust.style.left = `${e.clientX}px`;
      dust.style.top = `${e.clientY}px`;
      dust.style.setProperty('--dx', `${(Math.random() - .5) * 30}px`);
      dust.style.setProperty('--size', `${8 + Math.random() * 8}px`);
      host.appendChild(dust);
      setTimeout(() => dust.remove(), 900);
    };
    host.addEventListener('pointermove', onMove);
    this.destroyRef.onDestroy(() => host.removeEventListener('pointermove', onMove));
  }

  private countUp(target: number[]) {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { this.shown.set(target); return; }
    const start = performance.now();
    const frame = (now: number) => {
      const t = Math.min(1, (now - start) / 1600);
      const eased = 1 - Math.pow(1 - t, 4);
      this.shown.set(target.map(n => Math.round(n * eased)));
      if (t < 1) requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  /** The top bar's links: scroll to the section (a bare "#id" would make the router navigate instead). */
  protected goTo(event: Event, id: string) {
    event.preventDefault();
    const section = document.getElementById(id);
    if (!section) return;
    // the film transition: the page is destroyed, the scroll happens under the light, the section is rebuilt
    section.querySelectorAll('[data-reveal]').forEach(el => el.classList.add('seen'));
    this.cinema.play('aurora', () => section.scrollIntoView({ behavior: 'auto', block: 'start' }));
  }

  protected format(n: number) { return n.toLocaleString(numberLocale()); }
}
