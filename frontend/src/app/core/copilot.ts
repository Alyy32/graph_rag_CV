import { Injectable, signal } from '@angular/core';

/** The AI copilot's panel, shared: any page can open it, with a question already asked. */
@Injectable({ providedIn: 'root' })
export class Copilot {
  readonly open = signal(false);
  /** A question to ask as soon as the panel opens (taken once by the panel). */
  readonly pending = signal<string | null>(null);

  ask(question: string) {
    this.pending.set(question);
    this.open.set(true);
  }
}
