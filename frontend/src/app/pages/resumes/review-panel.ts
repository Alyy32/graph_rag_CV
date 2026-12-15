import { Component, computed, effect, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';

import { Api, errorText } from '../../core/api';
import { ResumeData, ResumeReview, ReviewSuggestion } from '../../core/models';

type CardState = 'open' | 'editing' | 'accepted' | 'ignored';

/**
 * The AI review of a CV: the model reads every line against a grid, proposes one change per line
 * worth it (each checked by code), asks what only the student knows, and scores each section.
 * The student accepts, edits or ignores each card; accepted ones are applied together on the CV
 * that was read.
 */
@Component({
  selector: 'app-review-panel',
  imports: [FormsModule, MatButtonModule, MatIconModule],
  templateUrl: './review-panel.html',
  styleUrl: './review-panel.scss',
})
export class ReviewPanel {
  private api = inject(Api);
  private snack = inject(MatSnackBar);

  readonly data = input<ResumeData | null>(null);
  readonly targetJob = input('');
  /** Bumped by the editor on every change that did not come from this panel. */
  readonly edits = input(0);
  readonly applied = output<ResumeData>();
  readonly ask = output<string>();

  protected readonly review = signal<ResumeReview | null>(null);
  protected readonly busy = signal(false);
  protected readonly step = signal('');
  protected readonly error = signal('');
  protected readonly state = signal<Record<string, CardState>>({});
  protected readonly answers: Record<string, string> = {};
  protected readonly asked = signal<Set<string>>(new Set());
  protected edited: Record<string, string> = {};
  private basis: ResumeData | null = null;
  private basisEdits = 0;
  private accepted: Record<string, Record<string, unknown>> = {};

  /** What the reviewer is doing, while it reads (shown in turn). */
  private readonly phases = ['Lecture de ton CV, ligne par ligne', 'Comparaison avec les compétences du métier visé',
    'Recherche du verbe, de l’outil et du résultat de chaque ligne', 'Vérification de chaque proposition'];
  private phaseTimer?: ReturnType<typeof setInterval>;

  protected readonly stale = computed(() => !!this.review() && this.edits() !== this.basisEdits);
  protected readonly overall = computed(() => {
    const s = this.review()?.scores ?? [];
    return s.length ? Math.round(s.reduce((a, x) => a + x.score, 0) / s.length * 10) : null;
  });
  protected readonly open = computed(() =>
    (this.review()?.suggestions ?? []).filter(s => ['open', 'editing'].includes(this.state()[s.id] ?? 'open')));
  protected readonly done = computed(() =>
    Object.values(this.state()).filter(v => v === 'accepted').length);

  constructor() {
    // the first time a non-empty CV is shown, the review starts by itself
    effect(() => {
      const d = this.data();
      if (d && !this.review() && !this.busy() && !this.error() && this.hasContent(d)) this.run();
    });
  }

  private hasContent(d: ResumeData) { return !!(d.experience.length || d.projects.length || d.profile.trim()); }

  protected run() {
    const d = this.data();
    if (!d || this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.basis = structuredClone(d);
    this.basisEdits = this.edits();
    this.accepted = {};
    this.edited = {};
    this.state.set({});
    let phase = 0;
    this.step.set(this.phases[0]);
    clearInterval(this.phaseTimer);
    this.phaseTimer = setInterval(() => this.step.set(this.phases[++phase % this.phases.length]), 3500);
    this.api.reviewResume(d, this.targetJob()).subscribe({
      next: job => {
        // the server's own step, when it says one (graph, review, correction round)
        if (job.progress?.step) { clearInterval(this.phaseTimer); this.step.set(job.progress.step); }
        if (job.status === 'error') { this.stop(); this.error.set(job.error ?? 'Relecture impossible.'); }
        if (job.status === 'done' && job.result) { this.stop(); this.review.set(job.result); }
      },
      error: e => { this.stop(); this.error.set(errorText(e)); },
    });
  }

  private stop() { this.busy.set(false); clearInterval(this.phaseTimer); }

  protected cardState(s: ReviewSuggestion): CardState { return this.state()[s.id] ?? 'open'; }
  private mark(id: string, value: CardState) { this.state.update(st => ({ ...st, [id]: value })); }

  protected edit(s: ReviewSuggestion) {
    this.edited[s.id] = this.edited[s.id] ?? s.after;
    this.mark(s.id, 'editing');
  }
  protected ignore(s: ReviewSuggestion) { this.mark(s.id, 'ignored'); }

  protected accept(...cards: ReviewSuggestion[]) {
    if (!this.basis || this.stale()) return;
    const before = { ...this.accepted };
    for (const s of cards) {
      const op = { ...s.operation };
      if (this.cardState(s) === 'editing' && op['op'] !== 'remove_line') op['value'] = this.edited[s.id] ?? s.after;
      this.accepted[s.id] = op;
    }
    this.api.acceptReview(this.basis, Object.values(this.accepted)).subscribe({
      next: r => {
        cards.forEach(s => this.mark(s.id, 'accepted'));
        this.applied.emit(r.data);                    // the editor does not count it as an outside edit
      },
      error: e => { this.accepted = before; this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected acceptAll() { this.accept(...this.open()); }

  protected sendAnswer(q: { id: string; about: string; line?: string; question: string }) {
    const answer = (this.answers[q.id] ?? '').trim();
    if (!answer) return;
    this.asked.update(set => new Set(set).add(q.id));
    // the line is quoted word for word: a number could be counted from 0 or from 1
    const where = q.line ? `Dans la ligne « ${q.line.replace(/\*\*/g, '')} »` : q.about ? `À propos de ${q.about}` : '';
    this.ask.emit(`${where ? where + ' — ' : ''}tu m'as demandé : ${q.question} Ma réponse : ${answer}. `
      + (q.line ? 'Réécris CETTE ligne avec cette information, sans rien ajouter d’autre.'
                : 'Mets à jour mon CV avec cette information, sans rien ajouter d’autre.'));
  }

  /** "**word**" shown in bold: the text is escaped first, so nothing from the model becomes HTML. */
  protected html(text: string) {
    const safe = (text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    return safe.split('**').map((t, i) => i % 2 ? `<strong>${t}</strong>` : t).join('');
  }

  protected scoreClass(score: number) { return score >= 8 ? 'good' : score >= 5 ? 'mid' : 'low'; }
}
