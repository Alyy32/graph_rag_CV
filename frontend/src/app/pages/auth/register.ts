import { Component, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';
import { LinkedInButton } from '../../shared/linkedin-button';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { AUTH_SIDE } from './login';

@Component({
  selector: 'app-register',
  imports: [FormsModule, RouterLink, MatButtonModule, MatCheckboxModule, MatFormFieldModule, MatIconModule, MatInputModule, LinkedInButton],
  template: `
    <div class="screen">
      ${AUTH_SIDE}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); submit()">
          <h2>Créer ton compte</h2>
          <p class="lead">Ton profil et tes candidatures te suivent d'un ordinateur à l'autre.</p>
          <app-linkedin-button [suite]="suite()" />
          @if (error()) { <div class="notice bad"><mat-icon>error</mat-icon>{{ error() }}</div> }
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
            Garder mon CV dans mon compte
          </mat-checkbox>
          <span class="consent"><span class="small">Pour le retrouver sur un autre ordinateur. Sinon, il reste
            seulement dans ce navigateur. Tu peux changer d'avis à tout moment.</span></span>
          <p class="small notice-text">Pour l'analyse de ton CV, les conseils et les lettres, des extraits de ton CV
            et tes messages sont traités par le modèle NVIDIA Nemotron (API de NVIDIA). Tu peux supprimer ton compte
            et toutes tes données à tout moment. <a routerLink="/confidentialite" target="_blank">Confidentialité et sources</a></p>
          <button mat-flat-button type="submit" [disabled]="busy() || !email || !strongEnough()">Créer mon compte</button>
          <p class="switch">Déjà un compte ? <a [routerLink]="['/connexion']" [queryParams]="{ suite: suite() }">Se connecter</a></p>
        </form>
      </div>
    </div>`,
  styleUrl: './auth.scss',
  styles: [`mat-hint.ok { color: var(--ok); } .notice-text { color: var(--mat-sys-on-surface-variant); margin: 4px 0 10px; }`],
})
export class RegisterPage {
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
