import { Injectable, signal } from '@angular/core';

export type Lang = 'fr' | 'en' | 'ar';
/** for dates and numbers: Angular's locale, and Intl's (Latin digits in Arabic, as the rest of the page) */
export const LOCALES: Record<Lang, { angular: string; intl: string; numbers: string }> = {
  fr: { angular: 'fr-FR', intl: 'fr-FR', numbers: 'fr-FR' },
  en: { angular: 'en-GB', intl: 'en-GB', numbers: 'en-GB' },
  // Arabic words and months, numbers written the French way (4 324, 58 %, 0,75)
  ar: { angular: 'ar-FR', intl: 'ar-u-nu-latn', numbers: 'fr-FR' },
};
export function storedLang(): Lang {
  try {
    const v = localStorage.getItem('orientation-graphrag:lang');
    if (v === 'fr' || v === 'en' || v === 'ar') return v;
  } catch { /* private mode */ }
  return 'fr';
}
export const intlLocale = () => LOCALES[storedLang()].intl;
export const numberLocale = () => LOCALES[storedLang()].numbers;

export const LANGS: { id: Lang; label: string; short: string }[] = [
  { id: 'fr', label: 'Français', short: 'FR' },
  { id: 'en', label: 'English', short: 'EN' },
  { id: 'ar', label: 'العربية', short: 'ع' },
];
const KEY = 'orientation-graphrag:lang';
const ATTRS = ['placeholder', 'aria-label', 'title'];
/** never translated: what the student or a company wrote, the CV, the AI's answers, code */
const SKIP = 'script, style, textarea, input, select, code, pre, mat-icon, .material-symbols-outlined, [contenteditable], [translate="no"], .no-i18n';
/** fields: their text is never touched, their placeholder / label is */
const FIELDS = 'input, textarea, select';
const NEVER = '[translate="no"], .no-i18n';

interface Pattern { re: RegExp; to: string[] }

/**
 * The interface in French, English or Arabic. The pages are written in French; in another language
 * every text the page shows (and its placeholders, labels, tooltips) is looked up in a table made
 * from those French sentences (scripts/extract_ui_strings.py, translate_ui.py) and swapped as the page
 * renders: a MutationObserver follows Angular's updates. A sentence with values ("Lettre pour {}")
 * is matched as a pattern, the values kept. Arabic turns the page right to left.
 */
@Injectable({ providedIn: 'root' })
export class I18n {
  readonly lang = signal<Lang>(I18n.stored());
  /** bumped when a table is loaded: what reads t() in a computed() follows the language */
  readonly loaded = signal(0);
  private exact = new Map<string, string>();
  /** French ESCO name -> its official name in this language (scripts/make_esco_labels.py) */
  private esco = new Map<string, string>();
  private patterns: Pattern[] = [];
  /** text node -> its French text, and the text we wrote in it (to tell our writes from Angular's) */
  private french = new WeakMap<Node, string>();
  private written = new WeakMap<Node, string>();
  private frenchAttr = new WeakMap<Element, Record<string, string>>();
  private observer?: MutationObserver;
  private titleFrench = '';

  private static stored(): Lang {
    try {
      const v = localStorage.getItem(KEY) as Lang | null;
      if (v && LANGS.some(l => l.id === v)) return v;
    } catch { /* private mode */ }
    return 'fr';
  }

  /** Called once at start: the page is in the remembered language from its first paint. */
  init(): Promise<void> { return this.set(this.lang(), false); }

  async set(lang: Lang, remember = true) {
    if (remember) { try { localStorage.setItem(KEY, lang); } catch { /* private mode */ } }
    this.lang.set(lang);
    const html = document.documentElement;
    html.lang = lang;
    html.dir = lang === 'ar' ? 'rtl' : 'ltr';
    this.observer?.disconnect();
    if (lang === 'fr') { this.restore(document.body); this.restoreTitle(); return; }
    try {
      const [table, esco] = await Promise.all([
        fetch(`/i18n/${lang}.json`, { cache: 'no-cache' }).then(r => r.json()) as Promise<Record<string, string>>,
        // the official ESCO names of jobs and skills, where ESCO has this language (English: yes, Arabic: no)
        lang === 'en' ? fetch('/i18n/esco_en.json').then(r => r.json()).catch(() => ({})) as Promise<Record<string, string>>
                      : Promise.resolve({} as Record<string, string>),
      ]);
      if (this.lang() !== lang) return;                 // another choice was made meanwhile
      this.load(table);
      this.esco = new Map(Object.entries(esco));
      this.loaded.update(n => n + 1);
    } catch { return; }
    this.restore(document.body);                         // from the French, not from the previous language
    this.walk(document.body);
    this.translateTitle();
    this.observer = new MutationObserver(records => this.changed(records));
    this.observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    const title = document.querySelector('title');
    if (title) this.observer.observe(title, { childList: true, characterData: true, subtree: true });
  }

  /** The translation of one French sentence (for code that builds text itself). */
  t(french: string): string {
    this.loaded();
    if (this.lang() === 'fr') return french;
    return this.lookup(french) ?? french;
  }

  // ---------------------------------------------------------------- the table
  private load(table: Record<string, string>) {
    this.exact.clear();
    this.patterns = [];
    for (const [fr, to] of Object.entries(table)) {
      if (!fr.includes('{}')) { this.exact.set(fr, to); continue; }
      // a pattern that is almost only values ("{} à {}") would rewrite the student's own words: not used
      if ((fr.replace(/\{\}/g, '').match(/[A-Za-zÀ-ÿ]/g) ?? []).length < 5) continue;
      const parts = fr.split('{}').map(p => p.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+'));
      this.patterns.push({ re: new RegExp('^' + parts.join('([\\s\\S]+?)') + '$'), to: to.split('{}') });
    }
    // the most specific first: longer fixed text wins over a pattern that is almost only values
    this.patterns.sort((a, b) => b.re.source.length - a.re.source.length);
  }

  private lookup(text: string): string | null {
    const key = text.replace(/\s+/g, ' ').trim();
    if (!key || !/[A-Za-zÀ-ÿ]/.test(key)) return null;
    const hit = this.exact.get(key) ?? this.esco.get(key);
    if (hit !== undefined) return hit;
    if (key.length > 600) return null;
    for (const p of this.patterns) {
      const m = p.re.exec(key);
      if (!m) continue;
      let out = p.to[0];
      for (let i = 1; i < p.to.length; i++) {
        const value = m[i] ?? '';
        // values (names, numbers, the student's words) stay as they are -- an official ESCO name excepted
        out += (this.esco.get(value.trim()) ?? value) + p.to[i];
      }
      return out;
    }
    // "web developer · 58 %": a label made of pieces, where only an ESCO name is translated
    if (this.esco.size && key.includes(' · ')) {
      const parts = key.split(' · ');
      const mapped = parts.map(part => this.esco.get(part.trim()) ?? part);
      if (mapped.some((m, i) => m !== parts[i])) return mapped.join(' · ');
    }
    return null;
  }

  // ---------------------------------------------------------------- the page
  private skipped(el: Element | null): boolean {
    return !!el && !!el.closest(SKIP);
  }

  private walk(root: Node) {
    if (root.nodeType === Node.TEXT_NODE) { this.text(root as Text); return; }
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    const el = root as Element;
    // a field's value is the student's, but its placeholder and label are the interface's
    if (el.matches(FIELDS) && !el.closest(NEVER)) { this.attrs(el); return; }
    if (this.skipped(el)) return;
    this.attrs(el);
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: n => {
        if (n.nodeType !== Node.ELEMENT_NODE) return NodeFilter.FILTER_ACCEPT;
        const e = n as Element;
        if (e.matches(FIELDS) && !e.closest(NEVER)) { this.attrs(e); return NodeFilter.FILTER_REJECT; }
        return e.matches(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.nodeType === Node.TEXT_NODE) this.text(n as Text); else this.attrs(n as Element);
    }
  }

  private text(node: Text) {
    const now = node.nodeValue ?? '';
    if (this.written.get(node) === now) return;          // our own translation, seen again
    if (this.skipped(node.parentElement)) return;
    const translated = this.lookup(now);
    this.french.set(node, now);
    if (translated === null) { this.written.delete(node); return; }
    const lead = now.match(/^\s*/)![0], tail = now.match(/\s*$/)![0];
    const value = lead + translated + tail;
    this.written.set(node, value);
    if (value !== now) node.nodeValue = value;
  }

  private attrs(el: Element) {
    for (const name of ATTRS) {
      const now = el.getAttribute(name);
      if (!now) continue;
      const saved = this.frenchAttr.get(el) ?? {};
      if (saved[`${name}:out`] === now) continue;
      const translated = this.lookup(now);
      if (translated === null) continue;
      saved[name] = now;
      saved[`${name}:out`] = translated;
      this.frenchAttr.set(el, saved);
      el.setAttribute(name, translated);
    }
  }

  private changed(records: MutationRecord[]) {
    for (const r of records) {
      if (r.type === 'characterData') this.text(r.target as Text);
      else if (r.type === 'attributes') this.attrs(r.target as Element);
      else {
        r.addedNodes.forEach(n => this.walk(n));
        if (r.target === document.querySelector('title') || (r.target as Element).tagName === 'TITLE') this.translateTitle();
      }
    }
  }

  private restore(root: Node) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let n: Node | null = root; n; n = walker.nextNode()) {
      if (n.nodeType === Node.TEXT_NODE) {
        const fr = this.french.get(n);
        if (fr !== undefined && this.written.get(n) === n.nodeValue) n.nodeValue = fr;
        this.written.delete(n);
      } else if (n.nodeType === Node.ELEMENT_NODE) {
        const saved = this.frenchAttr.get(n as Element);
        if (saved) {
          for (const name of ATTRS) {
            if (saved[name] !== undefined && (n as Element).getAttribute(name) === saved[`${name}:out`]) (n as Element).setAttribute(name, saved[name]);
          }
          this.frenchAttr.delete(n as Element);
        }
      }
    }
  }

  private translateTitle() {
    const now = document.title;
    if (now === this.written.get(document) ) return;
    this.titleFrench = now;
    const out = this.lookup(now);
    if (out !== null) { this.written.set(document, out); document.title = out; }
  }

  private restoreTitle() {
    if (this.titleFrench && document.title === this.written.get(document)) document.title = this.titleFrench;
    this.written.delete(document);
  }
}
