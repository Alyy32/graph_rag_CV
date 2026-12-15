import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { Api, errorText } from '../../core/api';
import { Auth } from '../../core/auth';
import { Application, MailMessage, MailStatus, MailThread, MailTriage } from '../../core/models';
import { AiComposer } from '../../shared/ai-composer';

type Folder = 'toutes' | 'reponses' | 'attente' | 'relancer' | 'entretiens';
type Period = number;

export const INTENT: Record<MailTriage['intent'], { label: string; icon: string; tone: string }> = {
  entretien: { label: 'Entretien proposé', icon: 'event_available', tone: 'ok' },
  offre: { label: 'Offre', icon: 'celebration', tone: 'ok' },
  information: { label: 'Ils te demandent quelque chose', icon: 'help', tone: 'warn' },
  refus: { label: 'Refus', icon: 'block', tone: 'bad' },
  accuse: { label: 'Accusé de réception', icon: 'mark_email_read', tone: '' },
  autre: { label: 'Réponse', icon: 'mail', tone: '' },
};

/**
 * The student's own mailbox, inside the platform, showing only what matters here: the spontaneous
 * applications they sent and the companies' answers. The copilot reads each answer (what they want,
 * what to do, a draft) and writes with the student (next words, fixes).
 */
@Component({
  selector: 'app-messagerie',
  imports: [DatePipe, FormsModule, MatIconModule, RouterLink, AiComposer],
  templateUrl: './messagerie.html',
  styleUrl: './messagerie.scss',
})
export class MessageriePage {
  private api = inject(Api);
  private snack = inject(MatSnackBar);
  private router = inject(Router);
  protected auth = inject(Auth);
  protected readonly intent = INTENT;

  protected readonly status = signal<MailStatus | null>(null);
  protected readonly choice = signal<'' | 'imap'>('');
  protected readonly address = signal('');
  protected readonly password = signal('');
  protected readonly advanced = signal(false);
  protected readonly imapHost = signal('');
  protected readonly smtpHost = signal('');
  protected readonly smtpPort = signal(0);
  protected readonly connecting = signal(false);

  protected readonly threads = signal<MailThread[] | null>(null);
  protected readonly loading = signal(false);
  protected readonly step = signal('');
  protected readonly folder = signal<Folder>('toutes');
  protected readonly search = signal('');
  protected readonly period = signal<Period>(0);
  protected readonly openId = signal<string | null>(null);
  protected readonly expanded = signal<Set<string>>(new Set());
  protected readonly full = signal<Record<string, MailMessage>>({});

  protected readonly reading = signal(false);
  protected readonly draft = signal('');
  protected readonly followUp = signal(false);
  protected readonly sending = signal(false);
  private readonly tried = new Set<string>();

  protected readonly folders: { id: Folder; label: string; icon: string }[] = [
    { id: 'toutes', label: 'Toutes', icon: 'all_inbox' },
    { id: 'reponses', label: 'Réponses reçues', icon: 'mark_email_unread' },
    { id: 'attente', label: 'Sans réponse', icon: 'hourglass_top' },
    { id: 'relancer', label: 'À relancer', icon: 'notifications_active' },
    { id: 'entretiens', label: 'Entretiens et offres', icon: 'event_available' },
  ];

  private readonly test: Record<Folder, (t: MailThread) => boolean> = {
    toutes: () => true,
    reponses: t => t.replied,
    attente: t => !t.replied,
    relancer: t => t.application.due && !t.replied,
    entretiens: t => ['entretien', 'offre'].includes(t.application.status) || ['entretien', 'offre'].includes(t.application.triage?.intent ?? ''),
  };

  protected readonly counts = computed(() => {
    const all = this.threads() ?? [];
    return Object.fromEntries(this.folders.map(f => [f.id, all.filter(this.test[f.id]).length])) as Record<Folder, number>;
  });

  protected readonly shown = computed(() => {
    const q = this.search().trim().toLowerCase();
    const days = this.period();
    const since = days ? Date.now() - days * 864e5 : 0;
    return (this.threads() ?? []).filter(t => this.test[this.folder()](t)
      && (!since || new Date(t.last).getTime() >= since)
      && (!q || [t.application.display_name, t.application.target_job, t.application.city, ...t.messages.map(m => m.subject + ' ' + m.snippet)]
        .join(' ').toLowerCase().includes(q)));
  });

  protected readonly current = computed(() => this.threads()?.find(t => t.application.id === this.openId()) ?? null);
  /** the latest message from the company, what the copilot reads */
  protected readonly lastTheirs = computed(() => [...(this.current()?.messages ?? [])].reverse().find(m => !m.mine) ?? null);

  constructor() {
    const query = inject(ActivatedRoute).snapshot.queryParamMap.get('connexion');
    if (query) {
      this.snack.open(query === 'ok' ? 'Ta boîte mail est connectée.' : 'La connexion n’a pas abouti : réessaie, ou choisis une autre boîte.',
        'OK', { duration: 6000 });
      this.router.navigate([], { queryParams: {}, replaceUrl: true });
    }
    this.api.mailStatus().subscribe({
      next: s => { this.status.set(s); if (s.connected) this.load(); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
    // a reply nobody has read with the copilot yet: it reads it as soon as the conversation opens
    effect(() => {
      const t = this.current(), theirs = this.lastTheirs();
      if (t && theirs && !t.application.triage && !this.tried.has(t.application.id)) {
        this.tried.add(t.application.id);
        queueMicrotask(() => this.read());
      }
    });
  }

  // ---------------------------------------------------------------- connecting
  protected connectWith(provider: 'google' | 'microsoft') { window.location.href = `/api/mail/${provider}/start`; }

  protected connectImap() {
    this.connecting.set(true);
    this.api.mailImap(this.address().trim(), this.password(), this.imapHost(), this.smtpHost(), this.smtpPort()).subscribe({
      next: s => { this.connecting.set(false); this.password.set(''); this.status.set(s); this.load(); },
      error: e => { this.connecting.set(false); this.snack.open(errorText(e), 'OK', { duration: 8000 }); },
    });
  }

  protected disconnect() {
    this.api.mailDisconnect().subscribe(s => { this.status.set(s); this.threads.set(null); this.openId.set(null); });
  }

  protected providerName(p: string) { return ({ gmail: 'Gmail', outlook: 'Outlook', imap: 'IMAP' } as Record<string, string>)[p] ?? p; }

  // ---------------------------------------------------------------- the mailbox
  protected load() {
    this.loading.set(true);
    this.api.mailInbox().subscribe({
      next: job => {
        this.step.set(job.progress?.step ?? '');
        if (job.status === 'running') return;
        this.loading.set(false);
        if (job.status === 'error') { this.snack.open(job.error ?? 'Lecture impossible.', 'OK', { duration: 6000 }); return; }
        this.threads.set(job.result?.threads ?? []);
      },
      error: e => { this.loading.set(false); this.snack.open(errorText(e), 'OK', { duration: 6000 }); },
    });
  }

  protected open(t: MailThread) {
    this.openId.set(t.application.id);
    this.draft.set('');
    this.followUp.set(false);
    const last = t.messages.at(-1);
    this.expanded.set(new Set(last ? [last.id] : []));
    if (last) this.fetch(last);
  }

  protected toggle(m: MailMessage) {
    const set = new Set(this.expanded());
    if (set.has(m.id)) set.delete(m.id); else { set.add(m.id); this.fetch(m); }
    this.expanded.set(set);
  }

  /** a reply found outside the conversation comes without its text: read it when it is opened */
  private fetch(m: MailMessage) {
    if (m.text || this.full()[m.id]) return;
    this.api.mailMessage(m.id).subscribe({ next: full => this.full.update(all => ({ ...all, [m.id]: full })), error: () => {} });
  }

  protected text(m: MailMessage) { return m.text || this.full()[m.id]?.text || m.snippet; }
  protected who(m: MailMessage) { return m.mine ? 'Toi' : (m.from.replace(/<.*>/, '').replace(/"/g, '').trim() || m.from); }

  // ---------------------------------------------------------------- the copilot
  protected read() {
    const t = this.current(), theirs = this.lastTheirs();
    if (!t || !theirs) return;
    this.reading.set(true);
    const id = t.application.id;
    this.api.mailTriage(id, this.text(theirs)).subscribe({
      next: job => {
        if (job.status === 'running') return;
        this.reading.set(false);
        if (job.status === 'done' && job.result) this.patch(id, { triage: { ...job.result, at: new Date().toISOString() } });
      },
      error: () => this.reading.set(false),
    });
  }

  protected useDraft(triage: MailTriage) { this.draft.set(triage.reply); this.followUp.set(false); }

  protected applyStatus(a: Application, status: string) {
    this.api.updateApplication(a.id, status as Application['status'], 'd’après la réponse lue par le copilote').subscribe({
      next: item => { this.patch(a.id, item); this.snack.open(`Candidature passée en « ${status} ».`, undefined, { duration: 3000 }); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected startFollowUp(a: Application) {
    this.followUp.set(true);
    this.draft.set(`Bonjour,\n\nJe me permets de revenir vers vous au sujet de ma candidature spontanée pour un poste de ${a.target_job}, envoyée le ${new Date(a.sent).toLocaleDateString('fr-FR')}. `);
  }

  protected send() {
    const t = this.current();
    if (!t || this.draft().trim().length < 2) return;
    this.sending.set(true);
    this.api.mailReply(t.application.id, this.draft(), this.followUp()).subscribe({
      next: item => {
        this.sending.set(false);
        this.patch(t.application.id, item);
        const mine: MailMessage = { id: 'local-' + Date.now(), from: this.status()?.address ?? '', subject: '', date: new Date().toISOString(),
          mine: true, snippet: this.draft().slice(0, 160), text: this.draft() };
        this.threads.update(all => (all ?? []).map(x => x.application.id === t.application.id ? { ...x, messages: [...x.messages, mine], last: mine.date } : x));
        this.snack.open(this.followUp() ? 'Relance envoyée depuis ta boîte.' : 'Réponse envoyée depuis ta boîte.', undefined, { duration: 3000 });
        this.draft.set('');
        this.followUp.set(false);
      },
      error: e => { this.sending.set(false); this.snack.open(errorText(e), 'OK', { duration: 8000 }); },
    });
  }

  private patch(id: string, change: Partial<Application>) {
    this.threads.update(all => (all ?? []).map(t => t.application.id === id ? { ...t, application: { ...t.application, ...change } } : t));
  }
}
