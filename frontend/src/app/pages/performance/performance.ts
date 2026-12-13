import { DecimalPipe } from '@angular/common';
import { Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatIconModule } from '@angular/material/icon';

import { Api } from '../../core/api';
import { Status } from '../../core/status';

@Component({
  selector: 'app-performance',
  imports: [DecimalPipe, MatIconModule],
  template: `
    <div class="page">
      <header class="page-head">
        <div>
          <span class="step-label">Pour le jury</span>
          <h1>Comment ça marche, et ce qui est mesuré</h1>
          <p>Tous les chiffres ci-dessous sont mesurés, jamais estimés. Les intervalles de confiance,
            la méthode et les limites sont dans le rapport.</p>
        </div>
      </header>

      @if (status.health(); as h) {
        <section class="panel system">
          <div class="panel-title"><mat-icon>dns</mat-icon> L'installation en ce moment</div>
          <div class="grid grid-4">
            <div class="kpi"><div class="value">{{ h.graph.backend === 'neo4j' ? 'Neo4j' : 'indisponible' }}</div>
              <div class="name">Graphe</div><div class="note">{{ h.graph.occupations | number }} métiers · {{ h.graph.skills | number }} compétences</div></div>
            <div class="kpi"><div class="value">{{ h.graph.relations | number }}</div><div class="name">Relations métier–compétence</div><div class="note">référentiel ESCO</div></div>
            <div class="kpi"><div class="value">{{ h.graph.companies | number }}</div><div class="name">Entreprises vérifiées</div><div class="note">adresse ou site contrôlé</div></div>
            <div class="kpi"><div class="value">{{ h.model.available ? 'en ligne' : 'hors ligne' }}</div>
              <div class="name">Modèle de langage</div><div class="note">{{ h.model.name }} ({{ h.model.remote ? 'distant' : 'local' }})</div></div>
          </div>
        </section>
      }

      @if (metrics(); as m) {
        <section class="panel arch">
          <div class="panel-title"><mat-icon>account_tree</mat-icon> L'architecture GraphRAG</div>
          <div class="steps">
            @for (a of m.architecture; track a.step; let last = $last) {
              <div class="step"><strong>{{ a.step }}</strong><span class="small muted">{{ a.text }}</span></div>
              @if (!last) { <mat-icon class="arrow">arrow_forward</mat-icon> }
            }
          </div>
        </section>

        @for (s of m.sections; track s.title) {
          <section class="block">
            <h2>{{ s.title }}</h2>
            @if (s.intro) { <p class="muted">{{ s.intro }}</p> }
            @if (s.kpis) {
              <div class="grid grid-4">
                @for (k of s.kpis; track k.label) {
                  <div class="kpi"><div class="value">{{ k.value }}</div><div class="name">{{ k.label }}</div><div class="note">{{ k.note }}</div></div>
                }
              </div>
            }
            @if (s.table; as t) {
              <div class="panel table">
                @if (t.caption) { <div class="small muted caption">{{ t.caption }}</div> }
                <table class="simple">
                  <thead><tr>@for (h of t.headers; track h) { <th>{{ h }}</th> }</tr></thead>
                  <tbody>@for (r of t.rows; track $index; let i = $index) {
                    <tr [class.highlight]="i === t.highlight">@for (c of r; track $index) { <td>{{ c }}</td> }</tr>
                  }</tbody>
                </table>
              </div>
            }
          </section>
        }
      }
    </div>`,
  styles: [`
    .block { margin-top: 32px; }
    .block h2 { font: var(--mat-sys-title-large); margin-bottom: 6px; }
    .block p { margin: 0 0 12px; }
    .table { margin-top: var(--gap); padding: 8px 8px 4px; }
    .caption { padding: 8px 12px 0; }
    .steps { display: flex; align-items: stretch; gap: 10px; flex-wrap: wrap; }
    .step { flex: 1; min-width: 180px; display: flex; flex-direction: column; gap: 4px; padding: 14px;
      border-radius: 12px; background: var(--mat-sys-surface-container-low); }
    .step strong { color: var(--mat-sys-primary); }
    .arrow { align-self: center; color: var(--mat-sys-on-surface-variant); }
    @media (max-width: 900px) { .arrow { display: none; } }`],
})
export class PerformancePage {
  protected readonly metrics = toSignal(inject(Api).metrics());
  protected readonly status = inject(Status);
}
