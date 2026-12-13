import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { Router, RouterLink } from '@angular/router';

import { AccountSync } from '../../core/account-sync';
import { Api, errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { Objective } from '../../core/models';
import { Profile } from '../../core/profile';
import { TargetJob } from '../../shared/target-job';
import { CV_TABS, SectionTabs } from '../../shared/section-tabs';

@Component({
  selector: 'app-profile',
  imports: [SectionTabs, FormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule,
    MatInputModule, MatProgressBarModule, MatSnackBarModule, MatSlideToggleModule, TargetJob],
  templateUrl: './profile.html',
  styleUrl: './profile.scss',
})
export class ProfilePage {
  protected readonly tabs = CV_TABS;
  protected readonly profile = inject(Profile);
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  protected readonly auth = inject(Auth);
  private sync = inject(AccountSync);
  private router = inject(Router);
  protected readonly confirmDelete = signal(false);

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

  protected readonly reading = signal(false);
  protected readonly note = signal('');
  protected readonly dragging = signal(false);

  protected readonly steps = [
    { path: '/metiers', icon: 'work', title: 'Tes expériences, en métiers ESCO',
      text: 'Chaque poste de ton CV relié à l’un des 3 039 métiers européens, avec une confiance calibrée.' },
    { path: '/competences', icon: 'psychology', title: 'Ce que tu sais faire, ce qui te manque',
      text: 'Les compétences de ton CV comparées à ton métier visé, y compris celles que ton expérience démontre.' },
    { path: '/entreprises', icon: 'apartment', title: 'Les entreprises de ton domaine',
      text: 'Vingt entreprises par lot, avec l’adresse qu’elles publient et une lettre écrite pour chacune.' },
    { path: '/candidatures', icon: 'outgoing_mail', title: 'Le suivi de tes candidatures',
      text: 'Qui a répondu, qui relancer et quand.' },
  ];

  protected onFile(event: Event) {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (file) this.read(file);
    (event.target as HTMLInputElement).value = '';
  }

  protected onDrop(event: DragEvent) {
    event.preventDefault();
    this.dragging.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file) this.read(file);
  }

  private read(file: File) {
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      this.snack.open('Choisis un fichier PDF.', 'OK', { duration: 4000 });
      return;
    }
    this.reading.set(true);
    this.api.readPdf(file).subscribe({
      next: result => {
        this.reading.set(false);
        if (!result.text.trim()) {
          this.note.set('Aucun texte lisible : ce PDF est sans doute scanné. Colle le texte de ton CV ci-dessous.');
          return;
        }
        this.profile.cvText.set(result.text);
        this.profile.titles.set(result.titles);
        this.profile.fileName.set(file.name);
        this.profile.occupations.set(null);
        this.profile.skills.set(null);
        this.note.set(result.note);
        this.useObjective(result.objective);
      },
      error: error => {
        this.reading.set(false);
        this.snack.open(errorText(error), 'OK', { duration: 6000 });
      },
    });
  }

  /** After pasting: read the objective sentence, once the student leaves the box. */
  protected readObjective() {
    if (!this.profile.hasCv()) return;
    this.api.objective(this.profile.cvText()).subscribe({
      next: r => {
        // a pasted CV has no PDF reading: its job titles come from the same text
        if (!this.profile.fileName() && r.titles?.length) this.profile.titles.set(r.titles);
        this.useObjective(r.objective);
      },
      error: () => undefined,
    });
  }

  /** Prefill the target from the CV -- unless the student already typed their own. */
  private useObjective(objective: Objective | null) {
    const previous = this.profile.objective();
    this.profile.objective.set(objective);
    if (!objective?.job) return;
    const typedByHand = this.profile.targetJob().trim() && this.profile.targetJob() !== previous?.job;
    if (!typedByHand) {
      this.profile.targetUri.set(null);
      this.profile.targetJob.set(objective.job);
    }
  }

  protected aim(job: string) {
    this.profile.targetUri.set(null);
    this.profile.targetJob.set(job);
  }

  protected clear() {
    this.profile.clear();
    this.note.set('');
    this.snack.open('Profil effacé de ce navigateur.', undefined, { duration: 3000 });
  }
}
