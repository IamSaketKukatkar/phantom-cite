/* Phantom Cite front end: no framework, no build step. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const STATUS = {
    verified: "Verified",
    mismatched: "Mismatched",
    not_found: "Not found",
    doi_broken: "DOI broken",
    unverifiable: "Could not check",
  };
  const SOURCE = { crossref: "Crossref", openalex: "OpenAlex" };

  const state = {
    refs: [],
    results: new Map(),
    expanded: new Set(),
    filter: "all",
    mode: "live",
    done: false,
    controller: null,
    config: null,
  };

  const el = {
    stepInput: $("#step-input"),
    stepResults: $("#step-results"),
    form: $("#input-form"),
    text: $("#text-input"),
    file: $("#file-input"),
    drop: $("#dropzone"),
    note: $("#input-note"),
    error: $("#form-error"),
    checkBtn: $("#check-btn"),
    sampleBtn: $("#sample-btn"),
    backBtn: $("#back-btn"),
    llm: $("#llm-toggle"),
    llmSwitch: $("#llm-switch"),
    llmHint: $("#llm-hint"),
    rows: $("#rows"),
    emptyFilter: $("#empty-filter"),
    resultsTitle: $("#results-title"),
    resultsMeta: $("#results-meta"),
    progress: $(".progress"),
    progressBar: $("#progress-bar"),
    progressText: $("#progress-text"),
    statusLine: $("#status-line"),
    score: $("#score-value"),
    scoreBar: $("#score-bar"),
  };

  /* ------------------------------------------------------------ helpers */
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  const surnames = (people, limit = 3) => {
    const names = (people || []).map((p) => p.family).filter(Boolean);
    if (!names.length) return "";
    return names.length > limit ? `${names.slice(0, limit).join(", ")} et al.` : names.join(", ");
  };

  const safeUrl = (url) => (/^https?:\/\//i.test(url || "") ? url : null);
  const workLink = (w) => (w.doi ? `https://doi.org/${w.doi}` : safeUrl(w.url));
  const pct = (x) => `${Math.round(x)}%`;

  /** Word-level diff: marks claimed-only words as <del>, record-only words as <ins>. */
  function tokenDiff(claimed, actual) {
    const norm = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const a = String(claimed).split(/(\s+)/);
    const b = String(actual).split(/(\s+)/);
    const inB = new Set(b.map(norm).filter(Boolean));
    const inA = new Set(a.map(norm).filter(Boolean));
    const mark = (parts, other, tag) =>
      parts.map((w) => (/^\s+$/.test(w) || !norm(w) || other.has(norm(w)) ? esc(w) : `<${tag} class="tok">${esc(w)}</${tag}>`)).join("");
    return [mark(a, inB, "del"), mark(b, inA, "ins")];
  }

  function setError(message) {
    el.error.hidden = !message;
    el.error.textContent = message || "";
  }

  function setBusy(button, busy, label) {
    button.classList.toggle("is-loading", busy);
    button.disabled = busy;
    if (label) button.firstChild.textContent = `${label} `;
  }

  /* --------------------------------------------------------------- tabs */
  const tabs = $$('[role="tab"]');
  function selectTab(tab) {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $(`#${t.getAttribute("aria-controls")}`).hidden = !on;
    });
  }
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      selectTab(next);
      next.focus();
    });
  });

  /* --------------------------------------------------------------- file */
  async function uploadFile(file) {
    if (!file) return;
    setError("");
    el.note.textContent = `Reading ${file.name}...`;
    const body = new FormData();
    body.append("file", file);
    try {
      const res = await fetch("/api/extract-file", { method: "POST", body });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not read the file.");
      el.text.value = data.text;
      el.note.textContent = `Extracted ${data.chars.toLocaleString()} characters from ${file.name}`;
      selectTab($("#tab-paste"));
      el.checkBtn.focus();
    } catch (err) {
      el.note.textContent = "";
      setError(err.message);
    }
  }
  el.file.addEventListener("change", () => uploadFile(el.file.files[0]));
  ["dragenter", "dragover"].forEach((type) =>
    el.drop.addEventListener(type, (e) => { e.preventDefault(); el.drop.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((type) =>
    el.drop.addEventListener(type, (e) => { e.preventDefault(); el.drop.classList.remove("is-over"); }));
  el.drop.addEventListener("drop", (e) => uploadFile(e.dataTransfer.files[0]));
  // Allow dropping straight onto the paste area too.
  el.text.addEventListener("drop", (e) => {
    if (e.dataTransfer.files.length) { e.preventDefault(); uploadFile(e.dataTransfer.files[0]); }
  });

  /* -------------------------------------------------------------- input */
  const currentMode = () => $('input[name="mode"]:checked').value;

  el.sampleBtn.addEventListener("click", async () => {
    setError("");
    const res = await fetch("/api/sample");
    const data = await res.json();
    el.text.value = data.text;
    selectTab($("#tab-paste"));
    if (state.config?.demo_available && !navigator.onLine) $("#mode-demo").checked = true;
    el.note.textContent = "Sample essay loaded: 14 references, some real, some not.";
    startCheck();
  });

  el.form.addEventListener("submit", (e) => { e.preventDefault(); startCheck(); });
  el.text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); startCheck(); }
  });
  el.backBtn.addEventListener("click", () => {
    state.controller?.abort();
    el.stepResults.hidden = true;
    el.stepInput.hidden = false;
    el.text.focus();
  });

  /* -------------------------------------------------------------- check */
  async function startCheck() {
    const text = el.text.value.trim();
    if (!text) {
      setError("Paste a reference list or an essay first, or try the sample.");
      el.text.focus();
      return;
    }
    setError("");
    state.controller?.abort();
    state.controller = new AbortController();
    state.mode = currentMode();
    state.refs = [];
    state.results = new Map();
    state.expanded = new Set();
    state.done = false;
    setBusy(el.checkBtn, true, "Checking");

    let res;
    try {
      res = await fetch("/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, mode: state.mode, use_llm: el.llm.checked }),
        signal: state.controller.signal,
      });
    } catch (err) {
      setBusy(el.checkBtn, false, "Check references");
      if (err.name !== "AbortError") setError("Could not reach the Phantom Cite server.");
      return;
    }
    setBusy(el.checkBtn, false, "Check references");
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(typeof data.detail === "string" ? data.detail : "The text could not be checked.");
      return;
    }

    showResults();
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (line) handleEvent(JSON.parse(line));
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") el.statusLine.textContent = "The connection was interrupted.";
    }
  }

  function handleEvent(evt) {
    if (evt.type === "start") {
      state.refs = evt.references;
      const modeLabel = evt.mode === "demo" ? "Offline demo (recorded responses)" : evt.mode === "offline" ? "Cache only" : "Live lookup";
      const parsed = evt.meta.llm_used ? " · LLM-assisted parsing" : "";
      el.resultsMeta.textContent = `${evt.references.length} references · ${modeLabel}${parsed}`;
      renderRows(true);
      updateSummary();
    } else if (evt.type === "result") {
      state.results.set(evt.result.index, evt.result);
      renderRow(evt.result.index, true);
      updateSummary();
    } else if (evt.type === "done") {
      state.done = true;
      updateSummary();
      $$("[data-export]").forEach((b) => { b.disabled = false; });
    }
  }

  function showResults() {
    el.stepInput.hidden = true;
    el.stepResults.hidden = false;
    $$("[data-export]").forEach((b) => { b.disabled = true; });
    el.rows.innerHTML = "";
    setFilter("all");
    window.scrollTo({ top: 0 });
    el.resultsTitle.focus({ preventScroll: true });
  }

  /* ------------------------------------------------------------ summary */
  function counts() {
    const c = { all: state.refs.length, verified: 0, mismatched: 0, not_found: 0, doi_broken: 0, unverifiable: 0 };
    state.results.forEach((r) => { c[r.status] += 1; });
    return c;
  }

  function updateSummary() {
    const c = counts();
    const checkedCount = state.results.size;
    const total = state.refs.length || 1;
    $("#count-total").textContent = state.refs.length;
    ["verified", "mismatched", "not_found", "doi_broken"].forEach((k) => { $(`#count-${k}`).textContent = c[k]; });
    $$("[data-n]").forEach((n) => { n.textContent = c[n.dataset.n]; });

    const scored = checkedCount - c.unverifiable;
    if (scored > 0) {
      const score = Math.round((100 * (c.verified + 0.5 * c.mismatched)) / scored);
      el.score.textContent = score;
      el.scoreBar.style.transform = `scaleX(${score / 100})`;
      el.scoreBar.style.backgroundColor = score >= 90 ? "var(--ok)" : score >= 70 ? "var(--warn-dot)" : "var(--bad)";
    } else {
      el.score.textContent = "--";
      el.scoreBar.style.transform = "scaleX(0)";
    }

    el.progressBar.style.transform = `scaleX(${checkedCount / total})`;
    el.progress.classList.toggle("is-done", state.done);
    const fabricated = c.not_found + c.doi_broken;
    el.statusLine.textContent = state.done
      ? fabricated
        ? `${fabricated} of ${state.refs.length} references could not be found. Review them before submitting.`
        : `All ${state.refs.length} references were found in the scholarly record.`
      : `Checking ${checkedCount} of ${state.refs.length}...`;
    el.progressText.textContent = state.done ? "Check complete." : `Checked ${checkedCount} of ${state.refs.length}`;
  }

  /* -------------------------------------------------------------- rows */
  function renderRows() {
    el.rows.innerHTML = state.refs.map((ref) => `<li class="row" id="row-${ref.index}" data-index="${ref.index}"></li>`).join("");
    state.refs.forEach((ref) => renderRow(ref.index, false));
    applyFilter();
  }

  function refMeta(ref) {
    return [surnames(ref.authors), ref.year, ref.venue].filter(Boolean).map(esc).join(" · ");
  }

  function issueLine(result) {
    if (result.status === "mismatched") {
      const bits = result.diffs
        .filter((d) => d.status === "mismatch")
        .map((d) => (d.field === "authors" ? (d.note || "authors differ") : `${d.field}: ${d.claimed ?? "none"} → ${d.actual ?? "none"}`));
      return `<span class="row__issue">${esc(bits.join(" · "))}</span>`;
    }
    if (result.status === "not_found") return `<span class="row__issue row__issue--bad">No matching publication found</span>`;
    if (result.status === "doi_broken") return `<span class="row__issue row__issue--bad">DOI ${esc(result.reference.doi)} does not resolve</span>`;
    return "";
  }

  const CHEVRON = '<svg class="row__chev" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>';

  function renderRow(index, animate) {
    const li = $(`#row-${index}`);
    if (!li) return;
    const ref = state.refs.find((r) => r.index === index);
    const result = state.results.get(index);
    const title = ref.title || ref.doi || ref.url || ref.raw;

    if (!result) {
      li.dataset.status = "pending";
      li.innerHTML = `
        <div class="row__summary" aria-busy="true">
          <span class="row__num">${index}</span>
          <div class="row__ref"><p class="row__title">${esc(title)}</p><p class="row__meta">${refMeta(ref)}</p></div>
          <div class="row__status"><span class="pill pill--pending">Checking</span></div>
          <div class="row__conf"><span class="skeleton" style="width:48px"></span></div>
          <span class="row__toggle"></span>
        </div>`;
      return;
    }

    const open = state.expanded.has(index);
    li.dataset.status = result.status;
    const conf = Math.round(result.confidence * 100);
    li.innerHTML = `
      <button type="button" class="row__summary" aria-expanded="${open}" aria-controls="detail-${index}">
        <span class="row__num">${index}</span>
        <span class="row__ref">
          <span class="row__title">${esc(title)}</span>
          <span class="row__meta">${refMeta(ref)}</span>
          ${issueLine(result)}
        </span>
        <span class="row__status"><span class="pill pill--${result.status}">${STATUS[result.status]}</span></span>
        <span class="row__conf" aria-label="Confidence ${conf} percent">${result.status === "unverifiable" ? "n/a" : `${conf}%<span class="bar"><span style="width:${conf}%"></span></span>`}</span>
        <span class="row__toggle">${CHEVRON}</span>
      </button>
      <div class="detail${open ? " is-open" : ""}" id="detail-${index}" ${open ? "" : "hidden"}>${open ? detailHtml(result) : ""}</div>`;
    if (animate) {
      li.classList.remove("is-new");
      void li.offsetWidth; // restart the enter animation
      li.classList.add("is-new");
    }
    $(".row__summary", li).addEventListener("click", () => toggle(index));
    applyFilter();
  }

  function toggle(index) {
    if (state.expanded.has(index)) state.expanded.delete(index);
    else state.expanded.add(index);
    const li = $(`#row-${index}`);
    const result = state.results.get(index);
    const open = state.expanded.has(index);
    const btn = $(".row__summary", li);
    const detail = $(".detail", li);
    btn.setAttribute("aria-expanded", String(open));
    detail.hidden = !open;
    detail.classList.toggle("is-open", open);
    detail.innerHTML = open ? detailHtml(result) : "";
  }

  /* ------------------------------------------------------------ detail */
  function diffRow(d) {
    const cls = d.status === "mismatch" ? "is-mismatch" : d.status === "minor" ? "is-minor" : "";
    const mono = d.field === "doi" ? " v--mono" : "";
    let claimed = d.claimed ? esc(d.claimed) : '<span class="empty-v">Not given</span>';
    let actual = d.actual ? esc(d.actual) : '<span class="empty-v">No record</span>';
    if ((d.status === "mismatch" || d.status === "minor") && d.claimed && d.actual && (d.field === "title" || d.field === "authors" || d.field === "year" || d.field === "venue")) {
      [claimed, actual] = tokenDiff(d.claimed, d.actual);
    }
    const note = d.note ? `<span class="note">${esc(d.note)}</span>` : "";
    const label = d.field === "doi" ? "DOI" : d.field;
    return `<tr class="${cls}"><td>${label}</td><td><span class="v${mono}">${claimed}</span></td><td><span class="v${mono}">${actual}</span>${note}</td></tr>`;
  }

  function candidateHtml(w, isBest) {
    const link = workLink(w);
    const title = link
      ? `<a class="cand__title" href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(w.title)}</a>`
      : `<span class="cand__title">${esc(w.title)}</span>`;
    const meta = [surnames(w.authors, 4), w.year, w.venue].filter(Boolean).map(esc).join(" · ");
    return `<li class="cand${isBest ? " is-best" : ""}">
        <div class="cand__top"><span>${SOURCE[w.source] || esc(w.source)}${w.via_doi ? " · via DOI" : ""}</span>${isBest ? '<span class="cand__best">Best match</span>' : ""}</div>
        ${title}
        <p class="cand__meta">${meta}</p>
        <p class="cand__scores"><span>Title</span> ${pct(w.title_similarity)} <span>Authors</span> ${pct(w.author_overlap * 100)} <span>Score</span> ${Math.round(w.score)}</p>
      </li>`;
  }

  function detailHtml(r) {
    const doi = r.doi_check
      ? `<p class="doi-line"><span>DOI</span><code>${esc(r.doi_check.doi)}</code>${
          r.doi_check.resolves === true ? '<span class="doi-ok">resolves</span>' : r.doi_check.resolves === false ? '<span class="doi-bad">not registered</span>' : "<span>could not be checked</span>"
        }</p>`
      : "";
    const bestKey = r.best_match ? `${r.best_match.source}|${r.best_match.source_id}|${r.best_match.title}` : null;
    const cands = r.candidates.length
      ? `<ul class="cands">${r.candidates.map((w) => candidateHtml(w, `${w.source}|${w.source_id}|${w.title}` === bestKey)).join("")}</ul>`
      : '<p class="errors">No candidate records were returned.</p>';
    const errors = r.errors.length ? `<p class="errors">Some sources were unavailable: ${esc(r.errors.join("; "))}</p>` : "";
    const parsedBy = r.reference.parsed_by === "llm" ? "Parsed with LLM assistance" : `Parsed as ${r.reference.style.toUpperCase()} style`;
    return `
      <p class="detail__summary">${esc(r.summary)}</p>
      <div class="detail__grid">
        <div>
          <h3>Field comparison</h3>
          ${r.diffs.length ? `<table class="diff"><thead><tr><th>Field</th><th>As cited</th><th>Scholarly record</th></tr></thead><tbody>${r.diffs.map(diffRow).join("")}</tbody></table>` : '<p class="errors">Nothing to compare.</p>'}
          <div class="raw"><h3>As written</h3><p>${esc(r.reference.raw)}</p><p class="parsed-by">${esc(parsedBy)}</p></div>
        </div>
        <div class="evidence">
          <div><h3>${r.best_match ? "Evidence" : "Closest records (none match)"}</h3>${doi}</div>
          ${cands}
          ${errors}
        </div>
      </div>`;
  }

  /* ----------------------------------------------------------- filters */
  function setFilter(filter) {
    state.filter = filter;
    $$("[data-filter]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.filter === filter)));
    applyFilter();
  }
  function applyFilter() {
    let visible = 0;
    $$(".row", el.rows).forEach((li) => {
      const show = state.filter === "all" || li.dataset.status === state.filter;
      li.hidden = !show;
      if (show) visible += 1;
    });
    el.emptyFilter.hidden = visible > 0 || state.refs.length === 0;
  }
  $$("[data-filter]").forEach((b) => b.addEventListener("click", () => setFilter(b.dataset.filter)));

  /* ------------------------------------------------------------ export */
  async function exportReport(fmt) {
    const results = Array.from(state.results.values()).sort((a, b) => a.index - b.index);
    const c = counts();
    const report = {
      mode: state.mode,
      summary: { total: results.length, verified: c.verified, mismatched: c.mismatched, not_found: c.not_found, doi_broken: c.doi_broken, unverifiable: c.unverifiable },
      results,
    };
    const res = await fetch(`/api/export/${fmt}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(report) });
    if (!res.ok) { el.statusLine.textContent = "Export failed."; return; }
    const blob = await res.blob();
    const names = { apa: "corrected-references.txt", csv: "phantom-cite-report.csv", json: "phantom-cite-report.json" };
    const url = URL.createObjectURL(blob);
    const a = Object.assign(document.createElement("a"), { href: url, download: names[fmt] });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  $$("[data-export]").forEach((b) => b.addEventListener("click", () => exportReport(b.dataset.export)));

  /* ------------------------------------------------------------- theme */
  const THEME_KEY = "phantomcite-theme";
  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
  function applyTheme(pref) {
    const resolved = pref === "light" || pref === "dark" ? pref : darkQuery.matches ? "dark" : "light";
    const root = document.documentElement;
    root.classList.add("theme-switching");
    root.dataset.theme = resolved;
    root.dataset.themePref = pref;
    $('meta[name="theme-color"]').setAttribute("content", resolved === "dark" ? "#0f1218" : "#ffffff");
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove("theme-switching")));
  }
  const storedPref = () => {
    try { return localStorage.getItem(THEME_KEY) || "system"; } catch { return "system"; }
  };
  $$('input[name="theme"]').forEach((input) => {
    input.checked = input.value === storedPref();
    input.addEventListener("change", () => {
      try {
        if (input.value === "system") localStorage.removeItem(THEME_KEY);
        else localStorage.setItem(THEME_KEY, input.value);
      } catch { /* private mode: theme still applies for this page */ }
      applyTheme(input.value);
    });
  });
  darkQuery.addEventListener("change", () => { if (storedPref() === "system") applyTheme("system"); });
  applyTheme(storedPref());

  /* -------------------------------------------------------------- init */
  async function init() {
    $("#kbd-mod").textContent = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent) ? "⌘" : "Ctrl";
    try {
      state.config = await (await fetch("/api/config")).json();
    } catch {
      state.config = { default_mode: "live", llm_available: false, demo_available: false };
    }
    if (state.config.default_mode === "demo") $("#mode-demo").checked = true;
    if (!state.config.demo_available) $("#mode-demo").disabled = true;
    if (!state.config.llm_available) {
      el.llm.disabled = true;
      el.llmSwitch.classList.add("is-disabled");
      el.llmHint.textContent = "Not configured";
      el.llmSwitch.title = "Set PHANTOMCITE_LLM_BASE_URL and PHANTOMCITE_LLM_MODEL on the server to enable";
    }
  }
  init();
})();
