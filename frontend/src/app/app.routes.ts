import { Routes } from '@angular/router';

import { adminGuard, authGuard, guestGuard } from './core/auth';

export interface NavItem { path: string; label: string; icon: string; hint: string; }

export const NAV: NavItem[] = [
  { path: 'profil', label: 'Mon profil', icon: 'person', hint: 'Ton CV, ton métier visé' },
  { path: 'cv', label: 'Mes CV', icon: 'description', hint: 'Tes CV au format recommandé' },
  { path: 'metiers', label: 'Métiers', icon: 'work', hint: 'Le métier ESCO de chaque expérience' },
  { path: 'competences', label: 'Compétences', icon: 'psychology', hint: 'Acquises, déduites, manquantes' },
  { path: 'conseiller', label: 'Conseiller', icon: 'forum', hint: 'Pose tes questions' },
  { path: 'entreprises', label: 'Entreprises', icon: 'apartment', hint: 'Où envoyer ta candidature' },
  { path: 'candidatures', label: 'Candidatures', icon: 'outgoing_mail', hint: 'Le suivi et les relances' },
  { path: 'performances', label: 'Performances', icon: 'monitoring', hint: 'Les chiffres mesurés' },
];

export const routes: Routes = [
  { path: '', pathMatch: 'full', redirectTo: 'profil' },
  { path: 'connexion', title: 'Connexion', canActivate: [guestGuard], loadComponent: () => import('./pages/auth/login').then(m => m.LoginPage) },
  { path: 'inscription', title: 'Inscription', canActivate: [guestGuard], loadComponent: () => import('./pages/auth/register').then(m => m.RegisterPage) },
  { path: 'confidentialite', title: 'Confidentialité', loadComponent: () => import('./pages/legal/privacy').then(m => m.PrivacyPage) },
  { path: 'admin', title: 'Administration', canActivate: [authGuard, adminGuard], loadComponent: () => import('./pages/admin/admin').then(m => m.AdminPage) },
  { path: 'profil', title: 'Mon profil', canActivate: [authGuard], loadComponent: () => import('./pages/profile/profile').then(m => m.ProfilePage) },
  { path: 'cv', title: 'Mes CV', canActivate: [authGuard], loadComponent: () => import('./pages/resumes/resumes').then(m => m.ResumesPage) },
  { path: 'cv/:id', title: 'CV', canActivate: [authGuard], loadComponent: () => import('./pages/resumes/resume-editor').then(m => m.ResumeEditorPage) },
  { path: 'metiers', title: 'Métiers', canActivate: [authGuard], loadComponent: () => import('./pages/occupations/occupations').then(m => m.OccupationsPage) },
  { path: 'competences', title: 'Compétences', canActivate: [authGuard], loadComponent: () => import('./pages/skills/skills').then(m => m.SkillsPage) },
  { path: 'conseiller', title: 'Conseiller', canActivate: [authGuard], loadComponent: () => import('./pages/advisor/advisor').then(m => m.AdvisorPage) },
  { path: 'entreprises', title: 'Entreprises', canActivate: [authGuard], loadComponent: () => import('./pages/companies/companies').then(m => m.CompaniesPage) },
  { path: 'offres', title: 'Offres de stage', canActivate: [authGuard], loadComponent: () => import('./pages/offers/offers').then(m => m.OffersPage) },
  { path: 'candidatures', title: 'Candidatures', canActivate: [authGuard], loadComponent: () => import('./pages/applications/applications').then(m => m.ApplicationsPage) },
  { path: 'performances', title: 'Performances', canActivate: [authGuard], loadComponent: () => import('./pages/performance/performance').then(m => m.PerformancePage) },
  { path: '**', redirectTo: 'profil' },
];
