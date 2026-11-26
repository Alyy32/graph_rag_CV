import { DatePipe, KeyValuePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { Api, errorText } from '../../core/api';
import { InternshipOffer } from '../../core/models';
import { Profile } from '../../core/profile';
import { Status } from '../../core/status';
import { TargetJob } from '../../shared/target-job';

const SOURCES: Record<string, string> = {
  france_travail: 'France Travail', jsonld: 'site de l’entreprise', greenhouse: 'Greenhouse',
  lever: 'Lever', ashby: 'Ashby', recruitee: 'Recruitee', smartrecruiters: 'SmartRecruiters',
};

@Component({
  selector: 'app-offers',
  imports: [FormsModule, DatePipe, KeyValuePipe, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressBarModule, MatTooltipModule, TargetJob],
  templateUrl: './offers.html',
  styleUrl: './offers.scss',
})
export class OffersPage {
  protected readonly profile = inject(Profile);
  protected readonly status = inject(Status);
  private api = inject(Api);
  private snack = inject(MatSnackBar);

  protected readonly searching = signal(false);
  protected readonly step = signal('');
  protected readonly seconds = signal(0);
  protected readonly error = signal('');
  protected readonly kind = signal<'tous' | 'stage' | 'alternance'>('tous');
  protected readonly applied = signal<Set<string>>(new Set());

  protected readonly shown = computed(() => {
    const all = this.profile.offers()?.offers ?? [];
    return this.kind() === 'tous' ? all : all.filter(o => o.kind === this.kind());
  });

  protected source(s: string) { return SOURCES[s] ?? s; }

  protected search() {
    if (!this.profile.targetUri()) {
      this.snack.open('Précise ton métier visé : il ne correspond encore à aucun métier.', 'OK', { duration: 5000 });
      return;
    }
    this.searching.set(true);
    this.error.set('');
    this.api.searchOffers(this.profile.targetJob(), this.profile.departement(), this.profile.targetUri()).subscribe({
      next: job => {
        this.step.set(job.progress.step ?? '');
        this.seconds.set(Math.round(job.seconds));
        if (job.status === 'done' && job.result) this.profile.offers.set(job.result);
        if (job.status === 'error') this.error.set(job.error ?? 'échec');
        if (job.status !== 'running') this.searching.set(false);
      },
      error: e => { this.searching.set(false); this.error.set(errorText(e)); },
    });
  }

  protected markApplied(offer: InternshipOffer) {
    this.api.addOfferApplication(offer, this.profile.targetJob().trim()).subscribe({
      next: () => {
        this.applied.update(s => new Set(s).add(offer.url));
        this.snack.open('Ajoutée à tes candidatures.', 'OK', { duration: 3500 });
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }
}
