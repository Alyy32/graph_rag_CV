import { NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DomSanitizer, SafeResourceUrl } from '@angular/platform-browser';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Subject, debounceTime, switchMap, catchError, of } from 'rxjs';

import { Api, errorText } from '../../core/api';
import { FormatIssue, Resume, ResumeData } from '../../core/models';

type ListSection = 'skills' | 'experience' | 'projects' | 'education' | 'extras';
const BLANK: Record<ListSection, () => object> = {
  skills: () => ({ category: '', items: '' }),
  experience: () => ({ role: '', project: '', dates: '', organization: '', place: '', bullets: [] }),
  projects: () => ({ title: '', tag: '', dates: '', bullets: [] }),
  education: () => ({ school: '', degree: '', dates: '', details: '' }),
  extras: () => ({ label: 'Langues', text: '' }),
};

/** One CV: the fields on the left, the PDF in the recommended format on the right. */
@Component({
  selector: 'app-resume-editor',
  imports: [FormsModule, NgTemplateOutlet, RouterLink, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressBarModule, MatSelectModule, MatTooltipModule],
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
    const id = this.route.snapshot.paramMap.get('id') ?? '';
    this.api.resume(id).subscribe({
      next: r => {
        this.resume.set(r);
        this.d = r.data;
        this.title = r.title;
        this.targetJob = r.target_job;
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
    this.changes.next();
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
