import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, raceWith, switchMap, takeWhile, throwError, timer } from 'rxjs';

/** A job the AI has not finished after this long is given up on: the student can ask again. */
const SLOW_AFTER_MS = 240_000;

import {
  AdvisorAnswer, Application, Catalogue, Company, Freshness, HelpAnswer, InterviewPrep, ApplicationsView, AppStatus, CompanyBatch, CompanyPartial,
  CompanyRow, ExperienceResult, Health, InternshipOffer, Job, Letter, Metrics, Objective, OfferSearch, PdfResult,
  FormatIssue, MailFix, MailMessage, MailStatus, MailThread, MailTriage, Resume, ResumeData, ResumeGraphContext, ResumeImport, ResumeList, ResumeProposal, ResumeRender, ResumeReview, SkillsReport,
  TargetOptions,
} from './models';

const API = '/api';

/** Every call the interface makes. Long tasks return a job that is polled. */
@Injectable({ providedIn: 'root' })
export class Api {
  private http = inject(HttpClient);

  health() { return this.http.get<Health>(`${API}/health`); }
  metrics() { return this.http.get<Metrics>(`${API}/metrics`); }

  readPdf(file: File) {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<PdfResult>(`${API}/cv/pdf`, form);
  }

  objective(cvText: string) {
    return this.http.post<{ objective: Objective | null; titles?: string[] }>(`${API}/cv/objective`, { cv_text: cvText });
  }

  matchExperiences(experiences: string[], topN = 5, useReranker = true, threshold: number | null = null) {
    return this.http.post<{ results: ExperienceResult[] }>(`${API}/occupations/match`,
      { experiences, top_n: topN, use_reranker: useReranker, threshold });
  }

  resolveTarget(text: string) {
    return this.http.post<TargetOptions>(`${API}/occupations/resolve`, { text });
  }

  skills(cvText: string, targetJob: string, targetUri: string | null = null) {
    return this.poll(this.http.post<Job<SkillsReport>>(`${API}/skills`,
      { cv_text: cvText, target_job: targetJob, target_uri: targetUri }));
  }

  ask(cvText: string, question: string) {
    return this.poll(this.http.post<Job<AdvisorAnswer>>(`${API}/advisor`, { cv_text: cvText, question }));
  }

  searchCompanies(targetJob: string, departement: string, cvText: string, targetUri: string | null = null) {
    return this.poll(this.http.post<Job<CompanyBatch, CompanyPartial>>(`${API}/companies/search`,
      { target_job: targetJob, target_uri: targetUri, departement, cv_text: cvText }));
  }

  companyCatalogue(targetJob: string, targetUri: string | null, departement: string, page = 1, perPage = 50,
                   level = 0, query = '') {
    return this.http.post<Catalogue>(`${API}/companies/catalogue`,
      { target_job: targetJob, target_uri: targetUri, departement, page, per_page: perPage, level, query });
  }
  companyFreshness() { return this.http.get<Freshness>(`${API}/companies/freshness`); }
  reportInvalidAddress(siren: string) {
    return this.poll(this.http.post<Job<Record<string, number>>>(`${API}/companies/${encodeURIComponent(siren)}/invalid`, {}));
  }
  companyCountries() { return this.http.get<{ code: string; name: string }[]>(`${API}/companies/countries`); }
  addCompany(website: string, name: string, country: string, targetJob: string, targetUri: string | null) {
    return this.poll(this.http.post<Job<{ company: Company; added: boolean }>>(`${API}/companies/add`,
      { website, name, country, target_job: targetJob, target_uri: targetUri }));
  }

  searchOffers(targetJob: string, departement: string, targetUri: string | null) {
    return this.poll(this.http.post<Job<OfferSearch>>(`${API}/offers/search`,
      { target_job: targetJob, target_uri: targetUri, departement }));
  }

  /** Track an application made through an offer's own page (it may have no SIREN). */
  addOfferApplication(offer: InternshipOffer, targetJob: string) {
    return this.http.post<Application>(`${API}/applications`, {
      company: { siren: offer.siren, name: offer.company, city: offer.city, website: offer.url, email: '' },
      target_job: targetJob, letter: `Candidature à l'offre « ${offer.title} » : ${offer.url}`, personalised: false });
  }

  resetCompanies() { return this.http.post<{ ok: boolean }>(`${API}/companies/reset`, {}); }

  letter(row: CompanyRow, targetJob: string, cvText: string) {
    return this.poll(this.http.post<Job<Letter>>(`${API}/letters`,
      { company: row.company, path: row.path, target_job: targetJob, cv_text: cvText }));
  }

  applications() { return this.http.get<ApplicationsView>(`${API}/applications`); }
  prepareInterview(id: string, cvText: string) {
    return this.poll(this.http.post<Job<InterviewPrep>>(`${API}/applications/${encodeURIComponent(id)}/interview`, { cv_text: cvText }));
  }

  addApplication(row: CompanyRow, targetJob: string, letter = '', personalised = false) {
    return this.http.post<Application>(`${API}/applications`,
      { company: row.company, target_job: targetJob, letter, personalised });
  }

  updateApplication(id: string, status: AppStatus, note = '') {
    return this.http.patch<Application>(`${API}/applications/${encodeURIComponent(id)}`, { status, note });
  }

  followUp(id: string) {
    return this.http.post<Application>(`${API}/applications/${encodeURIComponent(id)}/follow-up`, {});
  }

  removeApplication(id: string) {
    return this.http.delete<{ ok: boolean }>(`${API}/applications/${encodeURIComponent(id)}`);
  }

  // ------------------------------------------------------------- CVs
  resumes() { return this.http.get<ResumeList>(`${API}/resumes`); }
  resume(id: string) { return this.http.get<Resume>(`${API}/resumes/${encodeURIComponent(id)}`); }
  createResume(start: 'blank' | 'sample' | 'copy' | 'talk', title = '', copyOf: string | null = null,
               data: ResumeData | null = null) {
    return this.http.post<Resume>(`${API}/resumes`, { start, title, copy_of: copyOf, data });
  }
  importResumeText(text: string, base: ResumeData | null = null) {
    return this.poll(this.http.post<Job<ResumeImport>>(`${API}/resumes/import/text`, { text, base }));
  }
  importResumeGithub(username: string, base: ResumeData | null = null) {
    return this.poll(this.http.post<Job<ResumeImport>>(`${API}/resumes/import/github`, { username, base }));
  }
  /** Several sources at once: PDFs (own CV, Indeed, Europass), GitHub, text. */
  importResumeMix(pdfs: File[], github: string, text: string) {
    const form = new FormData();
    pdfs.forEach(f => form.append('pdfs', f));
    form.append('github', github);
    form.append('text', text);
    return this.poll(this.http.post<Job<ResumeImport>>(`${API}/resumes/import/mix`, form));
  }
  resumePhoto(file: File) {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<{ photo: string }>(`${API}/resumes/photo`, form);
  }
  saveResume(id: string, title: string, targetJob: string, data: ResumeData) {
    return this.http.put<Resume>(`${API}/resumes/${encodeURIComponent(id)}`, { title, target_job: targetJob, data });
  }
  deleteResume(id: string) { return this.http.delete<{ ok: boolean }>(`${API}/resumes/${encodeURIComponent(id)}`); }
  resumeChat(data: ResumeData, history: { role: 'user' | 'assistant'; content: string }[], targetJob: string,
             graph: ResumeGraphContext | null, resumeId = '', files: { name: string; text: string }[] = []) {
    return this.poll(this.http.post<Job<ResumeProposal>>(`${API}/resumes/chat`,
      { data, history, target_job: targetJob, graph, resume_id: resumeId, files }));
  }
  /** A photo, PDF, presentation, Word or Excel file, read as text for the CV assistant. */
  readResumeFile(file: File) {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<{ name: string; kind: string; text: string }>(`${API}/resumes/read-file`, form);
  }
  siteHelp(question: string, history: { role: 'user' | 'assistant'; content: string }[], page: string,
           hasCv: boolean, targetJob: string) {
    return this.poll(this.http.post<Job<HelpAnswer>>(`${API}/help`,
      { question, history, page, has_cv: hasCv, target_job: targetJob }));
  }
  // ---------------------------------------------------------------- the mailbox
  mailStatus() { return this.http.get<MailStatus>(`${API}/mail/status`); }
  mailImap(address: string, password: string, imapHost = '', smtpHost = '', smtpPort = 0) {
    return this.http.post<MailStatus>(`${API}/mail/imap`, { address, password, imap_host: imapHost, smtp_host: smtpHost, smtp_port: smtpPort });
  }
  mailDisconnect() { return this.http.post<MailStatus>(`${API}/mail/disconnect`, {}); }
  mailMessage(ref: string) { return this.http.get<MailMessage>(`${API}/mail/message/${encodeURIComponent(ref)}`); }
  mailInbox() { return this.poll(this.http.post<Job<{ threads: MailThread[] }>>(`${API}/mail/inbox`, {})); }
  mailSend(company: object, targetJob: string, subject: string, body: string, resumeId = '', personalised = false) {
    return this.http.post<Application>(`${API}/mail/send`, { company, target_job: targetJob, subject, body, resume_id: resumeId, personalised });
  }
  mailReply(key: string, body: string, followUp = false) {
    return this.http.post<Application>(`${API}/mail/reply/${encodeURIComponent(key)}`, { body, follow_up: followUp });
  }
  mailComplete(text: string, company: string, targetJob: string, cvText: string, context = '') {
    return this.poll(this.http.post<Job<{ continuation: string }>>(`${API}/mail/assist`, { mode: 'complete', text, company, target_job: targetJob, cv_text: cvText, context }));
  }
  mailFix(text: string, company: string, targetJob: string, cvText: string, context = '') {
    return this.poll(this.http.post<Job<{ fixes: MailFix[] }>>(`${API}/mail/assist`, { mode: 'fix', text, company, target_job: targetJob, cv_text: cvText, context }));
  }
  mailTriage(key: string, text: string) {
    return this.poll(this.http.post<Job<MailTriage>>(`${API}/mail/triage/${encodeURIComponent(key)}`, { text }));
  }

  reviewResume(data: ResumeData, targetJob: string) {
    return this.poll(this.http.post<Job<ResumeReview>>(`${API}/resumes/review`, { data, target_job: targetJob }));
  }
  acceptReview(data: ResumeData, operations: Record<string, unknown>[]) {
    return this.http.post<{ data: ResumeData; issues: FormatIssue[] }>(`${API}/resumes/review/accept`, { data, operations });
  }
  renderResume(data: ResumeData) { return this.http.post<ResumeRender>(`${API}/resumes/render`, { data }); }

  feedback(tab:'conseiller' | 'entreprises' | 'competences', useful: boolean, comment: string,
           context: Record<string, unknown>) {
    return this.http.post<{ ok: boolean }>(`${API}/feedback`, { tab, useful, comment, context });
  }

  /** Start a job, then poll it until it is done or failed, emitting each state. */
  private poll<T, P>(start: Observable<Job<T, P>>): Observable<Job<T, P>> {
    return start.pipe(
      switchMap(job => timer(0, 1200).pipe(
        switchMap(() => this.http.get<Job<T, P>>(`${API}/jobs/${job.id}`)),
        takeWhile(state => state.status === 'running', true),
        raceWith(timer(SLOW_AFTER_MS).pipe(switchMap(() => throwError(() => new SlowAnswer())))),
      )),
    );
  }
}

/** A sentence for the student out of whatever the server or network said. */
/** The AI took too long: said as it is, with the advice to ask again. */
export class SlowAnswer extends Error {
  constructor() { super("La plateforme met plus de temps que prévu. Relance la demande dans un instant."); }
}

export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (error instanceof HttpErrorResponse) {
    if (error.status === 0) return "Le serveur ne répond pas. Lance l'API (python -m backend).";
    const detail = error.error?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.map((d: { msg?: string }) => d.msg).join(' ; ');
    return `Erreur ${error.status}`;
  }
  return String(error);
}

/** Open the student's mail app with a prepared email. */
export function openMail(url: string) {
  if (url) window.location.href = url;
}
