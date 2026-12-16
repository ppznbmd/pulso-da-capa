// Pulso da Capa — calibration panel.
// The front end only receives public item fields; the classifier label stays on
// the server.

const VOTER_KEY = "pulso_leitura_voter";
const ORIGIN_KEY = "pulso_leitura_origem";
const $ = (id) => document.getElementById(id);
const views = ["loading", "entry", "vote", "more", "thanks", "complete", "blocked", "error"];
const LABEL_NAMES = { neg: "negativa", neu: "neutra", pos: "positiva" };

let session = null;
let currentItem = null;
let shownAt = 0;
let busy = false;
let retryTimer = null;
let unlockAt = 0;
let blockedState = "blocked";
let cachedVoterId = null;
let summaryTicket = 0;
const origin = readOrigin();

// The invite on the Pulso da Capa site links here with ?origem=site. The browser
// keeps it, so a later visit from the same browser still counts as one that saw
// the site (and possibly the classifier's labels there). The query is dropped
// from the address bar so a shared link does not carry it.
function readOrigin() {
  const params = new URLSearchParams(window.location.search);
  let value = params.get("origem") === "site" ? "site" : null;
  try {
    if (value) localStorage.setItem(ORIGIN_KEY, value);
    else value = localStorage.getItem(ORIGIN_KEY) === "site" ? "site" : null;
  } catch {
    // Storage blocked: the origin holds for this page load only.
  }
  if (params.has("origem")) {
    params.delete("origem");
    const query = params.toString();
    history.replaceState(null, "", window.location.pathname + (query ? `?${query}` : "") + window.location.hash);
  }
  return value;
}

function voterId() {
  if (cachedVoterId) return cachedVoterId;
  try {
    let stored = localStorage.getItem(VOTER_KEY);
    if (!/^[0-9a-f-]{36}$/i.test(stored || "")) {
      stored = crypto.randomUUID();
      localStorage.setItem(VOTER_KEY, stored);
    }
    cachedVoterId = stored;
  } catch {
    cachedVoterId = crypto.randomUUID();
  }
  return cachedVoterId;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Voter-Id", voterId());
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const error = new Error(data?.error || `http_${response.status}`);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function showView(name) {
  for (const view of document.querySelectorAll(".view")) {
    view.hidden = view.id !== `view-${name}`;
  }
  document.body.dataset.view = name;
  if (name !== "blocked") {
    clearInterval(retryTimer);
    retryTimer = null;
  }
  if (name !== "loading") window.scrollTo(0, 0);
}

function applySession(data) {
  session = data;
  if (data.state === "entry") {
    renderEntry(data);
  } else if (data.state === "voting") {
    renderVote(data);
  } else if (data.state === "more") {
    renderMore(data);
  } else if (data.state === "complete") {
    renderComplete(data);
  } else if (data.state === "blocked" || data.state === "waiting") {
    renderBlocked(data);
  } else {
    showView("error");
  }
}

async function load() {
  showView("loading");
  try {
    const data = await api("/api/session");
    applySession(data);
  } catch {
    showView("error");
  }
}

// --- entry -------------------------------------------------------------------

function datesLabel(dates) {
  const labels = (dates || []).map((date) => `${date.slice(8, 10)}/${date.slice(5, 7)}`);
  return labels.length > 1 ? `${labels.slice(0, -1).join(", ")} e ${labels.at(-1)}` : labels[0] || "";
}

function renderEntry(data) {
  const pool = data.pool || {};
  const next = pool.next_batch_size || 10;
  const limit = data.limit?.max || 20;
  const days = datesLabel(pool.dates);
  $("entry-size").textContent = next === 1 ? "1 manchete" : `${next} manchetes`;
  $("limit-note").textContent = `Para a avaliação não virar clique automático, o limite é de ${limit} manchetes por hora por navegador.`;
  if (pool.answered > 0) {
    $("pool-status").textContent = `O banco tem ${pool.size} manchetes de ${days}. Você já avaliou ${pool.answered}; restam ${pool.unseen}.`;
  } else {
    $("pool-status").textContent = `O banco tem ${pool.size} manchetes de ${days}. Cada sessão sorteia até ${next} que você ainda não viu.`;
  }
  // Whoever comes from the site's invite was promised an anonymous task.
  $("name-label").hidden = origin === "site";
  $("name").hidden = origin === "site";
  $("start-form").classList.toggle("no-name", origin === "site");
  if (data.voter?.name) $("name").value = data.voter.name;
  $("start-error").hidden = true;
  $("start-button").disabled = false;
  showView("entry");
}

async function startSession(source = "entry") {
  const fromEntry = source === "entry";
  const button = $("start-button");
  const error = $("start-error");
  if (fromEntry) {
    button.disabled = true;
    error.hidden = true;
  } else if (source === "more") {
    $("more-button").disabled = true;
    $("more-error").hidden = true;
  } else {
    $("retry-button").disabled = true;
  }
  try {
    const data = await api("/api/start", {
      method: "POST",
      body: JSON.stringify({ name: origin === "site" ? "" : $("name").value, origin }),
    });
    applySession(data);
  } catch {
    if (source === "more") {
      $("more-error").textContent = "Não consegui começar. Verifique a conexão e tente de novo.";
      $("more-error").hidden = false;
      $("more-button").disabled = false;
    } else if (fromEntry) {
      error.textContent = "Não consegui começar. Verifique a conexão e tente de novo.";
      error.hidden = false;
      button.disabled = false;
    } else {
      $("blocked-note").textContent = "Não consegui começar. Verifique a conexão e tente de novo.";
      $("retry-button").disabled = false;
    }
  }
}

$("start-form").addEventListener("submit", (event) => {
  event.preventDefault();
  startSession("entry");
});

// --- vote --------------------------------------------------------------------

function renderVote(data) {
  if (!data.items?.length) {
    load();
    return;
  }
  showView("vote");
  const total = data.batch?.size || data.progress?.total || 10;
  renderItem(data.items[0], data.progress.answered, total);
}

function renderItem(item, answered, total) {
  currentItem = item;
  const kicker = $("kicker");
  if (item.kicker) {
    kicker.textContent = item.kicker;
    kicker.hidden = false;
  } else {
    kicker.textContent = "";
    kicker.hidden = true;
  }
  $("vote-headline").textContent = item.headline;
  $("portal").textContent = item.portal_name || item.portal;
  $("date").textContent = item.date_label || "";

  const position = Math.min(answered + 1, total);
  $("progress-text").textContent = `${position} de ${total}`;
  $("progress-fill").style.width = `${Math.round((answered / total) * 100)}%`;
  $("progress-bar").setAttribute("aria-valuenow", String(answered));
  $("progress-bar").setAttribute("aria-valuemax", String(total));

  $("vote-error").hidden = true;
  document.querySelectorAll(".choice").forEach((button) => { button.disabled = false; });
  $("vote-live").textContent = `Manchete ${position} de ${total}.`;
  shownAt = performance.now();
  const card = $("headline-card");
  card.classList.remove("leaving");
  card.focus({ preventScroll: true });
}

document.querySelectorAll(".choice").forEach((button) => {
  button.addEventListener("click", () => submitVote(button.dataset.label));
});

document.addEventListener("keydown", (event) => {
  if (document.body.dataset.view !== "vote" || busy) return;
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const target = event.target;
  if (target instanceof HTMLElement && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
  const labels = { "1": "neg", "2": "neu", "3": "pos" };
  if (labels[event.key]) {
    event.preventDefault();
    submitVote(labels[event.key]);
  }
});

async function submitVote(label) {
  if (busy || !currentItem || !session) return;
  busy = true;
  const buttons = [...document.querySelectorAll(".choice")];
  buttons.forEach((button) => { button.disabled = true; });
  $("vote-error").hidden = true;
  const item = currentItem;
  const duration = Math.round(performance.now() - shownAt);

  try {
    const result = await api("/api/vote", {
      method: "POST",
      body: JSON.stringify({ item_id: item.id, label, duration_ms: duration }),
    });
    session.progress = result.progress;
    session.limit = result.limit;
    session.items = session.items.slice(1);
    $("vote-live").textContent = result.completed
      ? "Resposta registrada. Sessão concluída."
      : "Resposta registrada.";
    await fadeCard();
    if (result.completed) {
      await load();
      return;
    }
    if (!session.items.length) {
      await load();
      return;
    }
    renderItem(session.items[0], session.progress.answered, result.progress.total);
  } catch (error) {
    if (error.status === 429) {
      const retry = Number(error.data?.retry_after) || 60;
      session.limit = { ...(session.limit || {}), retry_after: retry, remaining: 0 };
      renderBlocked(session);
      return;
    }
    if (error.status === 409) {
      await load();
      return;
    }
    $("vote-error").textContent = "Não consegui salvar sua resposta. Verifique a conexão e tente de novo.";
    $("vote-error").hidden = false;
    buttons.forEach((button) => { button.disabled = false; });
  } finally {
    busy = false;
  }
}

function fadeCard() {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return Promise.resolve();
  }
  const card = $("headline-card");
  card.classList.add("leaving");
  return new Promise((resolve) => {
    window.setTimeout(() => {
      card.classList.remove("leaving");
      resolve();
    }, 140);
  });
}

// --- between batches ---------------------------------------------------------

function renderMore(data) {
  const next = data.pool?.next_batch_size || 0;
  const name = data.voter?.name;
  $("more-title").textContent = name
    ? `Obrigado, ${name}. Suas respostas foram registradas.`
    : "Obrigado. Suas respostas foram registradas.";
  $("more-lead").textContent = next === 1 ? "Quer avaliar mais 1?" : `Quer avaliar mais ${next}?`;
  $("more-button").textContent = next === 1 ? "Mais 1" : `Mais ${next}`;
  $("more-button").disabled = false;
  $("more-error").hidden = true;
  showView("more");
  loadSessionSummary("summary-more");
}

$("more-button").addEventListener("click", () => startSession("more"));
$("stop-button").addEventListener("click", () => {
  hideSummary("summary-more");
  showView("thanks");
});

// --- complete ----------------------------------------------------------------

function renderComplete(data) {
  const total = data.pool?.answered || data.pool?.size || 20;
  $("complete-total").textContent = total;
  const name = data.voter?.name;
  $("complete-title").textContent = name
    ? `Obrigado, ${name}. Suas respostas foram registradas.`
    : "Obrigado. Suas respostas foram registradas.";
  $("share-status").textContent = "";
  showView("complete");
  window.scrollTo(0, 0);
  loadSessionSummary("summary-complete");
}

// --- finished session summary ------------------------------------------------

async function loadSessionSummary(rootId) {
  const ticket = ++summaryTicket;
  let data;
  try {
    data = await api("/api/summary");
  } catch {
    data = null;
  }
  // Another view took over while the request was in flight.
  if (ticket !== summaryTicket) return;
  const root = $(rootId);
  if (!data?.items?.length) {
    root.hidden = true;
    root.replaceChildren();
    return;
  }
  root.replaceChildren(buildSummary(data));
  root.hidden = false;
}

function hideSummary(rootId) {
  summaryTicket += 1;
  const root = $(rootId);
  root.hidden = true;
  root.replaceChildren();
}

function buildSummary(data) {
  const total = data.total;
  const agrees = data.agrees;
  const plural = total === 1 ? "manchete" : "manchetes";

  const wrap = document.createElement("section");
  wrap.className = "summary";
  wrap.append(element("p", "eyebrow", "Sua sessão"));

  const title = element("h2", "summary-title");
  if (agrees === total) {
    title.textContent = `Você concordou com o classificador nas ${total} ${plural}.`;
  } else if (agrees === 0) {
    title.textContent = `Você discordou do classificador nas ${total} ${plural}.`;
  } else {
    title.textContent = `Você concordou com o classificador em ${agrees} de ${total} ${plural}.`;
  }
  wrap.append(title);
  wrap.append(element(
    "p", "summary-sub",
    "O classificador é automático e pode errar; a discordância só mostra onde as duas leituras divergem.",
  ));

  const details = document.createElement("details");
  details.className = "summary-details";
  details.append(element("summary", "", "Manchete por manchete"));
  const list = document.createElement("ol");
  list.className = "summary-list";
  for (const item of data.items) list.append(summaryRow(item));
  details.append(list);
  wrap.append(details);
  return wrap;
}

function summaryRow(item) {
  const row = document.createElement("li");
  row.className = item.agrees ? "summary-row" : "summary-row diverged";
  row.append(element("p", "summary-headline", item.headline));
  const meta = [item.portal_name, item.date_label].filter(Boolean).join(", ");
  if (meta) row.append(element("p", "summary-meta", meta));
  const votes = element("p", "summary-votes");
  votes.append(summaryTag("Você", item.label));
  votes.append(summaryTag("Classificador", item.classifier));
  votes.append(element(
    "span", item.agrees ? "summary-match" : "summary-match no",
    item.agrees ? "concordou" : "divergiu",
  ));
  row.append(votes);
  return row;
}

function summaryTag(who, label) {
  const tag = document.createElement("span");
  tag.className = "summary-vote";
  const dot = document.createElement("span");
  dot.className = `dot ${label}`;
  dot.setAttribute("aria-hidden", "true");
  tag.append(dot, document.createTextNode(`${who}: ${LABEL_NAMES[label] || label}`));
  return tag;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

$("share-button").addEventListener("click", async () => {
  const url = window.location.origin + window.location.pathname;
  const text = "Ajude o Pulso da Capa a comparar a leitura das manchetes com o classificador.";
  try {
    if (navigator.share) {
      await navigator.share({ title: "Pulso da Capa — leitura de manchetes", text, url });
      return;
    }
    await navigator.clipboard.writeText(url);
    $("share-status").textContent = "Link copiado.";
  } catch (error) {
    if (error?.name === "AbortError") return;
    window.prompt("Copie o link:", url);
  }
});

$("reload-button").addEventListener("click", load);

// --- blocked -----------------------------------------------------------------

function renderBlocked(data) {
  blockedState = data.state;
  const max = data.limit?.max || 20;
  const pool = data.pool || {};
  const waiting = data.state === "waiting";

  if (waiting) {
    $("blocked-title").textContent = `Você já avaliou ${max} manchetes nesta hora.`;
    $("blocked-lead").textContent = `A próxima sessão traz ${pool.next_batch_size || 0} manchetes novas, sorteadas entre as ${pool.unseen || 0} que você ainda não viu.`;
    $("blocked-note").textContent = "O limite é por navegador e por hora. Você pode parar e voltar quando quiser.";
    $("retry-button").textContent = "Começar nova sessão";
    loadSessionSummary("summary-waiting");
  } else {
    hideSummary("summary-waiting");
    $("blocked-title").textContent = `Você já avaliou ${max} manchetes na última hora.`;
    $("blocked-lead").textContent = `O limite existe para a avaliação não virar clique automático. Você ainda tem ${data.progress?.remaining || 0} manchetes nesta sessão.`;
    $("blocked-note").textContent = "Se você chegou aqui sem ter respondido, atualize a página. O limite é por navegador e por hora.";
    $("retry-button").textContent = "Continuar";
  }

  const seconds = Math.max(1, Number(data.limit?.retry_after) || 60);
  unlockAt = Date.now() + seconds * 1000;
  showView("blocked");
  updateRetry();
  clearInterval(retryTimer);
  retryTimer = window.setInterval(updateRetry, 1000);
  $("retry-button").disabled = true;
}

function updateRetry() {
  const remaining = Math.max(0, Math.ceil((unlockAt - Date.now()) / 1000));
  $("retry-text").textContent = formatSeconds(remaining);
  const button = $("retry-button");
  button.disabled = remaining > 0;
  if (remaining <= 0) {
    clearInterval(retryTimer);
    retryTimer = null;
  }
}

function formatSeconds(total) {
  if (total <= 0) return "agora";
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

$("retry-button").addEventListener("click", () => {
  if (blockedState === "waiting") startSession("waiting");
  else load();
});
$("error-retry").addEventListener("click", load);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && document.body.dataset.view === "blocked") updateRetry();
});

// --- boot --------------------------------------------------------------------

for (const link of document.querySelectorAll(".back-link")) link.hidden = origin !== "site";

showView("loading");
load();
