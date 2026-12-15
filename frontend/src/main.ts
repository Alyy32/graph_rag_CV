import { registerLocaleData } from '@angular/common';
import localeAr from '@angular/common/locales/ar';
import localeEnGb from '@angular/common/locales/en-GB';
import localeFr from '@angular/common/locales/fr';
import { ɵLocaleDataIndex as Index } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';

import { App } from './app/app';
import { appConfig } from './app/app.config';

registerLocaleData(localeFr);
registerLocaleData(localeEnGb);
// Arabic with French numbers (4 324 · 58 % · 0,75): Arabic months and words, the French way of writing numbers
const localeArFr = [...localeAr] as unknown[];
localeArFr[Index.LocaleId] = 'ar-fr';
localeArFr[Index.NumberSymbols] = localeFr[Index.NumberSymbols];
localeArFr[Index.NumberFormats] = localeFr[Index.NumberFormats];
registerLocaleData(localeArFr, 'ar-FR');

bootstrapApplication(App, appConfig)
  .catch((err) => console.error(err));
