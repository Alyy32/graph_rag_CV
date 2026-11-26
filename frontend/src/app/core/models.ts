export type JobStatus = 'running' | 'done' | 'error';

export interface Job<T, P = unknown> {
  id: string;
  kind: string;
  status: JobStatus;
  progress: { step?: string; found?: number; tried?: number; seconds?: number };
  partial: P | null;
  result: T | null;
  error: string | null;
  seconds: number;
}

export interface InternshipOffer {
  source: string; source_id: string; title: string; company: string; url: string;
  city: string; postcode: string; departement: string; published: string; description: string;
  contract: string; siren: string; kind: 'stage' | 'alternance'; duration: string; start: string;
  occupation_uri: string; occupation: string; relevance: 'même métier' | 'métier voisin' | 'même famille'; reason: string;
}

export interface OfferSearch {
  occupation: { uri: string; title: string };
  offers: InternshipOffer[];
  stats: { france_travail: boolean; france_travail_error?: string; sources: Record<string, number>;
    read: number; not_internship: number; off_field: number; kept: number;
    feeds?: { companies: number; with_feed: number; with_markup: number } };
}

export interface Health {
  graph: { backend: string; occupations: number; skills: number; relations: number; companies: number };
  model: { name: string; available: boolean };
  france_travail: boolean;
  models_loaded: boolean;
  loading: boolean;
  error: string;
}

export interface Objective { sentence: string; kind: string; job: string; duration: string; start: string; studies: string }
export interface PdfResult { text: string; titles: string[]; note: string; objective: Objective | null }

export interface TargetOption { uri: string; title: string; title_en: string; confidence: number }
export interface TargetOptions { cleaned: string; empty: boolean; options: TargetOption[] }

export interface OccupationMatch {
  uri: string; title: string; title_en: string; isco: string;
  cosine: number; reranker: number; confidence: number;
}

export interface ExperienceResult {
  experience: string;
  verdict: 'confiant' | 'ambigu' | 'incertain';
  confidence: number; margin: number; isco_consensus: number;
  matches: OccupationMatch[];
  description: string;
  related?: { uri: string; title: string; jaccard: number }[];
  skills?: string[];
}

export interface Skill { uri: string; label: string; label_en: string; evidence: string; method: string; score: number }

export interface GapItem { label: string; label_en: string; because: string[] | string | null; via?: string; score?: number }

export interface SkillsReport {
  skills: { exact: Skill[]; semantic: Skill[]; activity: Skill[] };
  technologies: { name: string; category: string; hot: boolean; linked: boolean }[];
  unmatched: string[];
  gap: null | {
    occupation: { uri: string; title: string; title_en: string };
    coverage: number; required: number;
    coverage_with_plausible: number; coverage_with_deduced: number;
    covered: GapItem[]; plausible: GapItem[]; deduced: GapItem[];
    missing: string[]; transversal: number; graph_expansion: boolean;
  };
}

export interface AdvisorAnswer {
  answer: string;
  audit: {
    tools: { tool: string; args: Record<string, string> }[];
    resolved_job: string | null; seconds: number; steps: number;
    deduced: { label: string; because: string }[];
    companies: number; grounded: number; invented: string[]; invented_contacts: string[];
  };
}

export interface Company {
  siren: string; name: string; display_name: string; city: string; address?: string; headcount?: string;
  website: string; email: string; email_kind: string; source_page: string; naf: string;
  departement?: string; siren_on_site?: boolean; official_page: string;
}

export interface CompanyPath {
  occupation: string; occupation_fr: string; occupation_uri: string;
  sector: string; sector_label: string; naf: string;
  shared_skills: string[]; skills_fr: string[]; weight: number;
}

export interface CompanyRow { company: Company; path: CompanyPath; standard_mailto: string }

export interface CompanyBatch {
  occupation: { uri: string; title: string };
  companies: CompanyRow[];
  collected: number;
  exhausted: boolean;
  sectors: string[];
}

export interface CompanyPartial { occupation: { uri: string; title: string }; ready: CompanyRow[] }

export interface Letter {
  text: string; company: string; target_job: string;
  site_facts_used: string[]; cv_lines_used: string[]; unsupported: string[];
  site_facts_offered: number; seconds: number; generic: boolean; error: string;
  mailto: string; mailto_too_long: boolean;
}

export type AppStatus = 'envoyée' | 'relancée' | 'entretien' | 'offre' | 'refus' | 'abandonnée';
export const STATUSES: AppStatus[] = ['envoyée', 'relancée', 'entretien', 'offre', 'refus', 'abandonnée'];

export interface Application {
  id: string; siren: string; name: string; display_name: string; city: string; email: string;
  website: string; target_job: string; sent: string; status: AppStatus; follow_ups: number;
  personalised: boolean; letter: string; official_page: string;
  history: { date: string; status: AppStatus; note: string }[];
  follow_up_on: string | null; due: boolean; follow_up_mailto: string | null;
}

export interface ApplicationsView {
  items: Application[];
  summary: { total: number; by_status: Record<AppStatus, number>; due: number; answered: number; answer_rate: number | null };
}

export interface Metrics {
  sections: {
    title: string; intro?: string;
    kpis?: { label: string; value: string; note: string }[];
    table?: { caption?: string; headers: string[]; rows: string[][]; highlight?: number };
  }[];
  architecture: { step: string; text: string }[];
}
