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
          @if (error()) { <div class="notice bad"><mat-icon>error</mat-icon>{{ error() }}</div> }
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
          <button mat-flat-button type="submit" [disabled]="busy() || !email || !password">Se connecter</button>
          <p class="switch">Pas encore de compte ? <a [routerLink]="['/inscription']" [queryParams]="{ suite: suite() }">Créer un compte</a></p>
        </form>
      </div>
      ${AUTH_BACK}
    </div>`,
  styleUrl: './auth.scss',
})
export class LoginPage {
  private auth = inject(Auth);
  private router = inject(Router);
  readonly suite = input<string>('/profil');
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
