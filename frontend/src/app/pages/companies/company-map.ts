import { AfterViewInit, Component, ElementRef, OnDestroy, effect, input, output, viewChild } from '@angular/core';
import * as L from 'leaflet';

import { CatalogueRow } from '../../core/models';

const COLOURS: Record<number, string> = { 1: '#12b76a', 2: '#2e90fa', 3: '#98a2b3' };

/**
 * The companies of the list on a map (OpenStreetMap), coloured by level: green an
 * address to write to, blue a site to apply on, grey the register only. A click
 * selects the company; the page shows its details and actions under the map.
 */
@Component({
  selector: 'app-company-map',
  template: `<div #box class="map" role="application" aria-label="Carte des entreprises"></div>
    <div class="legend small">
      <span><i style="background:#12b76a"></i> par e-mail</span>
      <span><i style="background:#2e90fa"></i> sur leur site</span>
      <span><i style="background:#98a2b3"></i> du registre</span>
      <span><i class="me"></i> ton département</span>
    </div>`,
  styles: `
    .map { height: 460px; border-radius: var(--radius); border: 1px solid var(--mat-sys-outline-variant); z-index: 0; }
    .legend { display: flex; flex-wrap: wrap; gap: 14px; margin: 6px 2px; color: var(--mat-sys-on-surface-variant); }
    .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 4px; vertical-align: -1px; }
    .legend i.me { background: #fff; border: 3px solid #7f56d9; width: 8px; height: 8px; }
    @media (max-width: 700px) { .map { height: 340px; } }
  `,
})
export class CompanyMap implements AfterViewInit, OnDestroy {
  readonly rows = input<CatalogueRow[]>([]);
  readonly centre = input<[number, number] | null>(null);
  readonly selected = input<string | null>(null);
  readonly pick = output<string>();

  private readonly box = viewChild.required<ElementRef<HTMLDivElement>>('box');
  private map?: L.Map;
  private layer = L.layerGroup();

  constructor() {
    effect(() => { this.draw(this.rows(), this.centre(), this.selected()); });
  }

  ngAfterViewInit() {
    this.map = L.map(this.box().nativeElement, { scrollWheelZoom: false }).setView([46.6, 2.4], 6);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18, attribution: '© contributeurs <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(this.map);
    this.layer.addTo(this.map);
    this.draw(this.rows(), this.centre(), this.selected());
  }

  ngOnDestroy() { this.map?.remove(); }

  private draw(rows: CatalogueRow[], centre: [number, number] | null, selected: string | null) {
    if (!this.map) return;
    this.layer.clearLayers();
    const points: L.LatLngExpression[] = [];
    if (centre) {
      L.circleMarker(centre, { radius: 9, color: '#7f56d9', weight: 4, fillColor: '#fff', fillOpacity: 1 })
        .bindTooltip('Ton département').addTo(this.layer);
      points.push(centre);
    }
    // nearest last, so they are drawn on top
    for (const r of [...rows].reverse()) {
      if (r.lat == null || r.lon == null) continue;
      const chosen = r.siren === selected;
      L.circleMarker([r.lat, r.lon], {
        radius: chosen ? 11 : r.level === 1 ? 8 : 6, color: chosen ? '#101828' : '#fff', weight: chosen ? 3 : 1.5,
        fillColor: COLOURS[r.level], fillOpacity: 0.95,
      })
        .bindTooltip(`${r.name} — ${r.town}${r.distance_km !== null ? ` (${r.distance_km} km)` : ''}`)
        .on('click', () => this.pick.emit(r.siren))
        .addTo(this.layer);
      points.push([r.lat, r.lon]);
    }
    if (points.length) this.map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 13 });
  }
}
