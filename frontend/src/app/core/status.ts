import { Injectable, inject, signal } from '@angular/core';
import { catchError, of, switchMap, timer } from 'rxjs';

import { Api } from './api';
import { Health } from './models';

/** Is the graph up, is the local model reachable? Checked every 30 s. */
@Injectable({ providedIn: 'root' })
export class Status {
  private api = inject(Api);
  readonly health = signal<Health | null>(null);
  readonly offline = signal(false);

  constructor() {
    timer(0, 30_000).pipe(
      switchMap(() => this.api.health().pipe(catchError(() => of(null)))),
    ).subscribe(health => {
      this.offline.set(health === null);
      if (health) this.health.set(health);
    });
  }
}
