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
  stats: { sources: Record<string, number>;
    read: number; not_internship: number; off_field: number; kept: number;
    feeds?: { companies: number; with_feed: number; with_markup: number } };
}

export interface Health {
  graph: { backend: string; occupations: number; skills: number; relations: number; companies: number };
  model: { name: string; available: boolean; remote?: boolean };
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
  country?: string; origin?: string;
}

export interface CompanyPath {
  occupation: string; occupation_fr: string; occupation_uri: string;
  sector: string; sector_label: string; naf: string;
  shared_skills: string[]; skills_fr: string[]; weight: number;
}

export interface Freshness {
  base_date: string | null; updated_until: string | null; last_run: string | null; last_error: string;
  verified: { email?: number; site?: number; last_checked?: string | null };
}
export interface InterviewPrep {
  company: string[]; questions: { question: string; why: string; hint?: string; from_cv?: string }[];
  ask_them: string[]; tips: string[]; dropped: { question: string; hint: string; why: string }[];
  site_read: boolean; company_name: string; target_job: string;
}
export interface CatalogueRow {
  siren: string; name: string; town: string; departement: string; address?: string; distance_km: number | null;
  headcount: string; naf: string; level: 1 | 2 | 3; band: number; related: boolean; occupation: string;
  email: string; email_kind: string; website: string; apply_page: string; official_page: string; mailto: string;
  suggested_sector?: string | null; naf_label?: string;
  lat?: number | null; lon?: number | null;
}
export interface Catalogue {
  total: number; shown?: number; page: number; per_page: number; pages: number; levels: Record<string, number>;
  bands: Record<string, number>; related_jobs: string[]; companies: CatalogueRow[];
  suggested_sectors?: { code: string; label: string }[];
  centre?: [number, number] | null;
  occupation: { uri: string; title: string }; seconds: number;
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
  mail?: { thread: string; message_id: string; subject: string; to: string; cv?: boolean; at?: string };
  triage?: MailTriage & { at: string };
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

// ---------------------------------------------------------------- CVs
export interface ResumeLink { label: string; url: string; }
export interface ResumeHeader {
  full_name: string; title: string; specialty: string; location: string; phone: string; email: string;
  links: ResumeLink[]; objective: string; mobility: string; photo?: string;
}
export interface ResumeSkill { category: string; items: string; }
export interface ResumeExperience {
  role: string; project: string; dates: string; organization: string; place: string; bullets: string[];
}
export interface ResumeProject { title: string; tag: string; dates: string; bullets: string[]; }
export interface ResumeEducation { school: string; degree: string; dates: string; details: string; }
export interface ResumeExtra { label: string; text: string; }
export interface ResumeData {
  header: ResumeHeader; profile: string; skills: ResumeSkill[]; experience: ResumeExperience[];
  projects: ResumeProject[]; education: ResumeEducation[]; extras: ResumeExtra[]; projects_title: string;
  layout?: { spacing: string };
}
export interface ResumeSummary { id: string; title: string; target_job: string; updated_at: string | null; created_at: string | null; }
export interface Resume extends ResumeSummary { data: ResumeData; }
export interface ResumeList {
  resumes: ResumeSummary[]; max: number; limits: Record<string, number>; extra_labels: string[];
}
export interface FormatIssue { level: 'error' | 'warning'; where: string; message: string; }
export interface ResumeRender { pdf: string; pages: number; issues: FormatIssue[]; images: string[]; }
export interface ResumeImport {
  data: ResumeData; source: 'text' | 'github' | 'mix';
  dropped: { where: string; text: string; source?: string }[];
  problems?: { source: string; error: string }[];
  sources?: string[];
}
export interface ResumeGraphContext {
  occupation: string; target: string; coverage: number;
  covered: string[]; deduced: string[]; missing: string[];
}
export interface HelpLink { label: string; path?: string; url?: string; }
export interface HelpAnswer { message: string; links: HelpLink[]; }
export interface ResumeProposal {
  message: string; questions: string[]; applied: string[];
  rejected: { operation: string; why: string; value: string }[];
  data: ResumeData; graph: ResumeGraphContext | null; issues: FormatIssue[];
  reserve?: { id: string; origin: string; title: string }[];
}

/** The CV read line by line (resume_review.py): each suggestion is one checked operation. */
export interface ReviewSuggestion {
  id: string; section: string; where: string; before: string; after: string; why: string;
  operation: Record<string, unknown>;
}
export interface ReviewQuestion { id: string; about: string; line?: string; question: string; }
export interface ReviewScore { section: string; label: string; score: number; note: string; }
export interface ResumeReview {
  summary: string; scores: ReviewScore[]; suggestions: ReviewSuggestion[]; questions: ReviewQuestion[];
  dropped: number; coverage?: number | null; occupation?: string | null;
}

/** The student's own mailbox, connected to the platform (backend/mailbox.py). */
export interface MailStatus { connected: boolean; provider: '' | 'gmail' | 'outlook' | 'imap'; address: string;
  providers: { gmail: boolean; outlook: boolean; imap: boolean }; }
export interface MailMessage { id: string; from: string; to?: string; subject: string; date: string; mine: boolean;
  snippet: string; text?: string; files?: string[]; unread?: boolean; message_id?: string; loose?: boolean; }
export interface MailThread { application: Application; messages: MailMessage[]; replied: boolean; unread: boolean; last: string; }
export interface MailFix { id: string; before: string; after: string; why: string; kind: string; }
export interface MailTriage { intent: 'entretien' | 'refus' | 'information' | 'offre' | 'accuse' | 'autre'; summary: string;
  status: '' | 'entretien' | 'refus' | 'offre'; todo: string; reply: string; }
