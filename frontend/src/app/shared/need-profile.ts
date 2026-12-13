import { Component, input } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { RouterLink } from '@angular/router';

@Component({
  selector: 'app-need-profile',
  imports: [RouterLink, MatButtonModule, MatIconModule],
  template: `
    <div class="panel empty">
      <mat-icon>person_add</mat-icon>
      <p>{{ text() }}</p>
      <a mat-flat-button routerLink="/profil">Aller à l’étape 1</a>
    </div>`,
})
export class NeedProfile {
  readonly text = input('Commence par l’étape 1 : ton CV et le métier visé.');
}
