import { Component, inject, input } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { RouterLink } from '@angular/router';

import { Profile } from '../core/profile';

@Component({
  selector: 'app-need-profile',
  imports: [RouterLink, MatButtonModule, MatIconModule],
  template: `
    <div class="panel empty">
      <mat-icon>person_add</mat-icon>
      <p>{{ text() }}</p>
      <div class="actions">
        <a mat-flat-button routerLink="/profil">Aller à l’étape 1</a>
        <button mat-stroked-button (click)="profile.useExample()"><mat-icon>auto_awesome</mat-icon> Essayer avec un CV d'exemple</button>
      </div>
      <p class="small muted">L'exemple remplit ton étape 1 ; tu pourras le remplacer par ton CV à tout moment.</p>
    </div>`,
  styles: [`.actions { display: flex; flex-wrap: wrap; gap: 10px; justify-content: center; }`],
})
export class NeedProfile {
  protected readonly profile = inject(Profile);
  readonly text = input('Commence par l’étape 1 : ton CV et le métier visé.');
}
