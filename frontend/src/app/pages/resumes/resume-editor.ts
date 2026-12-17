import { NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, ElementRef, afterRenderEffect, computed, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { PercentPipe } from '@angular/common';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DomSanitizer, SafeResourceUrl } from '@angular/platform-browser';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Subject, debounceTime, switchMap, catchError, of } from 'rxjs';

import { Api, errorText } from '../../core/api';
import { FormatIssue, Resume, ResumeData, ResumeGraphContext, ResumeProposal } from '../../core/models';
import { ReviewPanel } from './review-panel';

interface ChatTurn {
  role: 'user' | 'assistant'; content: string;
  proposal?: ResumeProposal; state?: 'open' | 'applied' | 'ignored';
}

interface SpeechLike {
  lang: string; interimResults: boolean; continuous: boolean;
  onresult: ((event: SpeechEventLike) => void) | null; onerror: (() => void) | null; onend: (() => void) | null;
  start(): void; stop(): void;
}
interface SpeechEventLike { results: ArrayLike<ArrayLike<{ transcript: string }>> }

type ListSection = 'skills' | 'experience' | 'projects' | 'education' | 'extras';
const BLANK: Record<ListSection, () => object> = {
  skills: () => ({ category: '', items: '' }),
  experience: () => ({ role: '', project: '', dates: '', organization: '', place: '', bullets: [] }),
  projects: () => ({ title: '', tag: '', dates: '', bullets: [] }),
  education: () => ({ school: '', degree: '', dates: '', details: '' }),
  extras: () => ({ label: 'Langues', text: '' }),
};

/** One CV: the fields on the left, the PDF in the recommended format on the right. */
/** What the chat says while the platform works on a request: the trip to the stars, one phrase at a time. */
const TAKE_OFF = [
  'Préparation au décollage…',
  "J'assemble ta fusée…",
  'Je fais le plein de carburant…',
  'Je trace la trajectoire de ton CV…',
  'Je règle les propulseurs…',
  'Je consulte la carte des étoiles…',
  'Je vérifie chaque ligne avant le lancement…',
  'Compte à rebours lancé…',
];

@Component({
  selector: 'app-resume-editor',
  imports: [FormsModule, NgTemplateOutlet, PercentPipe, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressBarModule, MatSelectModule, MatTooltipModule, ReviewPanel],
  templateUrl: './resume-editor.html',
  styleUrl: './resume-editor.scss',
})
export class ResumeEditorPage {
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  private sanitizer = inject(DomSanitizer);
  private route = inject(ActivatedRoute);

  protected readonly resume = signal<Resume | null>(null);
  protected d: ResumeData | null = null;
  protected title = '';
  protected targetJob = '';
  protected extraLabels: string[] = [];

  protected readonly pdfUrl = signal<SafeResourceUrl | null>(null);
  protected readonly issues = signal<FormatIssue[]>([]);
  protected readonly images = signal<string[]>([]);
  protected readonly pages = signal(0);
  protected readonly rendering = signal(false);
  protected readonly dirty = signal(false);
  protected readonly saving = signal(false);
  private rawUrl: string | null = null;
  private changes = new Subject<void>();

  /** After an import: the lines the source did not support, shown once. */
  protected readonly dropped = signal<{ where: string; text: string; source?: string }[]>(
    (history.state?.dropped as { where: string; text: string; source?: string }[] | undefined) ?? []);
  protected readonly problems = signal<{ source: string; error: string }[]>(
    (history.state?.problems as { source: string; error: string }[] | undefined) ?? []);
  protected readonly importedFrom = signal<string>((history.state?.source as string | undefined) ?? '');
  protected github = '';
  protected readonly importing = signal(false);
  protected readonly importStep = signal('');

  // ------------------------------------------------------------ chat
  /** The left column: the fields, or the conversation (the preview stays on the right either way). */
  protected readonly mode = signal<'review' | 'form' | 'chat'>('review');
  /** Changes that did not come from the review (fields, chat): the review knows its cards are out of date. */
  protected readonly edits = signal(0);
  protected readonly chat = signal<ChatTurn[]>([]);
  protected readonly openProposals = computed(() => this.chat().filter(t => t.state === 'open').length);
  protected chatInput = '';
  protected readonly thinking = signal(false);
  private readonly turns = viewChild<ElementRef<HTMLElement>>('turns');
  protected readonly thinkStep = signal('');
  private readonly phraseAt = signal(0);
  protected readonly phrase = computed(() => TAKE_OFF[this.phraseAt() % TAKE_OFF.length]);
  private graph: ResumeGraphContext | null = null;
  protected readonly graphInfo = signal<ResumeGraphContext | null>(null);
  protected readonly spacings = [
    { value: 'auto', label: 'Automatique (le plus aéré qui tient sur une page)' },
    { value: 'aeree', label: 'Aérée' }, { value: 'normale', label: 'Normale' },
    { value: 'serree', label: 'Serrée' }, { value: 'tres_serree', label: 'Très serrée' },
  ];
  protected setSpacing(value: string) {
    if (!this.d) return;
    this.d.layout = { spacing: value };
    this.changed();
  }
  protected readonly reserve = signal<{ id: string; origin: string; title: string }[]>([]);
  protected reserveTitles() { return this.reserve().map(r => `${r.title} (${r.origin})`).join(' · '); }
  // ------------------------------------------------------------ talking (no file needed)
  /** The browser's own speech recognition (Chrome, Edge): what is said lands in the message box. */
  private readonly Recognition = (window as unknown as { SpeechRecognition?: new () => SpeechLike;
    webkitSpeechRecognition?: new () => SpeechLike }).SpeechRecognition
    ?? (window as unknown as { webkitSpeechRecognition?: new () => SpeechLike }).webkitSpeechRecognition;
  protected readonly canListen = !!this.Recognition;
  protected readonly listening = signal(false);
  private recognition?: SpeechLike;

  protected listen() {
    if (this.listening()) { this.recognition?.stop(); return; }
    if (!this.Recognition) return;
    const before = this.chatInput.trim();
    const recognition = new this.Recognition();
    recognition.lang = 'fr-FR';
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onresult = (event: SpeechEventLike) => {
      let heard = '';
      for (let i = 0; i < event.results.length; i++) heard += event.results[i][0].transcript;
      this.chatInput = [before, heard.trim()].filter(Boolean).join(' ');
    };
    recognition.onerror = () => this.listening.set(false);
    recognition.onend = () => this.listening.set(false);
    this.recognition = recognition;
    this.listening.set(true);
    recognition.start();
  }

  protected emptyCv() {
    const d = this.d;
    return !!d && !d.experience.length && !d.projects.length && !d.education.length && !d.profile.trim();
  }

  protected readonly talkExamples = [
    'J’ai fait un stage de 2 mois l’été dernier chez … à …, je m’occupais de …',
    'Je prépare un … au lycée / à l’IUT / à l’école …, j’ai eu mon bac en …',
    'J’ai aussi travaillé comme … le week-end : je …',
  ];

  protected readonly examples = [
    'Oriente mon CV vers le développement : va chercher ce que j’ai fait en dev (autres CV, GitHub).',
    'Oriente mon CV vers un stage de data scientist et garde mes 4 projets les plus pertinents.',
    'Raccourcis les lignes trop longues et mets en gras les outils importants.',
    'Resserre l’espacement et ajoute le lien de mon portfolio : https://mon-portfolio.fr',
    'Adapte mon CV pour une entreprise qui fait de l’IA générative.',
  ];

  /** Files the student hands the assistant (photo, PDF, slides, Word, Excel…), read as text; they go with every message. */
  protected readonly files = signal<{ name: string; kind: string; text: string }[]>([]);
  protected readonly reading = signal<string[]>([]);
  protected readonly fileTypes = '.pdf,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tif,.tiff,.docx,.pptx,.odt,.odp,.xlsx,.txt,.md,.csv,.json';

  protected attach(input: HTMLInputElement) {
    const picked = Array.from(input.files ?? []).slice(0, 6 - this.files().length);
    input.value = '';
    for (const file of picked) {
      this.reading.update(r => [...r, file.name]);
      this.api.readResumeFile(file).subscribe({
        next: out => {
          this.reading.update(r => r.filter(n => n !== file.name));
          this.files.update(f => [...f.filter(x => x.name !== out.name), out]);
          if (!this.chatInput.trim()) this.chatInput = 'Ajoute à mon CV ce qui est utile dans ce document.';
        },
        error: e => {
          this.reading.update(r => r.filter(n => n !== file.name));
          this.snack.open(errorText(e), 'OK', { duration: 6000 });
        },
      });
    }
  }

  protected detach(name: string) { this.files.update(f => f.filter(x => x.name !== name)); }

  protected fileIcon(kind: string) {
    return kind === 'image' ? 'image' : kind === 'pdf' ? 'picture_as_pdf' : kind === 'pptx' || kind === 'odp' ? 'slideshow'
      : kind === 'xlsx' || kind === 'ods' ? 'table_chart' : 'description';
  }

  protected send(text = this.chatInput) {
    const message = text.trim();
    if (!message || !this.d || this.thinking() || this.reading().length) return;
    this.chatInput = '';
    this.chat.update(turns => [...turns, { role: 'user', content: message }]);
    const history = this.chat().map(t => ({
      role: t.role,
      content: t.role === 'assistant' && t.proposal?.questions.length
        ? `${t.content} Questions : ${t.proposal.questions.join(' ')}` : t.content,
    }));
    this.thinking.set(true);
    this.api.resumeChat(this.d, history, this.targetJob, this.graph, this.resume()?.id ?? '',
                        this.files().map(f => ({ name: f.name, text: f.text }))).subscribe({
      next: state => {
        if (state.progress?.step) this.thinkStep.set(state.progress.step);
        if (state.status === 'error') {
          this.thinking.set(false);
          this.chat.update(turns => [...turns, { role: 'assistant', content: state.error || 'Réponse impossible.' }]);
        }
        if (state.status !== 'done' || !state.result) return;
        const p = state.result;
        this.thinking.set(false);
        if (p.graph) { this.graph = p.graph; this.graphInfo.set(p.graph); }
        if (p.reserve) this.reserve.set(p.reserve);
        this.chat.update(turns => [...turns, { role: 'assistant', content: p.message, proposal: p, state: 'open' }]);
      },
      error: e => {
        this.thinking.set(false);
        this.chat.update(turns => [...turns, { role: 'assistant', content: errorText(e) }]);
      },
    });
  }

  /** Accept a proposal: the CV becomes the proposed one (then re-rendered; not saved yet). */
  protected accept(turn: ChatTurn) {
    if (!turn.proposal) return;
    this.d = turn.proposal.data;
    this.chat.update(turns => turns.map(t => t === turn ? { ...t, state: 'applied' } : t));
    this.changed();
  }
  protected ignore(turn: ChatTurn) {
    this.chat.update(turns => turns.map(t => t === turn ? { ...t, state: 'ignored' } : t));
  }
  protected answer(question: string) {
    this.chatInput = `${question.replace(/\?$/, '')} : `;
  }

  /** The optional photo: the server crops it square and lightens it. */
  protected readonly uploading = signal(false);
  protected addPhoto(input: HTMLInputElement) {
    const file = input.files?.[0];
    input.value = '';
    if (!file || !this.d) return;
    this.uploading.set(true);
    this.api.resumePhoto(file).subscribe({
      next: r => { this.uploading.set(false); if (this.d) { this.d.header.photo = r.photo; this.changed(); } },
      error: e => { this.uploading.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }
  protected removePhoto() {
    if (!this.d) return;
    this.d.header.photo = '';
    this.changed();
  }

  /** Add the student's GitHub projects to this CV (nothing they wrote is overwritten). */
  protected addGithub() {
    const name = this.github.trim();
    if (!name || !this.d) return;
    this.importing.set(true);
    this.api.importResumeGithub(name, this.d).subscribe({
      next: state => {
        if (state.progress?.step) this.importStep.set(state.progress.step);
        if (state.status === 'error') {
          this.importing.set(false);
          this.snack.open(state.error || 'Import impossible.', 'OK', { duration: 8000 });
        }
        if (state.status !== 'done' || !state.result) return;
        this.importing.set(false);
        this.d = state.result.data;
        this.dropped.set(state.result.dropped);
        this.importedFrom.set('github');
        this.changed();
        this.snack.open('Projets GitHub ajoutés : relis-les puis enregistre.', undefined, { duration: 4000 });
      },
      error: e => { this.importing.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  constructor() {
    // while it thinks, a new phrase every 2.4 s; back to « Préparation au décollage » next time
    effect(onCleanup => {
      if (!this.thinking()) return;
      untracked(() => this.phraseAt.set(0));
      const timer = setInterval(() => this.phraseAt.update(n => n + 1), 2400);
      onCleanup(() => clearInterval(timer));
    });
    // like any chat: after each new message (or while the platform is thinking), show the bottom
    afterRenderEffect(() => {
      this.chat(); this.thinking();
      const box = this.turns()?.nativeElement;
      if (box) box.scrollTop = box.scrollHeight;
    });
    if (history.state?.talk) {
      // opened from "Crée-le en parlant": straight to the conversation, which opens with a question
      this.mode.set('chat');
      this.chat.set([{ role: 'assistant', content: 'Bonjour ! Raconte-moi ton parcours, comme à un ami : '
        + 'tes stages ou jobs (où, quand, ce que tu y faisais), ce que tu étudies, ce que tu sais faire. '
        + 'Tu peux parler au micro ou écrire. J’écris ton CV au fur et à mesure et je te demande ce qui manque.' }]);
    }
    const id = this.route.snapshot.paramMap.get('id') ?? '';
    this.api.resume(id).subscribe({
      next: r => {
        this.resume.set(r);
        this.d = r.data;
        this.title = r.title;
        this.targetJob = r.target_job;
        if (this.mode() === 'review' && this.emptyCv()) this.mode.set('chat');
        this.changes.next();
      },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
    this.api.resumes().subscribe({ next: l => this.extraLabels = l.extra_labels, error: () => undefined });

    const sub = this.changes.pipe(
      debounceTime(700),
      switchMap(() => {
        if (!this.d) return of(null);
        this.rendering.set(true);
        return this.api.renderResume(this.d).pipe(catchError(e => {
          this.snack.open(errorText(e), 'OK', { duration: 6000 });
          return of(null);
        }));
      }),
    ).subscribe(result => {
      this.rendering.set(false);
      if (!result) return;
      this.issues.set(result.issues);
      this.pages.set(result.pages);
      this.showPdf(result.pdf);
      this.images.set(result.images.map(png => 'data:image/png;base64,' + png));
    });
    inject(DestroyRef).onDestroy(() => { sub.unsubscribe(); if (this.rawUrl) URL.revokeObjectURL(this.rawUrl); });
  }

  private showPdf(base64: string) {
    const bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
    if (this.rawUrl) URL.revokeObjectURL(this.rawUrl);
    this.rawUrl = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }));
    this.pdfUrl.set(this.sanitizer.bypassSecurityTrustResourceUrl(this.rawUrl));
  }

  /** Open the real PDF in a new tab (the browser's own viewer). */
  protected openPdf() {
    if (this.rawUrl) window.open(this.rawUrl, '_blank');
  }

  /** Every edit: mark unsaved and re-render (debounced). */
  protected changed() {
    this.dirty.set(true);
    this.edits.update(n => n + 1);
    this.changes.next();
  }

  /** Suggestions accepted in the review: the CV they produce (not counted as an outside edit). */
  protected fromReview(data: ResumeData) {
    this.d = data;
    this.dirty.set(true);
    this.changes.next();
  }

  /** A question of the review answered: the assistant writes the line with the answer. */
  protected askAssistant(message: string) {
    this.mode.set('chat');
    this.send(message);
  }

  protected bulletsText(bullets: string[]) { return bullets.join('\n'); }
  protected setBullets(item: { bullets: string[] }, text: string) {
    item.bullets = text.split('\n').map(l => l.trim()).filter(Boolean);
    this.changed();
  }

  protected add(section: ListSection) {
    if (!this.d) return;
    (this.d[section] as object[]).push(BLANK[section]());
    this.changed();
  }
  protected removeAt(section: ListSection, index: number) {
    if (!this.d) return;
    (this.d[section] as object[]).splice(index, 1);
    this.changed();
  }
  protected move(section: ListSection, index: number, by: -1 | 1) {
    if (!this.d) return;
    const list = this.d[section] as object[];
    const to = index + by;
    if (to < 0 || to >= list.length) return;
    [list[index], list[to]] = [list[to], list[index]];
    this.changed();
  }
  /** The LinkedIn address and the project addresses the student gives: suggested, never forced. */
  protected readonly linkedinDraft = signal('');
  protected readonly projectLabel = signal('');
  protected readonly projectDraft = signal('');
  protected readonly linkNotice = signal('');

  protected hasLinkedin(): boolean {
    return !!this.d?.header.links.some(l => /linkedin\.com\//i.test(l.url));
  }

  /** A web address the student typed: https, a real host, and for LinkedIn, linkedin.com. */
  private checkAddress(raw: string, linkedin = false): string | null {
    const value = raw.trim();
    if (!value) return null;
    const withScheme = /^https?:\/\//i.test(value) ? value : 'https://' + value;
    try {
      const url = new URL(withScheme);
      if (!url.hostname.includes('.')) return null;
      if (linkedin && !/(^|\.)linkedin\.com$/i.test(url.hostname)) return null;
      return url.toString();
    } catch {
      return null;
    }
  }

  private putLink(label: string, url: string) {
    if (!this.d) return;
    if (this.d.header.links.length >= 4) {
      this.linkNotice.set('Ton en-tête a déjà 4 liens : retire-en un pour en ajouter.');
      return;
    }
    this.d.header.links.push({ label, url });
    this.linkNotice.set('');
    this.changed();
  }

  protected addLinkedin() {
    const url = this.checkAddress(this.linkedinDraft(), true);
    if (!url) { this.linkNotice.set('Colle l’adresse de ton profil LinkedIn (linkedin.com/in/…).'); return; }
    this.putLink('LinkedIn', url);
    this.linkedinDraft.set('');
  }

  protected addProjectLink() {
    const url = this.checkAddress(this.projectDraft());
    if (!url) { this.linkNotice.set('Ce lien ne semble pas valable : vérifie l’adresse.'); return; }
    this.putLink(this.projectLabel().trim() || 'Projet', url);
    this.projectDraft.set('');
    this.projectLabel.set('');
  }

  protected addLink() {
    if (!this.d) return;
    this.d.header.links.push({ label: '', url: '' });
    this.changed();
  }
  protected removeLink(i: number) {
    this.d?.header.links.splice(i, 1);
    this.changed();
  }

  /** The issues of one field, for the red/orange note under it. */
  protected issuesAt(prefix: string) {
    return this.issues().filter(i => i.where === prefix || i.where.startsWith(prefix + '.'));
  }
  protected errors() { return this.issues().filter(i => i.level === 'error').length; }

  protected save() {
    const r = this.resume();
    if (!r || !this.d) return;
    this.saving.set(true);
    this.api.saveResume(r.id, this.title, this.targetJob, this.d).subscribe({
      next: saved => {
        this.saving.set(false);
        this.dirty.set(false);
        this.resume.set(saved);
        this.d = saved.data;              // normalised by the server
        this.changes.next();
        this.snack.open('CV enregistré.', undefined, { duration: 2500 });
      },
      error: e => { this.saving.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected download() {
    if (!this.rawUrl) return;
    const a = document.createElement('a');
    a.href = this.rawUrl;
    a.download = `${(this.title || 'CV').replace(/[^\p{L}\p{N} _-]+/gu, '').trim() || 'CV'}.pdf`;
    a.click();
  }
}
