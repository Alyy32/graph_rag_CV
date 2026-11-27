import { DatePipe, PercentPipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { errorText } from '../../core/api';
import { Auth } from '../../core/auth';

interface Overview {
  users: { total: number; new_7d: number; active_7d: number; admins: number; keep_cv: number };
  sessions_open: number;
  activity: { days: number; per_day: { day: string; count: number }[]; by_type: { type: string; label: string; count: number }[] };
  applications: { total: number; personalised: number; by_status: Record<string, number>; answered: number; answer_rate: number | null };
  top_jobs: { name: string; count: number }[];
  top_departements: { name: string; count: number }[];
  feedback: Record<string, { votes: number; useful: number; share_useful: number | null; comments?: { comment: string }[] }>;
  people: { id: string; email: string; name: string; role: 'student' | 'admin'; created_at: string; last_login: string | null; events: number; applications: number }[];
  platform: { graph: { backend: string; occupations: number; skills: number; companies: number }; model: { name: string; available: boolean } };
}
interface ActivityEvent { type: string; label: string; at: string; user: string; meta: Record<string, string | number | boolean> }

const ICONS: Record<string, string> = {
  register: 'person_add', login: 'login', cv_upload: 'upload_file', occupations: 'work', skills: 'psychology',
  advisor: 'forum', companies: 'apartment', offers: 'work_history', letter: 'edit_note', application: 'outgoing_mail',
  status: 'flag', follow_up: 'reply', feedback: 'thumbs_up_down',
};
const STATUS_ORDER = ['envoyée', 'relancée', 'entretien', 'offre', 'refus', 'abandonnée'];

@Component({
  selector: 'app-admin',
  imports: [DatePipe, PercentPipe, MatButtonModule, MatButtonToggleModule, MatIconModule, MatTooltipModule],
  templateUrl: './admin.html',
  styleUrl: './admin.scss',
})
export class AdminPage {
  private http = inject(HttpClient);
  private snack = inject(MatSnackBar);
  protected readonly auth = inject(Auth);

  protected readonly days = signal(30);
  protected readonly data = signal<Overview | null>(null);
  protected readonly events = signal<ActivityEvent[]>([]);
  protected readonly confirm = signal<string | null>(null);
  protected readonly statusOrder = STATUS_ORDER;

  protected readonly maxDay = computed(() => Math.max(1, ...(this.data()?.activity.per_day.map(d => d.count) ?? [1])));
  protected readonly maxType = computed(() => Math.max(1, ...(this.data()?.activity.by_type.map(t => t.count) ?? [1])));
  protected readonly maxStatus = computed(() => Math.max(1, ...Object.values(this.data()?.applications.by_status ?? { x: 1 })));
  protected readonly feedbackTabs = computed(() =>
    Object.entries(this.data()?.feedback ?? {}).filter(([tab, f]) => tab !== 'total' && f && f.votes));
  protected readonly totalEvents = computed(() => (this.data()?.activity.per_day ?? []).reduce((s, d) => s + d.count, 0));

  constructor() { this.load(); }

  protected icon(type: string) { return ICONS[type] ?? 'bolt'; }

  protected metaText(meta: ActivityEvent['meta']) {
    return Object.entries(meta).map(([k, v]) => k === 'useful' ? (v ? '👍' : '👎') : `${v}`).join(' · ');
  }

  protected load() {
    this.http.get<Overview>(`/api/admin/overview?days=${this.days()}`).subscribe({
      next: d => this.data.set(d), error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
    this.http.get<{ events: ActivityEvent[] }>('/api/admin/events?limit=60').subscribe({
      next: r => this.events.set(r.events), error: () => undefined,
    });
  }

  protected setDays(days: number) { this.days.set(days); this.load(); }

  protected setRole(id: string, role: 'student' | 'admin') {
    this.http.patch(`/api/admin/users/${id}`, { role }).subscribe({
      next: () => { this.snack.open('Rôle mis à jour.', undefined, { duration: 2500 }); this.load(); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }

  protected remove(id: string) {
    if (this.confirm() !== id) { this.confirm.set(id); return; }
    this.http.delete(`/api/admin/users/${id}`).subscribe({
      next: () => { this.confirm.set(null); this.snack.open('Compte supprimé, avec toutes ses données.', undefined, { duration: 3500 }); this.load(); },
      error: e => this.snack.open(errorText(e), 'OK', { duration: 6000 }),
    });
  }
}
