import { DecimalPipe } from '@angular/common';
import { Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { RouterLink } from '@angular/router';
import { catchError, of } from 'rxjs';

import { Api } from '../../core/api';

/** What the platform does, before signing in: the four steps and where every result comes from. */
@Component({
  selector: 'app-home',
  imports: [DecimalPipe, MatButtonModule, MatIconModule, RouterLink],
  templateUrl: './home.html',
  styleUrl: './home.scss',
})
export class HomePage {
  private api = inject(Api);
  /** The graph's real size, read live (hidden if the API does not answer). */
  protected readonly health = toSignal(this.api.health().pipe(catchError(() => of(null))), { initialValue: null });

  protected readonly steps = [
    { icon: 'description', title: 'Ton CV',
      text: 'Dépose ton PDF ou colle le texte. Pas encore de CV ? Raconte ton parcours à voix haute : la plateforme le met en forme.' },
    { icon: 'psychology', title: 'Tes atouts',
      text: 'Tes compétences comparées au métier que tu vises : ce que tu as, ce que ton expérience prouve, ce qui manque encore.' },
    { icon: 'apartment', title: 'Où postuler',
      text: 'Les entreprises de ton domaine, les plus proches d\'abord, en liste ou sur une carte, avec leur adresse de candidature.' },
    { icon: 'outgoing_mail', title: 'Tes candidatures',
      text: 'Une lettre écrite à partir de ton CV et du site de l\'entreprise, le suivi, les relances et la préparation de l\'entretien.' },
  ];

  protected readonly proofs = [
    { icon: 'verified', title: 'Des compétences prouvées',
      text: 'Chaque compétence vient du référentiel européen ESCO, avec la phrase de ton CV qui la montre.' },
    { icon: 'account_balance', title: 'De vraies entreprises',
      text: 'Elles viennent du registre officiel des entreprises ; une adresse e-mail n\'est donnée que si l\'entreprise la publie sur son site.' },
    { icon: 'lock', title: 'Tes données restent à toi',
      text: 'Ton CV n\'est gardé que si tu le choisis. Supprime ton compte : tout part avec.' },
  ];
}
