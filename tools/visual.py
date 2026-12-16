"""Visual proposal for portals whose production rule is not written yet.

It is used by `tools/annotate.py` and `tools/review.py` only. It reads the
rendered page, classifies each visible story link as a main headline, a
secondary link (bullet/related) or a columnist, and gives main headlines a rank
by screen order with a lift for stories with a large image. The production slot
builder reads stored HTML and uses the written rule in `slots/<portal>.py`; this
module is a review aid, not the collection path.
"""

from __future__ import annotations

from slots.common import WEIGHTS, Slot, finalize

VISUAL_TOKENS = [
    "mais-lidas", "maislidas", "most-read", "mostread", "ultimas", "últimas",
    "newsletter", "publicidade", "patrocin", "banner", "horoscopo", "horóscopo",
    "previsao", "previsão", "cookie", "lgpd", "clube", "assine", "compartilh",
    "share", "podcast", "keen-slider", "carouselwrap", "menu", "header",
    "footer", "sidebar",
]

VISUAL_JS = """
(cfg) => {
  const hosts = cfg.hosts || [];
  const weights = cfg.weights || {};
  const maxMain = cfg.maxMain || 10;
  const tokens = cfg.tokens || [];
  const normHost = (h) => h.replace(/^www\\./, '').toLowerCase();
  const hostOk = (h) => hosts.some(x => h === x || h.endsWith('.' + x));

  // Classify by the nearest ancestors. Header, nav, footer and aside are out;
  // "colunista" is a columnist, "related/subhead/list-links" is secondary.
  const kindOf = (a) => {
    let n = a;
    for (let i = 0; i < 12 && n; i++) {
      const tag = (n.tagName || '').toUpperCase();
      if (tag === 'HEADER' || tag === 'NAV' || tag === 'FOOTER' || tag === 'ASIDE') return null;
      const c = (String(n.className || '') + ' ' + String(n.id || '')).toLowerCase();
      if (tokens.some(t => c.includes(t))) return null;
      if (c.includes('colunista') || c.includes('columnist') || c.includes('opiniao') ||
          c.includes('opinioes') || c.includes('editorial') || c.includes('coluna')) return 'columnist';
      if (c.includes('related') || c.includes('relacionad') || c.includes('bullet ') ||
          c.includes('bullets') || c.includes('list-links') || c.includes('leia') ||
          c.includes('veja') || c.includes('also')) return 'secondary';
      n = n.parentElement;
    }
    return 'main';
  };

  const imageArea = (a) => {
    let n = a;
    for (let i = 0; i < 3 && n; i++) {
      const img = n.querySelector ? n.querySelector('img') : null;
      if (img) {
        const r = img.getBoundingClientRect();
        return Math.max(0, r.width * r.height);
      }
      n = n.parentElement;
    }
    return 0;
  };

  const items = [];
  const byKey = new Map();
  for (const a of document.querySelectorAll('a[href]')) {
    const r = a.getBoundingClientRect();
    if (r.width < 40 || r.height < 8) continue;
    if (r.right < 0 || r.left > window.innerWidth) continue;
    const text = (a.innerText || '').trim().replace(/\\s+/g, ' ');
    if (text.length < 20) continue;
    if (text === text.toUpperCase() && text.length < 60) continue;
    let u;
    try { u = new URL(a.href, location.href); } catch (e) { continue; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') continue;
    if (!hostOk(normHost(u.hostname))) continue;
    const path = u.pathname.replace(/\\/+$/, '') || '/';
    if (path === '/') continue;
    if (/\\/(tag|tags|autor|autores|busca|menu|assine|login|newsletters?|clube|horoscopo|previsao)(\\/|$)/i.test(path)) continue;
    const kind = kindOf(a);
    if (!kind) continue;

    const key = normHost(u.hostname) + path;
    const item = {
      key, kind, rank_hint: null,
      url: u.protocol + '//' + normHost(u.hostname) + path,
      text, el: a,
      x: r.left + window.scrollX, y: r.top + window.scrollY
    };
    if (byKey.has(key)) {
      const old = byKey.get(key);
      if (kind === 'main' && old.kind !== 'main') old.kind = 'main';
      continue;
    }
    byKey.set(key, item);
    items.push(item);
  }

  items.sort((a, b) => (Math.round(a.y / 40) - Math.round(b.y / 40)) || a.x - b.x || a.y - b.y);

  // Visual proposal: main rank is screen order. The written rule for a portal
  // can lift a big-image story later; this page only needs a stable proposal.
  const mains = items.filter(it => it.kind === 'main');
  mains.forEach((it, i) => { it.mainRank = i + 1; });

  const tenth = items.findIndex(it => it.kind === 'main' && it.mainRank === maxMain);
  const limit = tenth >= 0 ? tenth : items.length - 1;
  const chosen = items.filter((it, i) =>
    (it.kind === 'main' && it.mainRank <= maxMain) || (it.kind !== 'main' && i <= limit)
  );

  let bottom = 0;
  chosen.forEach((it, i) => {
    const r = it.el.getBoundingClientRect();
    bottom = Math.max(bottom, it.y + r.height);
    const isMain = it.kind === 'main';
    const label = isMain ? it.mainRank : (it.kind === 'columnist' ? weights.columnist : weights.secondary);
    const color = isMain ? '#d40000' : (it.kind === 'columnist' ? '#4f5b52' : '#a35b00');
    it.el.style.outline = `3px solid ${color}`;
    it.el.style.outlineOffset = '2px';
    const badge = document.createElement('div');
    badge.textContent = label;
    badge.style.cssText = [
      'position:absolute',
      `left:${Math.max(2, it.x - (isMain ? 36 : 30))}px`,
      `top:${Math.max(0, it.y + 2)}px`,
      'z-index:2147483647',
      `background:${color}`,
      'color:#fff',
      isMain ? 'font:700 20px/28px Arial,sans-serif' : 'font:700 13px/18px Arial,sans-serif',
      'padding:0 7px',
      'border-radius:3px',
      'box-shadow:0 1px 4px rgba(0,0,0,.4)',
      'pointer-events:none'
    ].join(';');
    document.body.appendChild(badge);
  });

  return {
    missing: [],
    bottom,
    height: document.documentElement.scrollHeight,
    rows: chosen.map((it, i) => ({
      slot: i + 1,
      url: it.url,
      headline: it.text,
      block: it.kind,
      kind: it.kind,
      rank_hint: null,
      main_rank: it.kind === 'main' ? it.mainRank : null,
      weight: it.kind === 'main' ? null : (it.kind === 'columnist' ? weights.columnist : weights.secondary)
    }))
  };
}
"""


def visual_rows(page, portal: dict, max_main: int = 10):
    result = page.evaluate(VISUAL_JS, {
        "hosts": portal["hosts"],
        "tokens": VISUAL_TOKENS,
        "weights": {
            "secondary": WEIGHTS["secondary"],
            "columnist": WEIGHTS["columnist"],
        },
        "maxMain": max_main,
    })
    rows = [
        Slot(
            slot=r["slot"],
            url=r["url"],
            headline=r["headline"],
            block=r["block"],
            kind=r["kind"],
            rank_hint=r.get("rank_hint"),
            main_rank=r.get("main_rank"),
        )
        for r in result["rows"]
    ]
    rows = finalize(rows, WEIGHTS)
    return [r for r in rows if r.in_pulse], result
