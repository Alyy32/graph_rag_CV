import { Component, ElementRef, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';

import { Api, errorText } from '../../core/api';
import { MarkdownPipe } from '../../core/markdown';
import { Profile } from '../../core/profile';
import { Feedback } from '../../shared/feedback';
import { NeedProfile } from '../../shared/need-profile';

@Component({
  selector: 'app-advisor',
  imports: [FormsModule, MatButtonModule, MatIconModule, MatProgressBarModule, MarkdownPipe,
    Feedback, NeedProfile],
  templateUrl: './advisor.html',
  styleUrl: './advisor.scss',
})
export class AdvisorPage {
  protected readonly profile = inject(Profile);
  private api = inject(Api);
  private thread = viewChild<ElementRef<HTMLElement>>('thread');

  protected readonly question = signal('');
  protected readonly thinking = signal(false);
  protected readonly step = signal('');
  protected readonly seconds = signal(0);

  constructor() {
    // sent here by the copilot with a question: ask it straight away (it needs the CV)
    const sent = history.state?.question as string | undefined;
    if (sent && this.profile.hasCv()) queueMicrotask(() => this.ask(sent));
    else if (sent) this.question.set(sent);
  }

  protected suggestions() {
    const job = this.profile.targetJob() || 'data scientist';
    const dep = this.profile.departement();
    return [
      `Quelles compétences me manquent pour devenir ${job} ?`,
      dep ? `Quelles entreprises du ${dep} pourraient m'accueillir en stage de ${job} ?`
          : `Quelles entreprises pourraient m'accueillir en stage de ${job} ?`,
      `Qu'est-ce que mon expérience démontre que je n'ai pas écrit ?`,
    ];
  }

  protected ask(text = this.question()) {
    const question = text.trim();
    if (!question || this.thinking()) return;
    this.question.set('');
    this.profile.chat.update(c => [...c, { role: 'user', text: question }]);
    this.thinking.set(true);
    this.scroll();
    this.api.ask(this.profile.cvText(), question).subscribe({
      next: job => {
        this.step.set(job.progress.step ?? '');
        this.seconds.set(Math.round(job.seconds));
        if (job.status === 'done' && job.result) {
          const answer = job.result;
          this.profile.chat.update(c => [...c, { role: 'assistant', text: answer.answer, answer }]);
        } else if (job.status === 'error') {
          this.profile.chat.update(c => [...c, { role: 'assistant', text: '', error: job.error ?? 'échec' }]);
        }
        if (job.status !== 'running') { this.thinking.set(false); this.scroll(); }
      },
      error: e => {
        this.thinking.set(false);
        this.profile.chat.update(c => [...c, { role: 'assistant', text: '', error: errorText(e) }]);
      },
    });
  }

  /** Enter sends, Shift+Enter starts a new line. */
  protected onEnter(event: KeyboardEvent) {
    if (event.shiftKey) return;
    event.preventDefault();
    this.ask();
  }

  protected clear() { this.profile.chat.set([]); }

  private scroll() {
    setTimeout(() => this.thread()?.nativeElement.scrollTo({ top: 1e9, behavior: 'smooth' }), 50);
  }
}
