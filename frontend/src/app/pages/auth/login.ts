import { HttpClient } from '@angular/common/http';
import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';

/** Above the sign-in and sign-up forms: the logo, back to the home page. */
export const AUTH_BRAND = `
  <a class="brand" routerLink="/" aria-label="Accueil">
    <span class="logo"><mat-icon>explore</mat-icon></span>
    <span class="brand-text"><span class="brand-name">Orientation</span><span class="brand-sub">Stages et emplois</span></span>
  </a>`;

export const AUTH_BACK = `<a class="back" routerLink="/"><mat-icon>arrow_back</mat-icon> Découvrir la plateforme</a>`;

@Component({
  selector: 'app-login',
  imports: [FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="screen">
      ${AUTH_BRAND}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); submit()">
          <p class="boarding">Embarquement</p>
          <h2>Connexion</h2>
          <p class="lead">Content de te revoir.</p>
          @if (googleOn()) {
            <a class="google" [href]="'/api/auth/google/start?suite=' + encode(suite())"><svg class="g" viewBox="0 0 48 48" aria-hidden="true"><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z"/></svg><span>Continuer avec Google</span></a>
            <div class="or"><span>ou avec ton e-mail</span></div>
          }
          @if (google() === 'echec') { <div class="notice bad" role="alert"><mat-icon>gpp_maybe</mat-icon><span><b class="lbl">Google</b>La connexion avec Google n'a pas abouti : réessaie, ou utilise ton e-mail.</span></div> }
          @if (error()) { <div class="notice bad" role="alert"><mat-icon>gpp_maybe</mat-icon><span><b class="lbl">Embarquement refusé</b>{{ error() }}</span></div> }
          <mat-form-field appearance="outline">
            <mat-label>Adresse e-mail</mat-label>
            <input matInput type="email" name="email" autocomplete="email" required [(ngModel)]="email">
            <mat-icon matPrefix>mail</mat-icon>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Mot de passe</mat-label>
            <input matInput [type]="show() ? 'text' : 'password'" name="password" autocomplete="current-password" required [(ngModel)]="password">
            <mat-icon matPrefix>lock</mat-icon>
            <button mat-icon-button matSuffix type="button" (click)="show.set(!show())" [attr.aria-label]="show() ? 'Masquer' : 'Afficher'">
              <mat-icon>{{ show() ? 'visibility_off' : 'visibility' }}</mat-icon></button>
          </mat-form-field>
          <a class="forgot" routerLink="/mot-de-passe-oublie">Mot de passe oublié ?</a>
          <button mat-flat-button type="submit" [disabled]="busy() || !email || !password">Se connecter</button>
          <p class="switch">Pas encore de compte ? <a [routerLink]="['/inscription']" [queryParams]="{ suite: suite() }">Créer un compte</a></p>
        </form>
      </div>
      ${AUTH_BACK}
    </div>`,
  styleUrl: './auth.scss',
})
export class LoginPage {
  /** Shown only when the server has a Google client configured. */
  protected readonly googleOn = signal(false);
  protected encode(path: string) { return encodeURIComponent(path || '/profil'); }
  constructor() {
    inject(HttpClient).get<{ enabled: boolean }>('/api/auth/google/enabled').subscribe({ next: r => this.googleOn.set(r.enabled), error: () => undefined });
  }
  private auth = inject(Auth);
  private router = inject(Router);
  readonly suite = input<string>('/profil');
  readonly google = input<string>('');
  protected email = '';
  protected password = '';
  protected readonly show = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal('');

  protected submit() {
    this.busy.set(true);
    this.error.set('');
    this.auth.login(this.email, this.password).subscribe({
      next: () => this.router.navigateByUrl(this.suite() || '/profil'),
      error: e => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }
}
