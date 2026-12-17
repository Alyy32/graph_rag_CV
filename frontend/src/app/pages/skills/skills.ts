import { PercentPipe } from '@angular/common';
import { Component, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { Api, errorText } from '../../core/api';
import { GapItem } from '../../core/models';
import { Profile } from '../../core/profile';
import { Feedback } from '../../shared/feedback';
import { NeedProfile } from '../../shared/need-profile';
import { TargetJob } from '../../shared/target-job';
import { STRENGTH_TABS, SectionTabs } from '../../shared/section-tabs';

@Component({
  selector: 'app-skills',
  imports: [SectionTabs, FormsModule, PercentPipe, MatButtonModule, MatExpansionModule, MatFormFieldModule,
    MatIconModule, MatInputModule, MatProgressBarModule, MatTooltipModule, Feedback, NeedProfile, TargetJob],
  templateUrl: './skills.html',
  styleUrl: './skills.scss',
})
export class SkillsPage {
  protected readonly tabs = STRENGTH_TABS;
  protected readonly profile = inject(Profile);
  private api = inject(Api);

  protected readonly running = signal(false);
  protected readonly step = signal('');
  protected readonly error = signal('');

  constructor() {
    // computed once per profile and target, then kept while the student moves around;
    // also starts on its own when a CV arrives on this page (the example CV button)
    effect(() => {
      if (this.profile.hasCv() && !this.profile.skills() && !untracked(this.running)) untracked(() => this.run());
    });
  }

  protected run() {
    if (!this.profile.hasCv()) return;
    this.running.set(true);
    this.error.set('');
    const target = this.profile.targetJob().trim();
    this.api.skills(this.profile.cvText(), target, this.profile.targetUri()).subscribe({
      next: job => {
        this.step.set(job.progress.step ?? '');
        if (job.status === 'done' && job.result) {
          this.profile.skills.set(job.result);
          this.profile.skillsFor.set(target);
        }
        if (job.status === 'error') this.error.set(job.error ?? 'échec');
        if (job.status !== 'running') this.running.set(false);
      },
      error: e => { this.running.set(false); this.error.set(errorText(e)); },
    });
  }

  protected because(item: GapItem): string {
    const b = item.because;
    return Array.isArray(b) ? b.join(', ') : (b ?? '');
  }

  protected ring(value: number, extra: number) {
    const a = Math.round(value * 360);
    const b = Math.round(extra * 360);
    return `conic-gradient(var(--mat-sys-primary) 0 ${a}deg, var(--mat-sys-tertiary) ${a}deg ${b}deg, var(--mat-sys-surface-container-highest) ${b}deg 360deg)`;
  }
}
