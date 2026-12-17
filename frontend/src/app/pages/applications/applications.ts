import { DatePipe, PercentPipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';

import { Api, errorText, openMail } from '../../core/api';
import { Application, ApplicationsView, AppStatus, STATUSES } from '../../core/models';
import { Celebrate } from '../../core/celebrate';
import { Profile } from '../../core/profile';
import { InterviewDialog } from './interview-dialog';

const TONE: Record<AppStatus, string> = {
  'envoyée': '', 'relancée': 'primary', 'entretien': 'ok', 'offre': 'ok', 'refus': 'bad', 'abandonnée': '',
};

@Component({
  selector: 'app-applications',
  imports: [FormsModule, DatePipe, PercentPipe, RouterLink, MatButtonModule, MatDialogModule, MatFormFieldModule,
    MatIconModule, MatInputModule, MatSelectModule, MatTableModule, MatTooltipModule],
  templateUrl: './applications.html',
  styleUrl: './applications.scss',
})
export class ApplicationsPage {
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  private dialog = inject(MatDialog);
  private profile = inject(Profile);
  private celebrate = inject(Celebrate);

  /** Questions likely at the interview, answers drawn from the CV, the company from its site. */
  protected prepare(a: Application) {
    if (!this.profile.hasCv()) {
      this.snack.open('La préparation part de ton CV : ajoute-le à l’étape 1.', 'OK', { duration: 5000 });
      return;
    }
    this.dialog.open(InterviewDialog, {
      data: { id: a.id, name: a.display_name, targetJob: a.target_job, cvText: this.profile.cvText() },
      width: '820px', maxWidth: '96vw', autoFocus: false,
    });
  }

  protected readonly statuses = STATUSES;
  protected readonly view = signal<ApplicationsView | null>(null);
  protected readonly filter = signal<AppStatus | 'toutes' | 'à relancer'>('toutes');
  protected readonly selectedId = signal<string | null>(null);
  protected readonly newStatus = signal<AppStatus | null>(null);
  protected readonly note = signal('');
  protected readonly confirmRemove = signal(false);
  protected readonly columns = ['company', 'job', 'sent', 'status', 'follow'];

  protected readonly search = signal('');
  protected readonly period = signal(0);
  protected readonly sort = signal<'recent' | 'ancien' | 'nom'>('recent');
  protected readonly items = computed(() => {
    const f = this.filter();
    const q = this.search().trim().toLowerCase();
    const since = this.period() ? Date.now() - this.period() * 864e5 : 0;
    const list = (this.view()?.items ?? []).filter(i =>
      (f === 'toutes' || (f === 'à relancer' ? i.due : i.status === f))
      && (!since || new Date(i.sent).getTime() >= since)
      && (!q || [i.display_name, i.target_job, i.city, i.email].join(' ').toLowerCase().includes(q)));
    const by = this.sort();
    return [...list].sort((x, y) => by === 'nom' ? x.display_name.localeCompare(y.display_name)
      : (by === 'ancien' ? 1 : -1) * (new Date(x.sent).getTime() - new Date(y.sent).getTime()));
  });
  protected readonly selected = computed(() =>
    this.view()?.items.find(i => i.id === this.selectedId()) ?? null);

  constructor() { this.load(); }

  protected tone(status: AppStatus) { return TONE[status]; }

  protected load(keep?: string) {
    this.api.applications().subscribe({
      next: view => {
        this.view.set(view);
        const id = keep ?? this.selectedId();
        if (id && !view.items.some(i => i.id === id)) this.selectedId.set(null);
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected select(item: Application) {
    this.selectedId.set(item.id);
    this.newStatus.set(item.status);
    this.note.set('');
    this.confirmRemove.set(false);
  }

  protected save() {
    const item = this.selected();
    const status = this.newStatus();
    if (!item || !status) return;
    this.api.updateApplication(item.id, status, this.note()).subscribe({
      next: () => {
        this.note.set(''); this.load(item.id);
        if (status === 'entretien') this.celebrate.once('interview', item.id);
        else if (status === 'offre') this.celebrate.once('offer', item.id);
        else this.snack.open('Statut mis à jour.', undefined, { duration: 2500 });
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected followUp() {
    const item = this.selected();
    if (!item?.follow_up_mailto) return;
    openMail(item.follow_up_mailto);
    this.api.followUp(item.id).subscribe({
      next: () => { this.load(item.id); this.snack.open('Relance notée.', undefined, { duration: 2500 }); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected remove() {
    const item = this.selected();
    if (!item) return;
    if (!this.confirmRemove()) { this.confirmRemove.set(true); return; }
    this.api.removeApplication(item.id).subscribe(() => {
      this.selectedId.set(null);
      this.load();
      this.snack.open('Retirée du suivi.', undefined, { duration: 2500 });
    });
  }
}
