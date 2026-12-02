// The QC site's page (capture/qc_site.py serves it and the data). Values from the data are set as text,
// never as markup. Drafts of a review stay in this browser (localStorage) until submitted.
"use strict";
const CATS = ["geometry_continuity", "geometry_accuracy", "lighting_continuity", "lighting_accuracy",
              "npc_continuity", "npc_accuracy", "plausibility"];
const S = { index: null, game: null, round: null, view: null, mainKey: null };

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false)
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}
const fmt = (v, d = 3) => (v === null || v === undefined) ? "" : (typeof v === "number" ? +v.toFixed(d) : String(v));
async function api(path, opts) {
  const r = await fetch(path, Object.assign({ credentials: "same-origin" }, opts || {}));
  let j = {};
  try { j = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}

// --- lightbox ---------------------------------------------------------------------------------
// Any picture opens here at the size of the window; a click on it shows it at its actual size
// (scroll to move about), the arrows step through the group it came from (a finding's pictures,
// a take's sheets, a camera's clip frames), Esc or a click beside it closes it.
const box = document.getElementById("lightbox");
const boxImg = box.querySelector(".lb-stage img"), boxCap = box.querySelector(".cap"), boxOpen = box.querySelector(".lb-open");
const LB = { list: [], i: 0 };
function zoom(url, cap, list) {
  LB.list = (list && list.length) ? list : [{ url, cap }];
  LB.i = Math.max(0, LB.list.findIndex(x => x.url === url));
  showZoom();
  box.hidden = false;
  box.focus();
}
function showZoom() {
  const it = LB.list[LB.i];
  box.classList.remove("actual");
  boxImg.src = it.url;
  boxCap.textContent = (it.cap || it.url.split("/").pop()) + (LB.list.length > 1 ? `  (${LB.i + 1}/${LB.list.length})` : "");
  boxOpen.href = it.url;
  box.classList.toggle("single", LB.list.length < 2);
}
function stepZoom(d) { if (LB.list.length > 1) { LB.i = (LB.i + d + LB.list.length) % LB.list.length; showZoom(); } }
function closeZoom() { box.hidden = true; boxImg.removeAttribute("src"); }
box.tabIndex = -1;
boxImg.addEventListener("click", e => { e.stopPropagation(); box.classList.toggle("actual"); });
box.querySelector(".lb-stage").addEventListener("click", e => { if (e.target === e.currentTarget) closeZoom(); });
box.querySelector(".lb-close").addEventListener("click", closeZoom);
box.querySelector(".lb-prev").addEventListener("click", () => stepZoom(-1));
box.querySelector(".lb-next").addEventListener("click", () => stepZoom(1));
document.addEventListener("keydown", e => {
  if (box.hidden) return;
  if (e.key === "Escape") closeZoom();
  else if (e.key === "ArrowLeft") { e.preventDefault(); stepZoom(-1); }
  else if (e.key === "ArrowRight") { e.preventDefault(); stepZoom(1); }
});
// a picture in a group: group is [{url, cap}, ...] the arrows step through
const img = (url, cap, cls, group) => el("figure", {}, el("img", { src: url, loading: "lazy", alt: cap || "", class: cls,
  title: "click to enlarge", onclick: () => zoom(url, cap, group) }), cap ? el("figcaption", { text: cap }) : null);
const gallery = items => { const g = items.map(x => ({ url: x.url, cap: x.cap })); return g.map(x => img(x.url, x.cap, null, g)); };

// --- drafts -----------------------------------------------------------------------------------
const draftKey = () => `qc-draft:${S.game}:${S.round}`;
function draft() {
  try { return Object.assign({ verdicts: {}, findings: [], note: "" }, JSON.parse(localStorage.getItem(draftKey()) || "{}")); }
  catch (e) { return { verdicts: {}, findings: [], note: "" }; }
}
function saveDraft(d) {
  try { localStorage.setItem(draftKey(), JSON.stringify(d)); } catch (e) { /* private mode: kept in memory only */ }
  S.mem = d;
  updateSubmit();
}
function currentDraft() { return S.mem && S.memKey === draftKey() ? S.mem : (S.memKey = draftKey(), S.mem = draft()); }
function changes(d) {
  const v = Object.values(d.verdicts).filter(x => x.verdict || (x.comment || "").trim() || x.done || x.reopen).length;
  return v + d.findings.length + ((d.note || "").trim() ? 1 : 0);
}

// --- navigation -------------------------------------------------------------------------------
function setHash() { location.hash = S.game ? `${S.game}/${S.round || ""}` : ""; }
function fromHash() {
  const [g, r] = decodeURIComponent(location.hash.slice(1)).split("/");
  return { game: g || null, round: r ? parseInt(r, 10) : null };
}
async function refreshIndex() {
  try {
    S.index = await api("/api/index");
  } catch (e) {
    document.getElementById("status").textContent = "cannot reach the site: " + e.message;
    return;
  }
  document.getElementById("status").textContent = "updated " + new Date().toLocaleTimeString();
  const h = fromHash();
  const games = S.index.games;
  if (!S.game) S.game = (games.find(g => g.game === h.game) || games[0] || {}).game || null;
  renderTabs();
  renderRounds();
  const g = games.find(x => x.game === S.game);
  if (g && !S.round) {
    const want = g.rounds.find(r => r.round === h.round) || g.rounds[g.rounds.length - 1];
    if (want) return openRound(want.round);
  }
  if (g && S.round) {
    const r = g.rounds.find(x => x.round === S.round);
    if (r && S.view && r.changed > (S.view.changed || 0) + 0.5) await openRound(S.round, true);
  }
}
function renderTabs() {
  const t = document.getElementById("tabs");
  t.replaceChildren(...S.index.games.map(g => el("button", {
    class: g.game === S.game ? "on" : "", text: g.title,
    onclick: () => { S.game = g.game; S.round = null; S.view = null; setHash(); renderTabs(); renderRounds(); refreshIndex(); }
  })));
}
function renderRounds() {
  const nav = document.getElementById("rounds");
  const g = (S.index.games || []).find(x => x.game === S.game);
  if (!g) { nav.replaceChildren(el("p", { class: "muted pad", text: "No rounds yet." })); return; }
  const led = g.ledger || {};
  nav.replaceChildren(
    el("div", { class: "section-title", text: "Rounds" }),
    ...[...g.rounds].reverse().map(r => el("button", { class: "rnd" + (r.round === S.round ? " on" : ""),
      onclick: () => openRound(r.round) },
      el("div", { class: "top" }, el("strong", { text: "Round " + r.round }), el("span", { class: "chip " + r.state.replace(" ", "-"), text: r.state })),
      el("div", { class: "counts", text: `${r.takes} takes · findings ${r.findings["3"] || 0}/${r.findings["2"] || 0}/${r.findings["1"] || 0}` +
        (r.carried ? ` · ${r.carried} carried` : "") + (r.human ? ` · ${r.human} yours` : "") }))),
    el("div", { class: "section-title", text: "Ledger" }),
    el("div", { class: "meta", style: "padding:0 8px" }, `open ${led.open || 0} · unknown ${led.unknown || 0} · gone ${led.gone || 0} · done ${led.done || 0}`),
    el("div", { class: "section-title", text: "Captures" }),
    el("div", { class: "meta", style: "padding:0 8px" }, "Capture QC (production takes pinned to a round, accepted or rejected) is planned: BACKLOG.")
  );
}
async function openRound(rnd, keepMain) {
  S.round = rnd;
  setHash();
  renderRounds();
  let v;
  try { v = await api(`/api/round?game=${encodeURIComponent(S.game)}&round=${rnd}`); }
  catch (e) { document.getElementById("round").replaceChildren(el("p", { class: "pad msg err", text: e.message })); return; }
  S.view = v;
  const key = JSON.stringify([v.game, v.round, v.manifest.commit, v.takes.map(t => t.take)]);
  if (!keepMain || key !== S.mainKey) { renderMain(v); S.mainKey = key; }
  renderReview(v);
}

// --- the round's data (centre) -----------------------------------------------------------------
function kv(obj) {
  return el("table", {}, Object.entries(obj || {}).map(([k, v]) => el("tr", {}, el("th", { text: k }),
    el("td", {}, typeof v === "object" ? el("pre", { text: JSON.stringify(v, null, 1) }) : String(v)))));
}
function renderMain(v) {
  const m = v.manifest || {};
  const main = document.getElementById("round");
  main.scrollTop = 0;
  main.replaceChildren(
    el("h2", {}, `${v.title} — round ${v.round} `, el("span", { class: "chip " + v.state.replace(" ", "-"), text: v.state })),
    el("div", { class: "meta", text: [m.commit && "commit " + m.commit, m.created_on, v.takes.length + " takes"].filter(Boolean).join(" · ") }),
    m.changes_since_last_round ? el("div", { class: "card" }, el("h4", { text: "Changes since the last round" }), el("div", { class: "prose", text: m.changes_since_last_round })) : null,
    m.tools_new ? el("div", { class: "card" }, el("h4", { text: "Tools new this round" }), el("div", { class: "prose", text: m.tools_new })) : null,
    (m.data_per_take || m.tools_hint) ? el("details", { class: "card" }, el("summary", { text: "What each take holds" }),
      el("ul", {}, (m.data_per_take || []).map(x => el("li", { text: x }))), m.tools_hint ? el("p", { class: "meta", text: m.tools_hint }) : null) : null,
    ...v.takes.map((t, i) => renderTake(t, i === 0))
  );
}
function metricsTable(t) {
  if (t.temporal && t.temporal.length) {
    return el("table", {}, el("tr", {}, ["camera", "roughness", "pixels > 12", "brightness jitter", "first step", "drift", "pops", "blips", "steps flagged"].map(h => el("th", { text: h }))),
      t.temporal.map(m => el("tr", {}, el("td", { text: m.camera }), el("td", { class: "num", text: fmt(m.roughness) }),
        el("td", { class: "num", text: m.share_over_12 === null || m.share_over_12 === undefined ? "" : (m.share_over_12 * 100).toFixed(2) + "%" }),
        el("td", { class: "num", text: fmt(m.brightness_jitter) }), el("td", { class: "num", text: fmt(m.first_step_ratio, 2) }),
        el("td", { class: "num", text: fmt(m.exposure_drift, 4) }), el("td", { class: "num", text: fmt(m.pop_count, 0) }),
        el("td", { text: (m.brightness_blips || []).map(b => `${b.clip_frame} (${fmt(b.levels_off_median, 2)})`).join(", ") }),
        el("td", { text: (m.brightness_step_flags || []).map(b => `→${b.to_clip_frame} (${fmt(b.levels, 2)})`).join(", ") }))));
  }
  const s = t.sweep || {};
  if (s.plain || s.warped) {
    const row = (n, m) => m ? el("tr", {}, el("td", { text: n }), el("td", { class: "num", text: fmt(m.roughness) }),
      el("td", { class: "num", text: m.share_over_12 === undefined ? "" : (m.share_over_12 * 100).toFixed(2) + "%" }),
      el("td", { class: "num", text: fmt(m.brightness_jitter) }), el("td", { text: (m.worst || []).map(w => w.pose).join(", ") })) : null;
    return el("table", {}, el("tr", {}, ["sweep", "roughness", "pixels > 12", "brightness jitter", "worst poses"].map(h => el("th", { text: h }))),
      row("as captured", s.plain), row("camera turn taken out", s.warped));
  }
  return el("p", { class: "meta", text: "No metrics in this take." });
}
function frameViewer(t) {
  if (!t.frames || !t.frames.length) return el("p", { class: "meta", text: "No frames sent." });
  const cams = [...new Set(t.frames.map(f => f.camera))].sort();
  const sel = el("select", {}, cams.map(c => el("option", { value: c, text: c })));
  const slider = el("input", { type: "range", min: 0, max: 0, value: 0 });
  const label = el("span", { class: "meta" });
  const pic = el("img", { alt: "frame", loading: "lazy" });
  let list = [];
  const show = () => {
    const f = list[+slider.value];
    if (!f) return;
    pic.src = f.url;
    label.textContent = `${f.name} · clip frame ${f.frame}` + (f.world_time_s !== undefined && f.world_time_s !== null ? ` · world ${fmt(f.world_time_s, 4)} s` : "") +
      (f.wall_time ? ` · ${f.wall_time}` : "") + `  (${+slider.value + 1}/${list.length})`;
    pic.onclick = () => zoom(f.url, null, list.map(x => ({ url: x.url, cap: `${x.name} · clip frame ${x.frame}` +
      (x.world_time_s !== undefined && x.world_time_s !== null ? ` · world ${fmt(x.world_time_s, 4)} s` : "") })));
  };
  const pick = () => {
    list = t.frames.filter(f => f.camera === sel.value).sort((a, b) => (a.frame - b.frame) || a.name.localeCompare(b.name));
    slider.max = Math.max(0, list.length - 1); slider.value = 0; show();
  };
  sel.onchange = pick; slider.oninput = show;
  const step = d => { slider.value = Math.min(+slider.max, Math.max(0, +slider.value + d)); show(); };
  pick();
  return el("div", { class: "viewer" }, el("div", { class: "row" }, sel, el("button", { class: "link", text: "◀", onclick: () => step(-1) }),
    slider, el("button", { class: "link", text: "▶", onclick: () => step(1) }), label), pic);
}
function renderTake(t, open) {
  const k = t.take_json || {};
  const ttl = `${t.title || t.location || t.take} · ${t.kind || ""}`;
  const npc = t.npc;
  return el("details", { class: "take card", open: open || null },
    el("summary", {}, el("h3", { text: ttl }), " ", t.new_this_round === false ? el("span", { class: "chip", text: "sent again" }) : null,
      el("div", { class: "meta", text: [t.take, t.started, t.made_with && "made with " + t.made_with, t.clip_frames && t.clip_frames + " clip frames",
        (t.cameras || []).join(", "), t.frames_sent && t.frames_sent + " frames sent"].filter(Boolean).join(" · ") })),
    (t.known && t.known.length) ? el("div", { class: "note" }, el("strong", { text: "Known: " }), t.known.join(" ")) : null,
    t.frames_text ? el("div", { class: "meta", text: "Frames sent: " + t.frames_text }) : null,
    t.videos.length ? [el("h4", { text: "Videos" }), el("div", { class: "grid big" }, t.videos.map(u => el("figure", {},
      el("video", { src: u, controls: true, muted: true, loop: true, preload: "metadata", playsinline: true }), el("figcaption", { text: u.split("/").pop() }))))] : null,
    el("h4", { text: "Metrics" }), metricsTable(t),
    t.metric_images.length ? el("div", { class: "grid" }, gallery(t.metric_images.map(x => ({ url: x.url, cap: x.name })))) : null,
    el("h4", { text: "Frames" }), frameViewer(t),
    t.sheets.length ? [el("h4", { text: "Sheets" }), el("div", { class: "grid big" }, gallery(t.sheets.map(u => ({ url: u, cap: u.split("/").pop() }))))] : null,
    t.evidence.length ? [el("h4", { text: "Evidence" }), el("div", { class: "grid big" }, gallery(t.evidence.map(x => ({ url: x.url, cap: x.name }))))] : null,
    Object.keys(t.evidence_text || {}).length ? Object.entries(t.evidence_text).map(([n, txt]) => el("details", {}, el("summary", { text: n }), el("pre", { text: txt || "" }))) : null,
    npc ? [el("h4", { text: "People, animals, vehicles" }),
      el("div", { class: "meta", text: `${npc.tracks} tracks within ${npc.reach_m || "?"} m · flags ${JSON.stringify(npc.flag_counts || {})} · ${npc.overlaps} overlapping pairs · ${npc.close_to_camera} close to a camera` }),
      npc.images.length ? el("div", { class: "grid big" }, gallery(npc.images.map(x => ({ url: x.url, cap: x.name })))) : null,
      npc.by_track.some(x => x.flags.length) ? el("table", {}, el("tr", {}, ["track", "kind", "clip frames", "path m", "m/s", "flags"].map(h => el("th", { text: h }))),
        npc.by_track.filter(x => x.flags.length).map(x => el("tr", {}, el("td", { text: x.track }), el("td", { text: x.kind }),
          el("td", { text: (x.frames || []).join("–") }), el("td", { class: "num", text: fmt(x.path_m, 2) }), el("td", { class: "num", text: fmt(x.mean_speed_m_s, 2) }),
          el("td", { text: x.flags.join(", ") })))) : null,
      npc.events.length ? el("details", {}, el("summary", { text: `Entering and leaving (${npc.events.length})` }),
        el("table", {}, npc.events.map(e => el("tr", {}, el("td", { text: e.frame }), el("td", { text: e.what }), el("td", { text: e.track }),
          el("td", { text: e.kind }), el("td", { text: `${e.distance_m} m of ${e.reach_m}` }), el("td", { text: e.at })))) ) : null] : null,
    Object.keys(k).length ? el("details", {}, el("summary", { text: "Take settings and record" }), kv(k)) : null,
    t.other.length ? el("details", {}, el("summary", { text: `Other files (${t.other.length})` }),
      el("ul", {}, t.other.map(o => el("li", {}, el("a", { href: o.url, target: "_blank", text: o.name }))))) : null
  );
}

// --- findings and the review (right) ---------------------------------------------------------
function statusOf(id) { const e = S.view.ledger[id]; return e ? e.status : "open"; }
function verdictControls(id, closed) {
  const set = patch => { const nd = currentDraft(); nd.verdicts[id] = Object.assign({}, nd.verdicts[id] || {}, patch); saveDraft(nd); paint(); };
  const ta = el("textarea", { placeholder: "Comment (optional)", oninput: e => { const nd = currentDraft();
    nd.verdicts[id] = Object.assign({}, nd.verdicts[id] || {}, { comment: e.target.value }); saveDraft(nd); } });
  ta.value = (currentDraft().verdicts[id] || {}).comment || "";
  const row = el("div", { class: "ctl" });
  const paint = () => {
    const c = currentDraft().verdicts[id] || {};
    const btn = (val, label) => el("button", { class: "v " + val + (c.verdict === val ? " on" : ""), text: label,
      onclick: () => set({ verdict: c.verdict === val ? null : val }) });
    row.replaceChildren(btn("agree", "Agree"), btn("disagree", "Disagree"), btn("unsure", "Can't tell"),
      closed ? el("label", {}, el("input", { type: "checkbox", checked: c.reopen || null, onchange: e => set({ reopen: e.target.checked }) }), "Reopen")
        : el("label", {}, el("input", { type: "checkbox", checked: c.done || null, onchange: e => set({ done: e.target.checked }) }), "Mark done"));
  };
  paint();
  return el("div", {}, row, ta);
}
function ledgerNotes(e) {
  if (!e) return null;
  const out = [];
  if (e.verdict) out.push(el("div", { class: "note" }, el("strong", { text: "You: " }), `${e.verdict.verdict || "comment"} (round ${e.verdict.round})` + (e.verdict.comment ? ` — ${e.verdict.comment}` : "")));
  if (e.triage) out.push(el("div", { class: "note" }, el("strong", { text: "Triage: " }), `${e.triage.status} (round ${e.triage.round})` + (e.triage.note ? ` — ${e.triage.note}` : "")));
  if (e.history && e.history.length) out.push(el("details", {}, el("summary", { class: "meta", text: `History (${e.history.length})` }),
    el("table", {}, e.history.map(h => el("tr", {}, el("td", { text: h.round }), el("td", { text: h.source }), el("td", { text: h.kind + (h.verdict ? ": " + h.verdict : "") }),
      el("td", { text: h.note || "" }))))));
  return out;
}
function findingCard(f, e) {
  const status = e ? e.status : "open";
  const closed = status === "gone" || status === "done";
  const takeTitle = f.take ? f.take.split("__")[0] : "";
  return el("div", { class: "finding" + (closed ? " closed" : "") },
    el("div", { class: "hd" }, el("span", { class: "id", text: f.id || "" }), el("span", { class: "chip " + status, text: status }),
      f.status && f.status !== status ? el("span", { class: "chip", text: f.status }) : null,
      f.confidence ? el("span", { class: "chip c" + f.confidence, text: "confidence " + f.confidence }) : null,
      (f.categories || []).map(c => el("span", { class: "chip", text: c.replace("_", " ") })),
      f.same_as ? el("span", { class: "chip", text: "same as " + f.same_as }) : null, e && e.source === "human" ? el("span", { class: "chip", text: "yours" }) : null),
    el("div", { class: "meta", text: [takeTitle, (f.cameras || []).join(", "), (f.clip_frames || []).length ? "clip frames " + f.clip_frames.join(", ") : ""].filter(Boolean).join(" · ") }),
    el("div", { class: "what", text: f.what || "" }),
    f.suspected_cause ? el("div", { class: "meta", text: "Suspected cause: " + f.suspected_cause }) : null,
    (f.image_urls || []).length ? el("div", { class: "thumbs" }, f.image_urls.map((u, i, all) => el("img", { src: u, loading: "lazy", alt: "", title: "click to enlarge",
      onclick: () => zoom(u, null, all.map(v => ({ url: v, cap: `${f.id || "finding"} · ${v.split("/").pop()}` }))) }))) : null,
    f.evidence && (f.evidence.numbers || (f.evidence.tool_runs || []).length) ? el("details", {}, el("summary", { class: "meta", text: "Evidence" }),
      f.evidence.numbers ? el("div", { class: "meta", text: f.evidence.numbers }) : null,
      (f.evidence.tool_runs || []).map(r => el("pre", { text: `${r.command}\n${String(r.output || "").slice(0, 1500)}` }))) : null,
    ledgerNotes(e), verdictControls(f.id, closed));
}
function newFindingForm() {
  const takes = S.view.takes;
  const tsel = el("select", {}, el("option", { value: "", text: "Take (optional)" }), takes.map(t => el("option", { value: t.take, text: `${t.title || t.location} · ${t.kind}` })));
  const cams = el("input", { type: "text", placeholder: "Cameras, e.g. near_temporal_00, near_moving" });
  const frames = el("input", { type: "text", placeholder: "Clip frames, e.g. 12, 13" });
  const conf = el("select", {}, [3, 2, 1].map(c => el("option", { value: c, text: "confidence " + c, selected: c === 2 || null })));
  const what = el("textarea", { placeholder: "What is wrong (required)" });
  const cats = CATS.map(c => el("label", {}, el("input", { type: "checkbox", value: c }), c.replace("_", " ")));
  const msg = el("span", { class: "msg" });
  const add = () => {
    const chosen = cats.map(l => l.querySelector("input")).filter(i => i.checked).map(i => i.value);
    if (!what.value.trim() || !chosen.length) { msg.className = "msg err"; msg.textContent = "A description and at least one category are needed."; return; }
    const d = currentDraft();
    d.findings.push({ take: tsel.value || null, cameras: cams.value.split(",").map(s => s.trim()).filter(Boolean),
      clip_frames: frames.value.split(",").map(s => parseInt(s, 10)).filter(n => !isNaN(n)), confidence: +conf.value,
      categories: chosen, what: what.value.trim() });
    saveDraft(d); renderReview(S.view);
  };
  return el("div", { class: "form" }, el("strong", { text: "Add a finding" }), tsel, cams, frames, conf, el("div", { class: "cats" }, cats), what,
    el("div", {}, el("button", { class: "primary", text: "Add to this review", onclick: add }), " ", msg));
}
function renderReview(v) {
  const aside = document.getElementById("review");
  const scroll = aside.scrollTop;
  const r = v.review;
  const d = currentDraft();
  const head = el("div", { class: "rv-head" },
    el("div", {}, el("strong", { text: "Findings" }), " ", el("span", { class: "chip " + v.state.replace(" ", "-"), text: v.state })),
    r ? el("div", { class: "meta", text: `reviewer ${((r.reviewer || {}).model) || "?"} · ${r.findings.length} findings · ${(r.gone || []).length} gone · ${(r.carried || []).length} carried` }) :
      el("div", { class: "meta", text: v.state === "reviewing" ? "The agent review is running; its findings appear here when it finishes." :
        "No agent review of this round yet." }),
    v.report_md ? el("a", { href: v.report_md, target: "_blank", text: "report.md" }) : null);
  const body = el("div", { class: "rv-body" });
  if (r && (r.problems || []).length) body.append(el("details", {}, el("summary", { class: "meta", text: `Problems with the review (${r.problems.length})` }),
    el("ul", {}, r.problems.map(p => el("li", { class: "meta", text: p })))));
  if (r) body.append(...r.findings.map(f => findingCard(f, v.ledger[f.id])));
  const carried = (r && r.carried) || [];
  if (carried.length) {
    body.append(el("h4", { text: "Carried forward: not acknowledged by this round's reviewer" }));
    body.append(...carried.map(c => findingCard(Object.assign({ id: c.id }, v.ledger[c.id] || {}), v.ledger[c.id])));
  }
  if (!r && v.known.length) {
    body.append(el("h4", { text: `Earlier findings the reviewer is checking (${v.known.length})` }));
    body.append(...v.known.map(k => findingCard(Object.assign({}, k, { status: null }), v.ledger[k.id])));
  }
  if (r && (r.gone || []).length) body.append(el("h4", { text: "Gone since the last round" }), el("ul", {}, r.gone.map(g => el("li", {}, el("strong", { text: g.previous_id + ": " }), g.why || ""))));
  if (r && (r.requests || []).length) body.append(el("details", {}, el("summary", { class: "meta", text: `The reviewer's requests (${r.requests.length})` }),
    el("ul", {}, r.requests.map(q => el("li", { class: "meta", text: `(${q.kind}) ${q.what}: ${q.why || ""}` })))));
  body.append(el("h4", { text: "Your findings" }));
  if (v.human.length) body.append(...v.human.map(h => findingCard(h, v.ledger[h.id])));
  body.append(...d.findings.map((f, i) => el("div", { class: "pending" }, el("strong", { text: "Not submitted yet: " }), f.what, " ",
    el("button", { class: "link", text: "remove", onclick: () => { const nd = currentDraft(); nd.findings.splice(i, 1); saveDraft(nd); renderReview(S.view); } }))));
  body.append(newFindingForm());
  const note = el("textarea", { placeholder: "A note to the master session about this round (optional)",
    oninput: e => { const nd = currentDraft(); nd.note = e.target.value; saveDraft(nd); } });
  note.value = d.note || "";
  body.append(el("h4", { text: "Note" }), note);
  const msg = el("span", { class: "msg", id: "submit-msg" });
  const sub = el("button", { class: "primary", id: "submit-btn", text: "Submit review", onclick: submit });
  const bar = el("div", { class: "submitbar" }, el("span", { class: "meta", id: "submit-count" }), msg, sub);
  aside.replaceChildren(head, body, bar);
  aside.scrollTop = scroll;
  updateSubmit();
}
function updateSubmit() {
  const n = changes(currentDraft());
  const c = document.getElementById("submit-count");
  const b = document.getElementById("submit-btn");
  if (c) c.textContent = n ? `${n} change${n > 1 ? "s" : ""} not submitted` : "nothing to submit";
  if (b) b.disabled = !n;
}
async function submit() {
  const d = currentDraft();
  const msg = document.getElementById("submit-msg");
  const body = { game: S.game, round: S.round, note: d.note || "", new_findings: d.findings,
    verdicts: Object.entries(d.verdicts).map(([id, x]) => Object.assign({ id }, x)) };
  try {
    const res = await api("/api/submit", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    try { localStorage.removeItem(draftKey()); } catch (e) { /* ignore */ }
    S.mem = { verdicts: {}, findings: [], note: "" };
    await openRound(S.round, true);
    const m = document.getElementById("submit-msg");
    if (m) { m.className = "msg ok"; m.textContent = "Submitted" + (res.ids && res.ids.length ? ": new " + res.ids.join(", ") : "") + "."; }
  } catch (e) {
    msg.className = "msg err"; msg.textContent = e.message;
  }
}

window.addEventListener("hashchange", () => {
  const h = fromHash();
  if (h.game && h.game !== S.game) { S.game = h.game; S.round = null; refreshIndex(); }
  else if (h.round && h.round !== S.round) openRound(h.round);
});
refreshIndex();
setInterval(refreshIndex, 20000);
