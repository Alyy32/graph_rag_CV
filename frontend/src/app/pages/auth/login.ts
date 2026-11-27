import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';

export const AUTH_SIDE = `
  <div class="side">
    <div class="brand"><span class="logo"><mat-icon>hub</mat-icon></span> Orientation GraphRAG</div>
    <h1>Ton CV, relu par un graphe de 3 039 métiers</h1>
    <p>Trouve ton métier, ce qui te manque, les entreprises de ton domaine — et suis tes candidatures jusqu'à la réponse.</p>
    <ul class="points">
      <li><mat-icon>work</mat-icon> Tes expériences reliées aux métiers européens (ESCO)</li>
      <li><mat-icon>psychology</mat-icon> Les compétences que ton expérience démontre</li>
      <li><mat-icon>apartment</mat-icon> Des entreprises de ton secteur, avec une lettre pour chacune</li>
      <li><mat-icon>verified</mat-icon> Rien d'inventé : chaque résultat dit d'où il vient</li>
    </ul>
  </div>`;

@Component({
  selector: 'app-login',
  imports: [FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="screen">
      ${AUTH_SIDE}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); submit()">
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
