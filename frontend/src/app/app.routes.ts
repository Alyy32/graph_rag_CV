import { Routes } from '@angular/router';

import { adminGuard, authGuard, guestGuard } from './core/auth';
import { cinemaLeave } from './core/cinema';

export interface NavItem { path: string; label: string; icon: string; hint: string; also?: string[]; }

/** The student's path, in order: each step can hold two pages (tabs). */
export const STEPS: NavItem[] = [
  { path: 'profil', label: 'Mon CV', icon: 'description', hint: 'Ton CV et le métier visé', also: ['cv'] },
  { path: 'competences', label: 'Mes compétences', icon: 'psychology', hint: 'Ce que tu as, ce qui manque', also: ['metiers'] },
  { path: 'entreprises', label: 'Où postuler', icon: 'apartment', hint: 'Les entreprises de ton domaine' },
  { path: 'candidatures', label: 'Mes candidatures', icon: 'outgoing_mail', hint: 'Le suivi et les relances' },
];
export const NAV: NavItem[] = [
  ...STEPS,
  { path: 'conseiller', label: 'Conseiller', icon: 'forum', hint: 'Pose tes questions' },
];

const pages: Routes = [
  { path: '', pathMatch: 'full', title: 'Orientation · stages et emplois', canActivate: [guestGuard], loadComponent: () => import('./pages/home/home').then(m => m.HomePage) },
  { path: 'connexion', title: 'Connexion', canActivate: [guestGuard], loadComponent: () => import('./pages/auth/login').then(m => m.LoginPage) },
  { path: 'mot-de-passe-oublie', title: 'Mot de passe oublié', canActivate: [guestGuard], loadComponent: () => import('./pages/auth/forgot').then(m => m.ForgotPage) },
  { path: 'reinitialiser', title: 'Nouveau mot de passe', loadComponent: () => import('./pages/auth/reset').then(m => m.ResetPage) },
  { path: 'inscription', title: 'Inscription', canActivate: [guestGuard], loadComponent: () => import('./pages/auth/register').then(m => m.RegisterPage) },
  { path: 'confidentialite', title: 'Confidentialité', loadComponent: () => import('./pages/legal/privacy').then(m => m.PrivacyPage) },
  { path: 'admin', title: 'Administration', canActivate: [authGuard, adminGuard], loadComponent: () => import('./pages/admin/admin').then(m => m.AdminPage) },
  { path: 'profil', title: 'Mon CV', canActivate: [authGuard], loadComponent: () => import('./pages/profile/profile').then(m => m.ProfilePage) },
  { path: 'cv', title: 'Mes CV', canActivate: [authGuard], loadComponent: () => import('./pages/resumes/resumes').then(m => m.ResumesPage) },
  { path: 'cv/:id', title: 'CV', canActivate: [authGuard], loadComponent: () => import('./pages/resumes/resume-editor').then(m => m.ResumeEditorPage) },
  { path: 'metiers', title: 'Métiers', canActivate: [authGuard], loadComponent: () => import('./pages/occupations/occupations').then(m => m.OccupationsPage) },
  { path: 'competences', title: 'Compétences', canActivate: [authGuard], loadComponent: () => import('./pages/skills/skills').then(m => m.SkillsPage) },
  { path: 'conseiller', title: 'Conseiller', canActivate: [authGuard], loadComponent: () => import('./pages/advisor/advisor').then(m => m.AdvisorPage) },
  { path: 'entreprises', title: 'Entreprises', canActivate: [authGuard], loadComponent: () => import('./pages/companies/companies').then(m => m.CompaniesPage) },
  { path: 'offres', title: 'Offres de stage', canActivate: [authGuard], loadComponent: () => import('./pages/offers/offers').then(m => m.OffersPage) },
  { path: 'candidatures', title: 'Candidatures', canActivate: [authGuard], loadComponent: () => import('./pages/applications/applications').then(m => m.ApplicationsPage) },
  { path: 'compte', title: 'Mon profil', canActivate: [authGuard], loadComponent: () => import('./pages/account/account').then(m => m.AccountPage) },
  { path: 'messagerie', title: 'Messagerie', canActivate: [authGuard], loadComponent: () => import('./pages/messagerie/messagerie').then(m => m.MessageriePage) },
  { path: 'performances', title: 'Pour le jury', canActivate: [authGuard], loadComponent: () => import('./pages/performance/performance').then(m => m.PerformancePage) },
  { path: '**', redirectTo: '' },
];

/** Every page leaves through the film transition (core/cinema.ts); redirects have no page to leave. */
export const routes: Routes = pages.map(r => r.loadComponent ? { ...r, canDeactivate: [...(r.canDeactivate ?? []), cinemaLeave] } : r);
