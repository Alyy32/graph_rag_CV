import {
  ApplicationConfig,
  inject,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
  LOCALE_ID,
} from '@angular/core';
import { provideHttpClient, withFetch, withInterceptors } from '@angular/common/http';
import { provideRouter, withComponentInputBinding, withInMemoryScrolling } from '@angular/router';
import { MatIconRegistry } from '@angular/material/icon';

import { routes } from './app.routes';
import { I18n, LOCALES, storedLang } from './core/i18n';
import { AccountSync } from './core/account-sync';
import { Auth, sessionInterceptor } from './core/auth';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    { provide: LOCALE_ID, useFactory: () => LOCALES[storedLang()].angular },
    provideHttpClient(withFetch(), withInterceptors([sessionInterceptor])),
    provideRouter(routes, withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'top' })),   // page changes: core/cinema.ts
    // icons come from the self-hosted Material Symbols font, not Google's CDN
    provideAppInitializer(() => {
      inject(MatIconRegistry).setDefaultFontSetClass('material-symbols-outlined');
    }),
    // the interface's language (FR / EN / AR), its table loaded before the first page shows
    provideAppInitializer(() => inject(I18n).init()),
    // who is logged in, before the first page is chosen; then keep the profile in sync
    provideAppInitializer(() => {
      const ready = inject(Auth).load();
      inject(AccountSync);
      return ready;
    }),
  ],
};
