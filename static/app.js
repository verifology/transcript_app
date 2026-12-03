"use strict";
const $ = (id) => document.getElementById(id);
const RECENT_KEY = "transcripts.recent.v1";
let current = null; // { title, platform, file, txt, ... }

// ---------- helpers ----------
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 1800);
}
function show(id, on) { $(id).style.display = on ? "block" : "none"; }
function setError(msg) { $("error").textContent = msg || ""; show("error", !!msg); }
function setProgress(stage, pct) {
  show("progress", true);
  $("stage").textContent = stage;
  $("pct").textContent = pct != null ? Math.round(pct) + "%" : "";
  $("bar").classList.toggle("indet", pct == null);
  $("bar").firstElementChild.style.width = pct != null ? pct + "%" : "";
}
function fmtDur(s) { s = Math.round(s || 0); return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60}s` : `${s}s`; }
function loadRecent() { try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; } catch { return []; } }
function saveRecent(list) { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 15))); } catch {} }

// ---------- result ----------
function renderResult(r) {
  current = r;
  $("r-platform").textContent = r.platform;
  $("r-source").textContent = r.source === "subtitrari" ? "din subtitrări" : "transcris audio";
  $("r-title").textContent = r.title || "(fără titlu)";
  $("r-sub").textContent = [r.author, fmtDur(r.duration), r.language && r.language.toUpperCase()].filter(Boolean).join(" · ");
  $("r-text").textContent = r.text || "(nu a fost detectată vorbire)";
  show("result", true);
}

function renderRecent() {
  const list = loadRecent();
  $("recent").hidden = list.length === 0;
  const ul = $("recent-list"); ul.innerHTML = "";
  list.forEach((r, i) => {
    const li = document.createElement("li"), b = document.createElement("button");
    const chip = document.createElement("span"); chip.className = "chip"; chip.textContent = r.platform;
    const t = document.createElement("span"); t.className = "t"; t.textContent = r.title || r.url;
    const d = document.createElement("span"); d.className = "d"; d.textContent = new Date(r.at).toLocaleDateString("ro-RO");
    b.append(chip, t, d); b.type = "button";
    b.onclick = () => { setError(""); show("progress", false); renderResult(list[i]); window.scrollTo({ top: 0, behavior: "smooth" }); };
    li.append(b); ul.append(li);
  });
}

// ---------- actions ----------
$("paste").onclick = async () => {
  try { $("link").value = (await navigator.clipboard.readText()).trim(); $("link").focus(); }
  catch { $("link").focus(); toast("Ține apăsat în câmp → Lipește"); }
};

$("copy").onclick = async () => {
  if (!current) return;
  try { await navigator.clipboard.writeText(current.text); toast("Copiat ✓"); }
  catch { toast("Nu am putut copia — selectează textul manual"); }
};

function txtFile() { return new File([current.txt], current.file, { type: "text/plain" }); }

$("dl").onclick = () => {
  if (!current) return;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(txtFile()); a.download = current.file;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
};

$("share").onclick = async () => {
  if (!current) return;
  const file = txtFile();
  try {
    if (navigator.canShare && navigator.canShare({ files: [file] })) await navigator.share({ files: [file], title: current.file });
    else if (navigator.share) await navigator.share({ title: current.title, text: current.text });
    else $("dl").click();
  } catch (e) { if (e.name !== "AbortError") $("dl").click(); }
};

// ---------- submit + polling ----------
$("f").onsubmit = async (e) => {
  e.preventDefault();
  setError(""); show("result", false); $("go").disabled = true;
  setProgress("Trimit linkul…", null);
  try {
    const r = await fetch("/api/jobs", { method: "POST", body: new FormData($("f")) });
    if (r.status === 401) { location.href = "/login"; return; }
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Eroare");
    poll(j.id, Date.now(), 0);
  } catch (err) { fail(err.message); }
};

function fail(msg) { show("progress", false); setError(msg); $("go").disabled = false; }

async function poll(id, t0, errors) {
  let j;
  try {
    const r = await fetch(`/api/jobs/${id}`);
    if (r.status === 401) { location.href = "/login"; return; }
    j = await r.json();
    if (!r.ok) return fail(j.detail || "Eroare");
    errors = 0;
  } catch {
    if (++errors > 30) return fail("Am pierdut legătura cu serverul.");
    setProgress("Reconectare…", null);
    return setTimeout(() => poll(id, t0, errors), 3000);
  }
  if (j.status === "error") return fail(j.error);
  if (j.status === "done") return finish(id, j);
  const secs = Math.round((Date.now() - t0) / 1000);
  if (j.status === "queued") setProgress(j.ahead ? `În așteptare (${j.ahead} înainte)… ${secs}s` : `În așteptare… ${secs}s`, null);
  else setProgress(`${j.stage || "Lucrez"}… ${secs}s`, j.pct);
  setTimeout(() => poll(id, t0, errors), 1500);
}

async function finish(id, j) {
  let txt = j.text;
  try { txt = await (await fetch(`/api/jobs/${id}/txt`)).text(); } catch {}
  const r = { ...j, txt, url: j.url, at: Date.now() };
  delete r.status; delete r.created; delete r.stage; delete r.pct; delete r.ahead;
  show("progress", false); $("go").disabled = false;
  renderResult(r);
  saveRecent([r, ...loadRecent().filter((x) => x.url !== r.url)]);
  renderRecent();
  $("link").value = "";
}

// ---------- startup ----------
renderRecent();
const q = new URLSearchParams(location.search);
if (q.get("link")) {
  $("link").value = q.get("link");
  history.replaceState(null, "", "/");
  if (q.get("auto")) $("f").requestSubmit();
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
