// Audit of the page shown, run in the browser (scripts/ui_audit.js): what a visitor would see broken.
// Returns { path, lang, overflow, offscreen, french, images, empties }.
(() => {
  const lang = document.documentElement.lang || 'fr';
  const vw = document.documentElement.clientWidth;
  const out = { path: location.pathname, lang, dir: document.documentElement.dir, overflow: 0, offscreen: [], french: [], images: [], empties: [], under: [] };
  out.overflow = Math.max(0, document.documentElement.scrollWidth - vw);
  const skip = 'script, style, textarea, input, select, code, pre, mat-icon, .material-symbols-outlined, [translate="no"], .no-i18n, canvas, svg';
  const visible = el => {
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  // French left on screen in another language (whole words typical of French)
  const FR = /\b(le|la|les|des|du|une|est|pour|avec|dans|sur|pas|qui|que|ton|tes|ta|tu|ce|cette|aux|ou|où|et|en|un|il|elle|nous|vous|ici|plus|déjà|être|été|ça|c’est|c'est|l’|d’|qu’)\b|[éèêàùçôî]/i;
  if (lang !== 'fr') {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const seen = new Set();
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.nodeValue || '').replace(/\s+/g, ' ').trim();
      const el = n.parentElement;
      if (!t || t.length < 3 || !el || el.closest(skip) || !visible(el) || seen.has(t)) continue;
      if (/[؀-ۿ]/.test(t) && lang === 'ar' && !FR.test(t.replace(/[؀-ۿ]+/g, ''))) continue;
      if (FR.test(t)) { seen.add(t); out.french.push(t.slice(0, 90)); }
    }
    for (const el of document.querySelectorAll('[placeholder], [aria-label], [title]')) {
      for (const a of ['placeholder', 'aria-label']) {
        const v = el.getAttribute(a);
        if (v && FR.test(v) && !el.closest(skip.replace('input, ', '').replace('textarea, ', ''))) out.french.push(`@${a}: ${v.slice(0, 70)}`);
      }
    }
  }
  // things pushed out of the screen sideways
  for (const el of document.querySelectorAll('main *, .page *, header *, nav *')) {
    if (el.closest('svg, canvas, .cinema, mat-icon, nav.rail') || !visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width > 4 && (r.right > vw + 2 || r.left < -2) && getComputedStyle(el).position !== 'fixed') {
      const label = (el.innerText || el.className || el.tagName).toString().replace(/\s+/g, ' ').slice(0, 50);
      if (out.offscreen.length < 8) out.offscreen.push(`${el.tagName.toLowerCase()} [${Math.round(r.left)}..${Math.round(r.right)}] ${label}`);
    }
  }
  // the rail must not cover the page's buttons and fields
  const rail = document.querySelector('nav.rail');
  if (rail) {
    const rr = rail.getBoundingClientRect();
    for (const el of document.querySelectorAll('main.content button, main.content a, main.content input')) {
      if (!visible(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.right > rr.left && r.left < rr.right && r.bottom > rr.top && r.top < rr.bottom && out.under.length < 5)
        out.under.push((el.innerText || el.getAttribute('aria-label') || el.tagName).replace(/\s+/g, ' ').slice(0, 40));
    }
  }
  for (const img of document.images) if (img.complete && img.naturalWidth === 0 && img.src) out.images.push(img.src.slice(0, 80));
  // empty buttons (no text, no label): an icon alone the screen reader cannot name
  for (const b of document.querySelectorAll('button:not([role=switch]), a[href]')) {
    if (!visible(b)) continue;
    const name = (b.getAttribute('aria-label') || b.getAttribute('title') || b.innerText.replace(/[-]/g, '')).trim();
    const iconOnly = b.querySelector('mat-icon') && !name.replace((b.querySelector('mat-icon')?.textContent || ''), '').trim();
    if ((!name || iconOnly) && out.empties.length < 5) out.empties.push(b.outerHTML.slice(0, 90));
  }
  out.french = out.french.slice(0, 25);
  return out;
})();
