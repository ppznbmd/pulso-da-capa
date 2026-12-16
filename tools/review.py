"""Build one local page to review the 30 slots of every portal.

    uv run --with "playwright" --with "selectolax" --with "requests" \
        python tools/review.py [portal ...]

For each portal it opens the live homepage, runs the portal's slot rule, saves
an annotated screenshot in `out/annotated/` and writes `out/review/index.html`
with the image, the first 10 headlines, the rule in plain words and a notes box.
The 30-slot list is still stored for the archive; this page reviews only the 10
slots that count in the pulse.

The page is local and offline. Notes are kept in the browser (localStorage) and
can be downloaded as JSON or copied as text. Nothing is sent anywhere.

Default portals: all nine in `config/portals.json`. Pass portal ids to review
only some of them.
"""

from __future__ import annotations

import datetime as dt
import html
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.annotate import OUT as ANNOTATED_DIR, annotate  # noqa: E402

OUT = ROOT / "out" / "review"
PORTALS_FILE = ROOT / "config" / "portals.json"


def summary_for(portal_id: str) -> str:
    try:
        module = importlib.import_module(f"slots.{portal_id}")
    except Exception:
        return "Regra ainda não escrita."
    summary = getattr(module, "RULE_SUMMARY", None)
    if summary:
        return summary
    doc = (module.__doc__ or "").strip().splitlines()
    return doc[0] if doc else "Sem resumo."


def rows_table(rows) -> str:
    lines = [
        "<table class='slots'>",
        "<thead><tr><th>#</th><th>Tipo</th><th>Rank</th><th>Peso</th><th>Manchete</th><th>URL</th></tr></thead>",
        "<tbody>",
    ]
    labels = {"main": "manchete", "secondary": "secundário", "columnist": "colunista"}
    for row in rows:
        url = html.escape(row.url)
        rank = row.main_rank if row.kind == "main" and row.main_rank else "—"
        lines.append(
            "<tr>"
            f"<td class='n'>{row.slot}</td>"
            f"<td class='kind {row.kind}'>{labels.get(row.kind, row.kind)}</td>"
            f"<td class='rank'>{rank}</td>"
            f"<td class='weight'>{row.weight:.1f}</td>"
            f"<td>{html.escape(row.headline)}"
            + (f"<div class='kick'>{html.escape(row.kicker)}</div>" if row.kicker else "")
            + "</td>"
            f"<td class='url'><a href='{url}' target='_blank' rel='noopener'>{html.escape(row.url)}</a></td>"
            "</tr>"
        )
    lines += ["</tbody>", "</table>"]
    return "\n".join(lines)


def section(result: dict) -> str:
    portal_id = result["portal"]
    rel = Path("..") / "annotated" / result["path"].relative_to(ANNOTATED_DIR)
    missing = result["missing"]
    mode = result.get("mode", "rule")
    if mode == "visual":
        summary = (
            "Proposta visual: manchetes principais + secundários e colunistas na ordem da tela, "
            "com colunas laterais, 'Mais lidas' e widgets fora. A regra de produção deste portal "
            "ainda será escrita a partir das suas anotações."
        )
        mode_label = "proposta visual"
    else:
        summary = summary_for(portal_id)
        mode_label = "regra escrita"
    warning = ""
    if not result.get("valid", True):
        warning = (
            "<p class='warn'>Marcas fora do lugar; print guardado em <code>_invalidos</code>: "
            f"{html.escape(str(result.get('invalid_reason')))}</p>"
        )
    elif missing:
        warning = f"<p class='warn'>Faltaram na tela: {html.escape(str(missing))}</p>"
    rows = result["rows"]
    mains = sum(1 for r in rows if r.kind == "main")
    others = len(rows) - mains
    count = f"{mains} manchetes + {others} secundários"
    return f"""
<section id="{portal_id}">
  <div class="head">
    <h2>{html.escape(portal_id)} <span class="count">{count}</span> <span class="mode {mode}">{mode_label}</span></h2>
    <a class="top" href="#topo">voltar ao topo</a>
  </div>
  <p class="rule">{html.escape(summary)}</p>
  <p class="note">O arquivo guarda 30 linhas; esta revisão mostra o que conta no pulso: as 10 manchetes e os secundários/colunistas.</p>
  {warning}
  <p class="meta">{result['height']} px · imagem anotada de {result['stamp']} UTC ·
    <a href="{rel}" target="_blank">abrir a imagem em tamanho real</a></p>
  <a class="shot" href="{rel}" target="_blank"><img src="{rel}" loading="lazy" alt="Capa anotada do {portal_id}"></a>
  {rows_table(rows)}
  <label class="notes-label">O que precisa mudar no {html.escape(portal_id)}?</label>
  <textarea data-portal="{portal_id}" rows="5" placeholder="Ex.: o slot 12 deveria ser o 4; o bloco X não deveria contar; faltou a manchete Y."></textarea>
</section>
"""


def build(results: list[dict], errors: list[tuple[str, str]]) -> str:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    nav = " · ".join(
        f"<a href='#{r['portal']}'>{r['portal']} ({len(r['rows'])})</a>" for r in results
    )
    sections = "\n".join(section(r) for r in results)
    error_html = ""
    if errors:
        error_html = "<div class='errors'><h2>Portais que falharam</h2><ul>" + "".join(
            f"<li><b>{html.escape(p)}</b>: {html.escape(msg)}</li>" for p, msg in errors
        ) + "</ul></div>"

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Conferência dos 30 slots · Pulso da Capa</title>
<style>
  :root {{
    --bg:#fbfaf7; --fg:#1c1a17; --muted:#6f6a62; --rule:#d9d4ca; --card:#fff;
    --accent:#b3261e; --warn:#8a4b00; --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--fg); font:16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; }}
  main {{ max-width: 1280px; margin:0 auto; padding: 28px 20px 80px; }}
  h1 {{ font-size: 30px; line-height:1.15; margin:0 0 6px; letter-spacing:-.02em; }}
  h2 {{ font-size: 22px; margin:0; }}
  p {{ margin: 8px 0; }}
  .lead {{ color:var(--muted); max-width: 78ch; }}
  .meta, .rule {{ color:var(--muted); }}
  .toolbar {{ position: sticky; top:0; z-index: 10; background:rgba(251,250,247,.96); border-bottom:1px solid var(--rule); padding:10px 0; margin: 18px 0 10px; display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
  .toolbar a, .toolbar button {{ font:inherit; font-size:14px; padding:6px 10px; border:1px solid var(--rule); background:var(--card); border-radius:6px; color:var(--fg); text-decoration:none; cursor:pointer; }}
  .toolbar button:hover, .toolbar a:hover {{ border-color:var(--accent); color:var(--accent); }}
  .nav {{ color:var(--muted); font-size:14px; line-height:1.8; }}
  section {{ background:var(--card); border:1px solid var(--rule); border-radius:10px; padding:18px 20px 22px; margin: 26px 0; }}
  .head {{ display:flex; justify-content:space-between; align-items:baseline; gap:12px; }}
  .count {{ color:var(--muted); font-weight:400; font-size:15px; }}
  .mode {{ font-size:12px; font-weight:600; padding:2px 7px; border-radius:999px; border:1px solid var(--rule); color:var(--muted); vertical-align:2px; }}
  .mode.rule {{ color:#1f6b3a; border-color:#b9d8c4; background:#f0f8f2; }}
  .mode.visual {{ color:#6a4b00; border-color:#e6d2a8; background:#fff9e8; }}
  .top {{ font-size:13px; color:var(--muted); }}
  .shot {{ display:block; margin:12px 0 16px; border:1px solid var(--rule); border-radius:6px; overflow:hidden; }}
  .shot img {{ display:block; width:100%; height:auto; }}
  table.slots {{ width:100%; border-collapse:collapse; font-size:14px; }}
  table.slots th {{ text-align:left; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); border-bottom:1px solid var(--rule); padding:6px 8px; }}
  table.slots td {{ border-bottom:1px solid #eee9df; padding:5px 8px; vertical-align:top; }}
  table.slots td.n {{ font:700 14px/1.2 var(--mono); color:var(--muted); width:34px; }}
  table.slots td.kind {{ width:92px; font-size:12px; text-transform:uppercase; letter-spacing:.04em; }}
  table.slots td.kind.main {{ color:var(--accent); font-weight:700; }}
  table.slots td.kind.secondary {{ color:#a35b00; font-weight:600; }}
  table.slots td.kind.columnist {{ color:#4f5b52; font-weight:600; }}
  table.slots td.rank {{ width:46px; font:700 14px/1.2 var(--mono); }}
  table.slots td.weight {{ width:46px; font:12px/1.2 var(--mono); color:var(--muted); }}
  table.slots td .kick {{ font-size:12px; color:var(--muted); margin-top:2px; }}
  table.slots td.url {{ width:32%; font:12px/1.35 var(--mono); color:var(--muted); overflow-wrap:anywhere; }}
  table.slots a {{ color:inherit; }}
  .warn {{ color:var(--warn); font-weight:600; }}
  textarea {{ width:100%; margin-top:6px; padding:10px; border:1px solid var(--rule); border-radius:6px; font:15px/1.5 inherit; resize:vertical; background:#fffdf9; }}
  .notes-label {{ display:block; margin-top:14px; font-weight:600; }}
  .errors {{ border:1px solid #e3b4ae; background:#fff4f2; border-radius:8px; padding:12px 16px; margin:20px 0; }}
  .errors h2 {{ font-size:18px; }}
  .note {{ font-size:14px; color:var(--muted); }}
</style>
</head>
<body>
<main id="topo">
  <h1>Conferência dos 30 slots</h1>
  <p class="lead">Para cada portal, a capa do momento com as manchetes que contam no pulso e os itens secundários marcados, a lista na ordem e a regra em uma frase. As manchetes levam o número do rank (1 a 10); bullets e colunistas levam o peso (0,2 e 0,1). A imagem é a página ao vivo do momento em que esta página foi gerada; a lista ao lado é a mesma leitura que gerou os números. Anote no campo de cada portal o que deve mudar. As anotações ficam no navegador e podem ser baixadas no fim.</p>
  <p class="note">Gerado em {now}. O arquivo guarda 30 linhas; o pulso conta as 10 manchetes e os itens secundários/colunistas. Colunas laterais, "Mais lidas" e widgets ficam fora (decisão de 20 out).</p>
  <div class="toolbar">
    <button onclick="baixar()">Baixar anotações (JSON)</button>
    <button onclick="copiar()">Copiar anotações</button>
    <span id="saved" class="note"></span>
  </div>
  <p class="nav">{nav}</p>
  {error_html}
  {sections}
  <p class="note">Feito com <code>tools/review.py</code>. As imagens estão em <code>out/annotated/</code>.</p>
</main>
<script>
  const KEY = 'pulso-review-notes-v1';
  let notes = {{}};
  try {{ notes = JSON.parse(localStorage.getItem(KEY) || '{{}}'); }} catch (e) {{ notes = {{}}; }}
  function save() {{
    try {{ localStorage.setItem(KEY, JSON.stringify(notes)); }} catch (e) {{}}
    const n = Object.values(notes).filter(v => v.trim()).length;
    document.getElementById('saved').textContent = n ? (n + ' portal(is) com anotação') : '';
  }}
  document.querySelectorAll('textarea[data-portal]').forEach(t => {{
    t.value = notes[t.dataset.portal] || '';
    t.addEventListener('input', () => {{ notes[t.dataset.portal] = t.value; save(); }});
  }});
  save();
  function baixar() {{
    const blob = new Blob([JSON.stringify(notes, null, 2)], {{type:'application/json'}});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'anotacoes-pulso-da-capa.json';
    a.click();
    URL.revokeObjectURL(a.href);
  }}
  function copiar() {{
    let txt = '';
    for (const [p, v] of Object.entries(notes)) {{
      if (v.trim()) txt += '## ' + p + '\\n' + v.trim() + '\\n\\n';
    }}
    navigator.clipboard.writeText(txt).then(() => {{
      document.getElementById('saved').textContent = 'anotações copiadas';
    }});
  }}
</script>
</body>
</html>
"""


def main(portal_ids: list[str]) -> None:
    portals = json.loads(PORTALS_FILE.read_text())["portals"]
    by_id = {p["id"]: p for p in portals}
    ids = portal_ids or [p["id"] for p in portals]
    results = []
    errors = []
    for portal_id in ids:
        if portal_id not in by_id:
            errors.append((portal_id, "portal desconhecido"))
            continue
        print(f"annotating {portal_id}...", flush=True)
        try:
            results.append(annotate(portal_id, "desktop", max_slots=10))
        except Exception as e:  # one broken rule must not hide the others
            errors.append((portal_id, f"{type(e).__name__}: {e}"))
            print(f"  FAILED {portal_id}: {e}", flush=True)
        else:
            print(f"  ok: {len(results[-1]['rows'])} slots, {len(results[-1]['missing'])} missing", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "index.html"
    path.write_text(build(results, errors), encoding="utf-8")
    print(f"\nreview page: {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
