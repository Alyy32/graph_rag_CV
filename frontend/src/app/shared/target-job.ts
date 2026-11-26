import { PercentPipe } from '@angular/common';
import { Component, DestroyRef, effect, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { Subject, catchError, debounceTime, distinctUntilChanged, of, switchMap } from 'rxjs';

import { Api } from '../core/api';
import { TargetOption } from '../core/models';
import { Profile } from '../core/profile';

/**
 * The target job, typed freely, and the ESCO occupation it resolves to -- shown
 * before anything runs on it, with the alternatives one click away.
 *
 * A wrong resolution used to be invisible: « stage PFE » became `stage
 * technician` and the company search crawled theatres for minutes.
 */
@Component({
  selector: 'app-target-job',
  imports: [FormsModule, PercentPipe, MatFormFieldModule, MatIconModule, MatInputModule, MatSelectModule],
  template: `
    <div class="target">
      <mat-form-field appearance="outline" class="text" subscriptSizing="dynamic">
        <mat-label>Métier visé</mat-label>
        <mat-icon matPrefix>work</mat-icon>
        <input matInput [ngModel]="profile.targetJob()" (ngModelChange)="onText($event)"
               (keydown.enter)="enter.emit()" placeholder="data scientist, stage développeur web, cuisinier…">
      </mat-form-field>
      @if (empty()) {
        <div class="hint warn"><mat-icon>help</mat-icon>
          « {{ profile.targetJob() }} » ne dit pas quel métier : précise-le (par exemple « stage data scientist »).</div>
      } @else if (options().length) {
        <mat-form-field appearance="outline" class="esco" subscriptSizing="dynamic">
          <mat-label>Métier ESCO retenu</mat-label>
          <mat-select [value]="profile.targetUri()" (valueChange)="choose($event)">
            @for (o of options(); track o.uri) {
              <mat-option [value]="o.uri">{{ o.title }} <span class="conf">· {{ o.confidence | percent:'1.0-0' }}</span></mat-option>
            }
          </mat-select>
        </mat-form-field>
        @if (unsure()) {
          <div class="hint"><mat-icon>info</mat-icon>Correspondance peu sûre : vérifie le métier retenu, ou choisis-en un autre dans la liste.</div>
        }
      } @else if (loading()) {
        <div class="hint muted"><mat-icon>hourglass_top</mat-icon>Recherche du métier…</div>
      }
    </div>`,
  styles: [`
    .target { display: flex; flex-wrap: wrap; gap: 10px 12px; align-items: flex-start; flex: 1; min-width: 260px; }
    .text { flex: 1 1 240px; } .esco { flex: 1 1 260px; }
    .hint { flex-basis: 100%; display: flex; gap: 6px; align-items: center; font: var(--mat-sys-body-small);
      color: var(--mat-sys-on-surface-variant); }
    .hint.warn { color: var(--warn); }
    .hint mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .conf { opacity: .6; font-size: 12px; }`],
})
export class TargetJob {
  protected readonly profile = inject(Profile);
  private api = inject(Api);
  readonly enter = output<void>();
  readonly compact = input(false);

  protected readonly options = signal<TargetOption[]>([]);
  protected readonly empty = signal(false);
  protected readonly loading = signal(false);
  protected readonly unsure = signal(false);
  private typed = new Subject<string>();

  constructor() {
    this.typed.pipe(
      debounceTime(450),
      distinctUntilChanged(),
      switchMap(text => {
        this.loading.set(!!text.trim());
        return text.trim() ? this.api.resolveTarget(text).pipe(catchError(() => of(null))) : of(null);
      }),
      takeUntilDestroyed(inject(DestroyRef)),
    ).subscribe(result => {
      this.loading.set(false);
      this.empty.set(!!result?.empty);
      const options = result?.options ?? [];
      this.options.set(options);
      const kept = options.find(o => o.uri === this.profile.targetUri());
      const chosen = kept ?? options[0];
      this.profile.targetUri.set(chosen?.uri ?? null);
      this.profile.targetTitle.set(chosen?.title ?? '');
      this.unsure.set(!kept && !!options[0] && options[0].confidence < 0.3);
    });
    // typed here, or prefilled from the CV's objective: either way, resolve it
    effect(() => this.typed.next(this.profile.targetJob()));
  }

  protected onText(text: string) {
    if (text !== this.profile.targetJob()) this.profile.targetUri.set(null);
    this.profile.targetJob.set(text);
  }

  protected choose(uri: string) {
    const option = this.options().find(o => o.uri === uri);
    this.profile.targetUri.set(uri);
    this.profile.targetTitle.set(option?.title ?? '');
    this.unsure.set(false);
    this.profile.skills.set(null);
  }
}
