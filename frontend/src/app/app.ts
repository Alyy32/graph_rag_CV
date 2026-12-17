import { DecimalPipe } from '@angular/common';
import { Component, computed, effect, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter, map } from 'rxjs';

import { NavItem, STEPS } from './app.routes';
import { AccountSync } from './core/account-sync';
import { Auth } from './core/auth';
import { Profile } from './core/profile';
import { Status } from './core/status';
import { Theme } from './core/theme';
import { Tour } from './core/tour';
import { Celebration } from './shared/celebration';
import { TourOverlay } from './shared/tour';
import { CopilotBar } from './shared/copilot-bar';
import { SiteHelp } from './shared/site-help';
import { LangSwitch } from './shared/lang-switch';
import { ThemeToggle } from './shared/theme-toggle';

const GUEST_PAGES = new Set(['', 'connexion', 'inscription', 'mot-de-passe-oublie', 'reinitialiser']);

@Component({
  selector: 'app-root',
  imports: [LangSwitch, RouterOutlet, RouterLink, RouterLinkActive, MatIconModule,
    MatButtonModule, MatTooltipModule, Celebration, CopilotBar, SiteHelp, ThemeToggle, TourOverlay],
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App {
  protected readonly steps = STEPS;
  /** The current address, to light the step a page belongs to (a step can hold two pages). */
  private readonly url = toSignal(inject(Router).events.pipe(
    filter(e => e instanceof NavigationEnd), map(e => (e as NavigationEnd).urlAfterRedirects)), { initialValue: '' });
  /** The shell (rail, copilot) only once the router has landed on a page of the app: during the sign-in
   *  page's exit film, or before the first page is known, nothing of the app shows yet. */
  protected readonly inApp = computed(() => {
    const url = this.url();
    return !!url && !GUEST_PAGES.has(url.split(/[?#]/)[0].split('/')[1] ?? '');
  });
  /** a page anyone may see (home, sign-in..., privacy): known once the router has landed */
  protected readonly onPublicPage = computed(() => {
    const url = this.url();
    const page = url.split(/[?#]/)[0].split('/')[1] ?? '';
    return !!url && (GUEST_PAGES.has(page) || page === 'confidentialite');
  });
  protected readonly onHome = computed(() => (this.url() || this.router.url).split(/[?#]/)[0] === '/');
  protected isActive(item: NavItem) {
    const path = (this.url() || this.router.url).split('?')[0].split('/')[1] ?? '';
    return path === item.path || (item.also ?? []).includes(path);
  }
  /** Steps 1 and 2 show a check once done: a CV given, its analysis run. */
  protected done(index: number) {
    if (index === 0) return this.profile.hasCv() && !!this.profile.targetJob().trim();
    if (index === 1) return !!this.profile.skills();
    return false;
  }
  protected readonly status = inject(Status);
  protected readonly theme = inject(Theme);     // applied on every screen, sign-in included
  protected readonly profile = inject(Profile);
  protected readonly auth = inject(Auth);
  private sync = inject(AccountSync);
  private router = inject(Router);
  private tour = inject(Tour);

  constructor() {
    // a student's first time in the app: Cosmo offers the visit, once, after the page has settled
    let offered = false;
    effect(() => {
      if (offered || !this.auth.user() || !this.inApp()) return;
      offered = true;
      setTimeout(() => this.tour.offerOnce(), 1600);
    });
  }

  protected logout() {
    this.auth.logout().subscribe({ complete: () => {
      this.sync.forget();
      this.router.navigate(['/connexion']);
    } });
  }
  /** The rail opens (labels, account) while the pointer or the keyboard is on it. */
  protected readonly railOpen = signal(false);
  /** The orbit the four planets sit on (88 x 330 box), and where the rocket stops for each step (% of the path). */
  /** Arabic reads right to left: the orbit and its planets sit on the right of the rail, labels on the left. */
  protected readonly rtl = typeof document !== 'undefined' && document.documentElement.dir === 'rtl';
  protected readonly planets: [number, number][] = this.rtl
    ? [[44, 28], [28, 118], [58, 208], [38, 298]] : [[44, 28], [60, 118], [30, 208], [50, 298]];
  protected readonly orbitPath = this.rtl
    ? 'M44 28 C 24 58, 16 92, 28 118 S 66 176, 58 208 S 26 266, 38 298'
    : 'M44 28 C 64 58, 72 92, 60 118 S 22 176, 30 208 S 62 266, 50 298';
  protected readonly orbitStops = [0, 33, 67, 100];
  protected readonly orbitCss = `path('${this.orbitPath}')`;
  protected readonly activeStep = computed(() => {
    this.url();
    return this.steps.findIndex(item => this.isActive(item));
  });

  protected readonly graphOk = computed(() => this.status.health()?.graph.backend === 'neo4j');
  protected readonly modelOk = computed(() => !!this.status.health()?.model.available);
}
