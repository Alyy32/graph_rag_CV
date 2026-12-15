import { HttpClient } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { AUTH_BACK, AUTH_BRAND } from './login';

@Component({
  selector: 'app-register',
  imports: [FormsModule, RouterLink, MatButtonModule, MatCheckboxModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="screen">
      ${AUTH_BRAND}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); submit()">
          <p class="boarding">Nouvel équipage</p>
          <h2>Créer ton compte</h2>
          <p class="lead">Ton profil et tes candidatures te suivent d'un ordinateur à l'autre.</p>
          @if (googleOn()) {
            <a class="google" [href]="'/api/auth/google/start?suite=' + encode(suite())"><svg class="g" viewBox="0 0 48 48" aria-hidden="true"><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z"/></svg><span>Continuer avec Google</span></a>
            <div class="or"><span>ou avec ton e-mail</span></div>
          }
          @if (error()) { <div class="notice bad" role="alert"><mat-icon>gpp_maybe</mat-icon><span><b class="lbl">Inscription impossible</b>{{ error() }}</span></div> }
          <mat-form-field appearance="outline">
            <mat-label>Prénom (facultatif)</mat-label>
            <input matInput name="name" autocomplete="given-name" maxlength="80" [(ngModel)]="name">
            <mat-icon matPrefix>person</mat-icon>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Adresse e-mail</mat-label>
            <input matInput type="email" name="email" autocomplete="email" required [(ngModel)]="email">
            <mat-icon matPrefix>mail</mat-icon>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Mot de passe</mat-label>
            <input matInput type="password" name="password" autocomplete="new-password" required
                   [ngModel]="password()" (ngModelChange)="password.set($event)">
            <mat-icon matPrefix>lock</mat-icon>
            <mat-hint [class.ok]="strongEnough()">{{ strongEnough() ? 'Mot de passe correct' : '8 caractères au moins' }}</mat-hint>
          </mat-form-field>
          <mat-checkbox class="consent" name="keep" [(ngModel)]="keepCv">
            Garder mon CV dans mon profil
          </mat-checkbox>
          <span class="consent"><span class="small">Pour le retrouver sur un autre ordinateur. Sinon, il reste
            seulement dans ce navigateur. Tu peux changer d'avis à tout moment.</span></span>
          <p class="small notice-text">Pour l'analyse de ton CV, les conseils et les lettres, des extraits de ton CV
            et tes messages sont traités par un service d'intelligence artificielle externe (par API). Tu peux supprimer ton compte
            et toutes tes données à tout moment. <a routerLink="/confidentialite" target="_blank">Confidentialité et sources</a></p>
          <button mat-flat-button type="submit" [disabled]="busy() || !email || !strongEnough()">Créer mon compte</button>
          <p class="switch">Déjà un compte ? <a [routerLink]="['/connexion']" [queryParams]="{ suite: suite() }">Se connecter</a></p>
        </form>
      </div>
      ${AUTH_BACK}
    </div>`,
  styleUrl: './auth.scss',
  styles: [`mat-hint.ok { color: var(--ok); } .notice-text { color: var(--mat-sys-on-surface-variant); margin: 4px 0 10px; }`],
})
export class RegisterPage {
  /** Shown only when the server has a Google client configured. */
  protected readonly googleOn = signal(false);
  protected encode(path: string) { return encodeURIComponent(path || '/profil'); }
  constructor() {
    inject(HttpClient).get<{ enabled: boolean }>('/api/auth/google/enabled').subscribe({ next: r => this.googleOn.set(r.enabled), error: () => undefined });
  }
  private auth = inject(Auth);
  private router = inject(Router);
  readonly suite = input<string>('/profil');
  protected name = '';
  protected email = '';
  protected keepCv = false;
  protected readonly password = signal('');
  protected readonly strongEnough = computed(() => this.password().length >= 8);
  protected readonly busy = signal(false);
  protected readonly error = signal('');

  protected submit() {
    this.busy.set(true);
    this.error.set('');
    this.auth.register(this.email, this.password(), this.name, this.keepCv).subscribe({
      next: () => this.router.navigateByUrl(this.suite() || '/profil'),
      error: e => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }
}
