import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatIconModule } from '@angular/material/icon';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Router, RouterLink } from '@angular/router';

import { AccountSync } from '../../core/account-sync';
import { Api, errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { MailStatus } from '../../core/models';
import { Profile } from '../../core/profile';

/**
 * Mon compte: who the student is on the platform. The profile photo goes into their CVs by itself
 * (each CV can still have its own, in the CV editor); the name, the password, the mailbox, what is
 * kept, and deleting everything.
 */
@Component({
  selector: 'app-account',
  imports: [DatePipe, FormsModule, MatIconModule, MatSlideToggleModule, RouterLink],
  template: `
<div class="page narrow">
  <header class="page-head">
    <div>
      <span class="step-label">Mon compte</span>
      <h1>Ton profil</h1>
      <p>Ta photo, ton nom, ta connexion et tes données : tout se règle ici.</p>
    </div>
  </header>

  <!-- the photo -->
  <section class="panel photo-panel">
    <div class="photo-box" [class.empty]="!auth.photo()">
      @if (auth.photo()) { <img [src]="auth.photo()" alt="Ta photo de profil"> }
      @else { <span class="initial">{{ initial() }}</span> }
    </div>
    <div class="photo-text">
      <h2>Photo de profil</h2>
      @if (auth.photo()) {
        <p>Elle est placée dans tes CV qui n'avaient pas de photo, et dans chaque nouveau CV. Un CV peut garder
          sa propre photo : change-la dans l'éditeur de ce CV.</p>
      } @else {
        <p>Ajoute une photo : elle se place toute seule dans tes CV. En France elle n'est pas obligatoire, mais
          un visage souriant et net aide souvent pour un stage.</p>
      }
      <div class="acts">
        <button type="button" class="go" (click)="file.click()" [disabled]="busy()">
          <mat-icon>add_a_photo</mat-icon> {{ auth.photo() ? 'Changer de photo' : 'Ajouter une photo' }}</button>
        @if (auth.photo()) {
          <button type="button" class="plain" (click)="everywhere()" [disabled]="busy()">
            <mat-icon>select_all</mat-icon> Mettre dans tous mes CV</button>
          <button type="button" class="plain bad" (click)="removePhoto()" [disabled]="busy()">
            <mat-icon>hide_image</mat-icon> Retirer</button>
        }
      </div>
      <input #file type="file" accept="image/*" hidden (change)="setPhoto(file)">
    </div>
  </section>

  <!-- who -->
  <section class="panel">
    <h2><mat-icon>badge</mat-icon> Identité</h2>
    <label class="field">Nom affiché
      <input [ngModel]="name()" (ngModelChange)="name.set($event)" maxlength="80" placeholder="Prénom Nom"></label>
    <div class="row">
      <span class="small muted">{{ auth.user()?.email }} · inscrit le {{ auth.user()?.created_at | date:'dd/MM/yyyy' }}
        @if (auth.user()?.google) { · connexion Google }</span>
      <span class="spacer"></span>
      <button type="button" class="go" (click)="saveName()" [disabled]="busy() || name().trim() === (auth.user()?.name || '')">
        <mat-icon>check</mat-icon> Enregistrer</button>
    </div>
  </section>

  <!-- password -->
  <section class="panel">
    <h2><mat-icon>key</mat-icon> {{ auth.user()?.has_password ? 'Mot de passe' : 'Ajouter un mot de passe' }}</h2>
    @if (!auth.user()?.has_password) {
      <p class="small muted">Tu te connectes avec Google. Un mot de passe te permet aussi de te connecter avec ton adresse.</p>
    }
    <div class="pw">
      @if (auth.user()?.has_password) {
        <label class="field">Mot de passe actuel
          <input type="password" autocomplete="current-password" [ngModel]="current()" (ngModelChange)="current.set($event)"></label>
      }
      <label class="field">Nouveau mot de passe
        <input type="password" autocomplete="new-password" [ngModel]="next()" (ngModelChange)="next.set($event)"
               placeholder="8 caractères au moins"></label>
    </div>
    <div class="row">
      <span class="small muted">Tes autres sessions seront fermées.</span>
      <span class="spacer"></span>
      <button type="button" class="go" (click)="savePassword()" [disabled]="busy() || next().length < 8">
        <mat-icon>lock_reset</mat-icon> Changer</button>
    </div>
  </section>

  <!-- mailbox and data -->
  <section class="panel">
    <h2><mat-icon>forward_to_inbox</mat-icon> Boîte mail et données</h2>
    <div class="row">
      <span>{{ mail()?.connected ? 'Boîte connectée : ' + mail()!.address : 'Aucune boîte connectée' }}</span>
      <span class="spacer"></span>
      <a routerLink="/messagerie" class="plain"><mat-icon>settings</mat-icon> Gérer dans la Messagerie</a>
    </div>
    @if (profile.hasCv()) {
      <div class="row">
        <span class="small"><mat-icon class="tiny">description</mat-icon> CV analysé : {{ profile.fileName() || 'CV collé' }}
          @if (profile.targetJob()) { · {{ profile.targetJob() }} }</span>
        <span class="spacer"></span>
        <a routerLink="/profil" class="plain"><mat-icon>edit</mat-icon> Mon CV</a>
      </div>
    }
    <div class="row">
      <mat-slide-toggle [checked]="!!auth.user()?.keep_cv" (change)="setKeepCv($event.checked)">
        Garder mon CV dans mon compte</mat-slide-toggle>
      <span class="small muted">{{ auth.user()?.keep_cv ? 'Tu le retrouves sur tous tes appareils.' : 'Il reste seulement dans ce navigateur.' }}</span>
    </div>
  </section>

  <!-- leaving -->
  <section class="panel danger">
    <h2><mat-icon>delete_forever</mat-icon> Supprimer mon compte</h2>
    <p class="small muted">Efface ton profil, tes CV, ta photo, tes candidatures, l'accès à ta boîte mail et ton historique.
      C'est définitif.</p>
    <button type="button" class="plain bad" (click)="deleteAccount()">
      <mat-icon>delete_forever</mat-icon> {{ confirmDelete() ? 'Oui, tout supprimer définitivement' : 'Supprimer mon compte' }}</button>
    @if (confirmDelete()) { <button type="button" class="plain" (click)="confirmDelete.set(false)">Annuler</button> }
  </section>
</div>`,
  styles: `
    .page.narrow { max-width: 820px; }
    .panel { display: block; }
    h2 { display: flex; align-items: center; gap: 8px; font-family: var(--display); font-size: 18px; margin: 0 0 12px; }
    h2 mat-icon { color: var(--signal); }
    .photo-panel { display: flex; gap: 24px; align-items: center; }
    .photo-box { flex: none; width: 128px; height: 128px; border-radius: 50%; overflow: hidden; display: grid; place-items: center;
      border: 3px solid var(--card-bg); box-shadow: 0 0 0 2px var(--signal), 5px 5px 0 color-mix(in srgb, var(--signal) 35%, transparent);
      background: color-mix(in srgb, var(--signal) 14%, var(--card-bg)); }
    .photo-box img { width: 100%; height: 100%; object-fit: cover; }
    .initial { font-family: var(--display); font-size: 44px; color: var(--signal-text); }
    .photo-text h2 { margin-bottom: 6px; }
    .photo-text p { margin: 0 0 12px; color: var(--ink-soft); max-width: 520px; }
    .acts, .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .row { margin-top: 12px; }
    .spacer { flex: 1; }
    .field { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; font-weight: 600; color: var(--ink-soft); }
    .field input { font: inherit; font-size: 14.5px; font-weight: 400; padding: 9px 11px; border-radius: 7px; border: 1px solid var(--rule);
      background: var(--field-bg); color: var(--ink); }
    .pw { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    .go, .plain { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 8px; font: inherit; font-size: 13.5px;
      font-weight: 600; cursor: pointer; text-decoration: none; }
    .go { border: 0; background: var(--btn-bg); color: var(--btn-fg); box-shadow: 3px 3px 0 var(--btn-shadow); }
    .go:disabled, .plain:disabled { opacity: .5; cursor: default; box-shadow: none; }
    .plain { border: 1px solid var(--rule); background: var(--card-bg); color: var(--ink); }
    .plain.bad { color: var(--bad); border-color: color-mix(in srgb, var(--bad) 40%, transparent); }
    .go mat-icon, .plain mat-icon { font-size: 18px; width: 18px; height: 18px; }
    mat-icon.tiny { font-size: 15px; width: 15px; height: 15px; vertical-align: -3px; }
    .danger { border-color: color-mix(in srgb, var(--bad) 35%, var(--rule)); }
    .danger h2 mat-icon { color: var(--bad); }
    @media (max-width: 640px) { .photo-panel { flex-direction: column; text-align: center; } .acts { justify-content: center; } .pw { grid-template-columns: 1fr; } }
  `,
})
export class AccountPage {
  protected readonly auth = inject(Auth);
  protected readonly profile = inject(Profile);
  private api = inject(Api);
  private sync = inject(AccountSync);
  private router = inject(Router);
  private snack = inject(MatSnackBar);

  protected readonly busy = signal(false);
  protected readonly name = signal(this.auth.user()?.name ?? '');
  protected readonly current = signal('');
  protected readonly next = signal('');
  protected readonly confirmDelete = signal(false);
  protected readonly mail = signal<MailStatus | null>(null);

  constructor() {
    this.api.mailStatus().subscribe({ next: s => this.mail.set(s), error: () => {} });
  }

  protected initial() { return (this.auth.user()?.name || this.auth.user()?.email || '?')[0].toUpperCase(); }

  private done(message: string) { this.busy.set(false); this.snack.open(message, undefined, { duration: 3500 }); }
  private failed(e: unknown) { this.busy.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); }

  protected setPhoto(input: HTMLInputElement) {
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.busy.set(true);
    this.auth.setPhoto(file).subscribe({
      next: r => this.done(r.resumes_updated ? `Photo enregistrée et placée dans ${r.resumes_updated} CV.` : 'Photo enregistrée.'),
      error: e => this.failed(e),
    });
  }

  protected everywhere() {
    this.busy.set(true);
    this.auth.photoEverywhere().subscribe({
      next: r => this.done(`Photo placée dans ${r.resumes_updated} CV.`),
      error: e => this.failed(e),
    });
  }

  protected removePhoto() {
    this.busy.set(true);
    this.auth.removePhoto().subscribe({
      next: r => this.done(r.resumes_updated ? `Photo retirée de ton profil et de ${r.resumes_updated} CV.` : 'Photo retirée.'),
      error: e => this.failed(e),
    });
  }

  protected saveName() {
    this.busy.set(true);
    this.auth.rename(this.name().trim()).subscribe({ next: () => this.done('Nom enregistré.'), error: e => this.failed(e) });
  }

  protected savePassword() {
    this.busy.set(true);
    this.auth.changePassword(this.current(), this.next()).subscribe({
      next: () => { this.current.set(''); this.next.set(''); this.done('Mot de passe changé. Tes autres sessions sont fermées.'); },
      error: e => this.failed(e),
    });
  }

  protected setKeepCv(keep: boolean) {
    this.sync.setKeepCv(keep).subscribe({
      next: () => {
        const user = this.auth.user();
        if (user) this.auth.user.set({ ...user, keep_cv: keep });
        this.snack.open(keep ? 'Ton CV est gardé dans ton compte.' : 'Ton CV a été retiré de ton compte.', undefined, { duration: 3500 });
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected deleteAccount() {
    if (!this.confirmDelete()) { this.confirmDelete.set(true); return; }
    this.auth.deleteAccount().subscribe({
      next: () => { this.sync.forget(); this.router.navigate(['/inscription']); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }
}
