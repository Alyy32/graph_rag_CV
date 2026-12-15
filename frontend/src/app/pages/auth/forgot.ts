import { HttpClient } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';

import { errorText } from '../../core/api';
import { AUTH_BACK, AUTH_BRAND } from './login';

/** "Mot de passe oublié": a single-use link by e-mail, the same answer whether the account exists or not. */
@Component({
  selector: 'app-forgot',
  imports: [FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="screen">
      ${AUTH_BRAND}
      <div class="form-side">
        <form class="card" (submit)="$event.preventDefault(); send()">
          <p class="boarding">Signal de détresse</p>
          <h2>Mot de passe oublié</h2>
          @if (!sent()) {
            <p class="lead">Donne l'adresse de ton compte : on t'envoie un code à 6 chiffres pour en choisir un nouveau.</p>
            @if (error()) { <div class="notice bad" role="alert"><mat-icon>gpp_maybe</mat-icon><span><b class="lbl">Envoi impossible</b>{{ error() }}</span></div> }
            <mat-form-field appearance="outline">
              <mat-label>Adresse e-mail</mat-label>
              <input matInput type="email" name="email" autocomplete="email" required [(ngModel)]="email">
              <mat-icon matPrefix>mail</mat-icon>
            </mat-form-field>
            <button mat-flat-button type="submit" [disabled]="busy() || !email">Envoyer le lien</button>
          } @else {
            <div class="notice ok"><mat-icon>mark_email_read</mat-icon>
              <span>Si un compte existe avec <strong>{{ email }}</strong>, un code vient de partir. Il est valable 15 minutes
                et ne marche qu'une fois. Pense à regarder dans les indésirables.</span></div>
            <button mat-flat-button type="button" (click)="next()">J'ai le code</button>
          }
          <p class="switch"><a routerLink="/connexion">Retour à la connexion</a></p>
        </form>
      </div>
      ${AUTH_BACK}
    </div>`,
  styleUrl: './auth.scss',
})
export class ForgotPage {
  private http = inject(HttpClient);
  private router = inject(Router);
  protected email = '';
  protected readonly busy = signal(false);
  protected readonly sent = signal(false);
  protected readonly error = signal('');

  /** The code page, with the address already filled in. */
  protected next() { this.router.navigate(['/reinitialiser'], { queryParams: { email: this.email.trim() } }); }

  protected send() {
    this.busy.set(true);
    this.error.set('');
    this.http.post('/api/auth/forgot', { email: this.email.trim() }).subscribe({
      next: () => { this.busy.set(false); this.sent.set(true); },
      error: e => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }
}
