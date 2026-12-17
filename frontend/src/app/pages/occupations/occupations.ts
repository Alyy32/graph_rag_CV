import { DecimalPipe, PercentPipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSliderModule } from '@angular/material/slider';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { Api, errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { Profile } from '../../core/profile';
import { STRENGTH_TABS, SectionTabs } from '../../shared/section-tabs';

const EXAMPLE = `Chef de cuisine | Carte renouvelée chaque jour dans un restaurant gastronomique
Développeuse data stagiaire | Pipeline de nettoyage des données de ventes et modèle de prévision
Infirmière | Surveillance post-opératoire et administration des traitements prescrits`;

@Component({
  selector: 'app-occupations',
  imports: [SectionTabs, FormsModule, DecimalPipe, PercentPipe, MatButtonModule, MatFormFieldModule, MatIconModule,
    MatInputModule, MatProgressBarModule, MatSelectModule, MatSlideToggleModule, MatSliderModule,
    MatTooltipModule],
  templateUrl: './occupations.html',
  styleUrl: './occupations.scss',
})
export class OccupationsPage {
  protected readonly tabs = STRENGTH_TABS;
  protected readonly profile = inject(Profile);
  /** The tuning (re-ranker, threshold, raw scores) is for the admin and the jury, not for students. */
  protected readonly auth = inject(Auth);
  private api = inject(Api);
  private snack = inject(MatSnackBar);

  protected readonly text = signal(this.profile.titles().join('\n') || EXAMPLE);
  protected readonly topN = signal(5);
  protected readonly reranker = signal(true);
  protected readonly threshold = signal(0.3);
  protected readonly running = signal(false);

  protected run() {
    const lines = this.text().split('\n').map(l => l.trim()).filter(Boolean);
    if (!lines.length) return;
    this.running.set(true);
    this.api.matchExperiences(lines, this.topN(), this.reranker(), this.threshold()).subscribe({
      next: r => { this.profile.occupations.set(r.results); this.running.set(false); },
      error: e => { this.running.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected useCv() { this.text.set(this.profile.titles().join('\n')); }

  protected verdictText(verdict: string, runnerUp?: string) {
    if (verdict === 'confiant') return 'Confiant';
    if (verdict === 'ambigu') return `Ambigu — aussi « ${runnerUp ?? ''} »`;
    return 'Incertain — à lire comme des pistes';
  }
}
