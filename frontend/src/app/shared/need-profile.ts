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
      <a mat-flat-button routerLink="/profil">Compléter mon profil</a>
    </div>`,
})
export class NeedProfile {
  readonly text = input('Importe d’abord ton CV et indique ton métier visé dans Mon profil.');
}
