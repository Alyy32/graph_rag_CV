import { BreakpointObserver } from '@angular/cdk/layout';
import { DecimalPipe } from '@angular/common';
import { Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { map } from 'rxjs';

import { NAV } from './app.routes';
import { AccountSync } from './core/account-sync';
import { Auth } from './core/auth';
import { Profile } from './core/profile';
import { Status } from './core/status';
import { SiteHelp } from './shared/site-help';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, MatSidenavModule, MatIconModule,
    MatButtonModule, MatTooltipModule, DecimalPipe, SiteHelp],
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App {
  protected readonly nav = NAV;
  protected readonly status = inject(Status);
  protected readonly profile = inject(Profile);
  protected readonly auth = inject(Auth);
  private sync = inject(AccountSync);
  private router = inject(Router);

  protected logout() {
    this.auth.logout().subscribe({ complete: () => {
      this.sync.forget();
      this.router.navigate(['/connexion']);
    } });
  }
  protected readonly mobile = toSignal(
    inject(BreakpointObserver).observe('(max-width: 900px)').pipe(map(state => state.matches)),
    { initialValue: false });

  protected readonly graphOk = computed(() => this.status.health()?.graph.backend === 'neo4j');
  protected readonly modelOk = computed(() => !!this.status.health()?.model.available);
}
