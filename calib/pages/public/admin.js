const TOKEN_KEY = "pulso_admin_token";
const $ = (id) => document.getElementById(id);
const LABEL_NAMES = { neg: "negativa", neu: "neutra", pos: "positiva" };

let token = "";
let summary = null;

function storedToken() {
  try { return sessionStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; }
}
function saveToken(value) {
  try { sessionStorage.setItem(TOKEN_KEY, value); } catch { /* private mode */ }
}

async function summaryRequest(value) {
  const response = await fetch("/api/admin/summary", {
    headers: { "X-Admin-Token": value },
    cache: "no-store",
  });
  if (response.status === 403) {
    const error = new Error("forbidden");
    error.status = 403;
    throw error;
  }
  if (!response.ok) throw new Error(`http_${response.status}`);
  return response.json();
}

async function load(value) {
  token = value;
  $("token-error").hidden = true;
  try {
    summary = await summaryRequest(value);
    saveToken(value);
    render();
  } catch (error) {
    if (error.status === 403) {
      $("token-error").textContent = "Token inválido.";
      $("token-error").hidden = false;
      try { sessionStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ }
      return;
    }
    $("token-error").textContent = "Não consegui carregar as respostas. Tente de novo.";
    $("token-error").hidden = false;
  }
}

$("token-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const value = $("token").value.trim();
  if (value) load(value);
});

$("reload").addEventListener("click", () => load(token));
$("csv").addEventListener("click", () => download("csv"));
$("json").addEventListener("click", () => download("json"));

function render() {
  $("dashboard").hidden = false;
  $("empty").hidden = (summary.totals?.votes || 0) > 0;
  $("updated").textContent = `atualizado em ${formatDateTime(summary.generated_at)}`;
  renderStats();
  renderItems();
  renderVoters();
}

function renderStats() {
  const active = summary.rounds.find((round) => round.id === summary.active);
  const stats = [
    [summary.totals?.voters || 0, "pessoas"],
    [summary.totals?.votes || 0, "respostas"],
    [summary.totals?.agrees || 0, "concordâncias"],
    [summary.totals?.disagrees || 0, "discordâncias"],
    [summary.totals?.answered_items || 0, "manchetes respondidas"],
    [active?.title || "—", "banco ativo"],
  ];
  $("stats").innerHTML = stats.map(([value, label]) => (
    `<div class="stat"><b>${escapeHtml(String(value))}</b><span>${escapeHtml(label)}</span></div>`
  )).join("");
}

function renderItems() {
  const body = $("items-body");
  body.innerHTML = "";
  for (const round of summary.rounds) {
    const divider = document.createElement("tr");
    divider.innerHTML = `<td colspan="7" class="round-divider">${escapeHtml(round.title)} · ${round.votes} respostas</td>`;
    body.appendChild(divider);
    for (const item of round.items) {
      const row = document.createElement("tr");
      const majority = item.majority && item.majority !== "tie"
        ? `<span class="pill ${item.majority}">${LABEL_NAMES[item.majority]}</span>`
        : item.majority === "tie"
          ? '<span class="pill tie">empate</span>'
          : '<span class="pill tie">—</span>';
      const agreement = item.agrees === null
        ? '<span class="agree">—</span>'
        : `<span class="agree ${item.agrees ? "yes" : "no"}">${item.agrees ? "sim" : "não"}</span>`;
      row.innerHTML = `
        <td class="headline-cell">
          <b>${escapeHtml(item.headline)}</b>
          <small>${escapeHtml(item.portal_name)} · ${escapeHtml(item.date_label)}${item.kicker ? " · " + escapeHtml(item.kicker) : ""}${item.active === false ? " · fora do sorteio" : ""}</small>
        </td>
        <td class="num-col"><span class="pill ${item.classifier}">${LABEL_NAMES[item.classifier]}</span></td>
        <td class="num-col">${item.counts.neg || 0}</td>
        <td class="num-col">${item.counts.neu || 0}</td>
        <td class="num-col">${item.counts.pos || 0}</td>
        <td class="num-col">${majority}</td>
        <td class="num-col">${agreement}</td>`;
      body.appendChild(row);
    }
  }
}

function renderVoters() {
  const body = $("voters-body");
  const foot = $("voters-foot");
  body.innerHTML = "";
  foot.innerHTML = "";
  let agrees = 0;
  let disagrees = 0;
  for (const voter of summary.voters || []) {
    const row = document.createElement("tr");
    const name = voter.name ? escapeHtml(voter.name) : `anônimo (${escapeHtml(voter.id.slice(0, 8))})`;
    agrees += voter.agrees || 0;
    disagrees += voter.disagrees || 0;
    row.innerHTML = `
      <td>${name}</td>
      <td class="num-col">${voter.votes}</td>
      <td class="num-col">${voter.agrees || 0}</td>
      <td class="num-col">${voter.disagrees || 0}</td>
      <td class="num-col">${formatRate(voter.agrees, voter.disagrees)}</td>
      <td>${escapeHtml(formatDateTime(voter.first))}</td>
      <td>${escapeHtml(formatDateTime(voter.last))}</td>`;
    body.appendChild(row);
  }
  if (body.children.length > 0) {
    const row = document.createElement("tr");
    row.innerHTML = `
      <td><b>Total</b></td>
      <td class="num-col">${agrees + disagrees}</td>
      <td class="num-col">${agrees}</td>
      <td class="num-col">${disagrees}</td>
      <td class="num-col">${formatRate(agrees, disagrees)}</td>
      <td></td>
      <td></td>`;
    foot.appendChild(row);
  }
}

function formatRate(agrees, disagrees) {
  const total = (agrees || 0) + (disagrees || 0);
  if (!total) return "—";
  return `${Math.round((agrees / total) * 100)}%`;
}

async function download(format) {
  const response = await fetch(`/api/admin/export?format=${format}`, {
    headers: { "X-Admin-Token": token },
    cache: "no-store",
  });
  if (!response.ok) {
    $("token-error").textContent = "Não consegui baixar o arquivo.";
    $("token-error").hidden = false;
    return;
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `pulso-calibracao.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function formatDateTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[character]));
}

const initial = storedToken();
if (initial) {
  $("token").value = initial;
  load(initial);
}
