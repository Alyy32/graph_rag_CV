import { HttpClient } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { AUTH_BACK, AUTH_BRAND } from './login';

/** The page the reset link opens: a new password, then straight into the account. */
@Component({
  selector: 'app-reset',
  imports: [FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="screen">
      ${AUTH_BRAND}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); save()">
          <p class="boarding">Nouvelle trajectoire</p>
          <h2>Nouveau mot de passe</h2>
          <p class="lead">Choisis-en un que tu n'utilises nulle part ailleurs. Toutes tes autres sessions seront fermées.</p>
          @if (!jeton()) {
            <div class="notice bad"><mat-icon>link_off</mat-icon>Ce lien est incomplet : ouvre-le depuis l'e-mail reçu.</div>
          }
          @if (error()) { <div class="notice bad" role="alert"><mat-icon>gpp_maybe</mat-icon><span><b class="lbl">Lien refusé</b>{{ error() }}</span></div> }
          <mat-form-field appearance="outline">
            <mat-label>Nouveau mot de passe</mat-label>
            <input matInput [type]="show() ? 'text' : 'password'" name="password" autocomplete="new-password" required
                   [ngModel]="password()" (ngModelChange)="password.set($event)">
            <mat-icon matPrefix>lock</mat-icon>
            <button mat-icon-button matSuffix type="button" (click)="show.set(!show())" [attr.aria-label]="show() ? 'Masquer' : 'Afficher'">
              <mat-icon>{{ show() ? 'visibility_off' : 'visibility' }}</mat-icon></button>
            <mat-hint>{{ strong() ? 'Mot de passe correct' : '8 caractères au moins' }}</mat-hint>
          </mat-form-field>
          <button mat-flat-button type="submit" [disabled]="busy() || !strong() || !jeton()">Enregistrer et me connecter</button>
          <p class="switch"><a routerLink="/mot-de-passe-oublie">Recevoir un nouveau lien</a></p>
        </form>
      </div>
      ${AUTH_BACK}
    </div>`,
  styleUrl: './auth.scss',
})
export class ResetPage {
  private http = inject(HttpClient);
  private router = inject(Router);
  private auth = inject(Auth);
  readonly jeton = input<string>('');
  protected readonly password = signal('');
  protected readonly strong = computed(() => this.password().length >= 8);
  protected readonly show = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal('');

  protected save() {
    this.busy.set(true);
    this.error.set('');
    this.http.post('/api/auth/reset', { token: this.jeton(), password: this.password() }).subscribe({
      next: async () => { await this.auth.load(); this.router.navigateByUrl('/profil'); },
      error: e => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }
}
