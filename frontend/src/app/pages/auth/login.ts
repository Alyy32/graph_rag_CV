import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';
import { LinkedInButton } from '../../shared/linkedin-button';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';

export const AUTH_SIDE = `
  <div class="side">
    <div class="brand"><span class="logo"><mat-icon>explore</mat-icon></span> Orientation · stages et emplois</div>
    <h1>De ton CV à ta candidature, en quatre étapes</h1>
    <p>La plateforme lit ton CV, te montre ce que tu sais faire et ce qui manque pour le métier que tu vises,
      puis les entreprises où postuler — et suit tes candidatures jusqu'à la réponse.</p>
    <ol class="points">
      <li><span class="n">1</span> <span><strong>Ton CV</strong> — déposé une fois, mis en forme si tu veux</span></li>
      <li><span class="n">2</span> <span><strong>Tes atouts</strong> — ce que ton expérience prouve, ce qui manque</span></li>
      <li><span class="n">3</span> <span><strong>Où postuler</strong> — les entreprises de ton domaine, les plus proches d'abord</span></li>
      <li><span class="n">4</span> <span><strong>Tes candidatures</strong> — la lettre, l'envoi, les relances</span></li>
    </ol>
    <p class="promise"><mat-icon>verified</mat-icon> Rien d'inventé : chaque résultat dit d'où il vient.</p>
  </div>`;

@Component({
  selector: 'app-login',
  imports: [FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule, LinkedInButton],
  template: `
    <div class="screen">
      ${AUTH_SIDE}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); submit()">
          <h2>Connexion</h2>
          <p class="lead">Content de te revoir.</p>
          @if (erreur() === 'linkedin') {
            <div class="notice bad"><mat-icon>error</mat-icon>La connexion avec LinkedIn n'a pas abouti. Réessaie, ou connecte-toi avec ton e-mail.</div>
          }
          @if (error()) { <div class="notice bad"><mat-icon>error</mat-icon>{{ error() }}</div> }
          <app-linkedin-button [suite]="suite()" />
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
    </div>`,
  styleUrl: './auth.scss',
})
export class LoginPage {
  private auth = inject(Auth);
  private router = inject(Router);
  readonly suite = input<string>('/profil');
  readonly erreur = input<string>('');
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
