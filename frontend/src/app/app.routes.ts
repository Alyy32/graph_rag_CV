import { Routes } from '@angular/router';

export interface NavItem { path: string; label: string; icon: string; hint: string; }

export const NAV: NavItem[] = [
  { path: 'profil', label: 'Mon profil', icon: 'person', hint: 'Ton CV, ton métier visé' },
  { path: 'metiers', label: 'Métiers', icon: 'work', hint: 'Le métier ESCO de chaque expérience' },
  { path: 'competences', label: 'Compétences', icon: 'psychology', hint: 'Acquises, déduites, manquantes' },
  { path: 'conseiller', label: 'Conseiller', icon: 'forum', hint: 'Pose tes questions' },
  { path: 'entreprises', label: 'Entreprises', icon: 'apartment', hint: 'Où envoyer ta candidature' },
  { path: 'offres', label: 'Offres de stage', icon: 'work_history', hint: 'Publiées par les entreprises' },
  { path: 'candidatures', label: 'Candidatures', icon: 'outgoing_mail', hint: 'Le suivi et les relances' },
  { path: 'performances', label: 'Performances', icon: 'monitoring', hint: 'Les chiffres mesurés' },
];

export const routes: Routes = [
  { path: '', pathMatch: 'full', redirectTo: 'profil' },
  { path: 'profil', title: 'Mon profil', loadComponent: () => import('./pages/profile/profile').then(m => m.ProfilePage) },
  { path: 'metiers', title: 'Métiers', loadComponent: () => import('./pages/occupations/occupations').then(m => m.OccupationsPage) },
  { path: 'competences', title: 'Compétences', loadComponent: () => import('./pages/skills/skills').then(m => m.SkillsPage) },
  { path: 'conseiller', title: 'Conseiller', loadComponent: () => import('./pages/advisor/advisor').then(m => m.AdvisorPage) },
  { path: 'entreprises', title: 'Entreprises', loadComponent: () => import('./pages/companies/companies').then(m => m.CompaniesPage) },
  { path: 'offres', title: 'Offres de stage', loadComponent: () => import('./pages/offers/offers').then(m => m.OffersPage) },
  { path: 'candidatures', title: 'Candidatures', loadComponent: () => import('./pages/applications/applications').then(m => m.ApplicationsPage) },
  { path: 'performances', title: 'Performances', loadComponent: () => import('./pages/performance/performance').then(m => m.PerformancePage) },
  { path: '**', redirectTo: 'profil' },
];
