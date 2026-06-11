"""Self-contained HTML replay of one sync run.

    python -m specsync dashboard <specsync-report.json> [-o out.html]

Embeds the run report into a single HTML file (no server, no dependencies)
that replays the run: spec diff -> transformations -> property-test grid
going red -> repair loop firing -> green -> final verdict. Presentation
polish only; the verification itself lives in the pipeline, not here.
"""
from __future__ import annotations

import json
from pathlib import Path

TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>specsync run — __TITLE__</title>
<style>
  :root { --bg:#0d1117; --panel:#161b22; --line:#30363d; --fg:#e6edf3;
          --dim:#8b949e; --red:#f85149; --green:#3fb950; --amber:#d29922;
          --blue:#58a6ff; }
  body { background:var(--bg); color:var(--fg);
         font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
         margin:0; padding:24px; }
  h1 { font-size:18px; margin:0 0 4px; }
  h2 { font-size:13px; color:var(--dim); text-transform:uppercase;
       letter-spacing:.08em; margin:0 0 10px; }
  .sub { color:var(--dim); margin-bottom:20px; }
  .panel { background:var(--panel); border:1px solid var(--line);
           border-radius:8px; padding:16px; margin-bottom:16px; }
  .row { display:flex; gap:16px; align-items:flex-start; flex-wrap:wrap; }
  .row .panel { flex:1; min-width:320px; }
  .chg { padding:6px 10px; border-left:3px solid var(--blue); margin:6px 0;
         background:#1c2128; border-radius:0 6px 6px 0; opacity:.25;
         transition:opacity .4s; }
  .chg.on { opacity:1; }
  .chg b { color:var(--blue); }
  .edit { color:var(--dim); margin:3px 0 3px 12px; opacity:.25;
          transition:opacity .4s; }
  .edit.on { opacity:1; }
  .edit.fault { color:var(--amber); }
  #grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(13px,1fr));
          gap:3px; }
  .cell { aspect-ratio:1; border-radius:3px; background:#21262d;
          transition:background .3s; }
  .cell.pass { background:var(--green); }
  .cell.fail { background:var(--red); animation:pulse 1s infinite; }
  @keyframes pulse { 50% { filter:brightness(1.6); } }
  #log { max-height:260px; overflow-y:auto; }
  .logline { margin:2px 0; }
  .logline .it { color:var(--blue); }
  .logline.repair { color:var(--amber); }
  .logline.fail { color:var(--red); }
  .logline.ok { color:var(--green); }
  #verdict { font-size:22px; font-weight:bold; text-align:center;
             padding:18px; border-radius:8px; opacity:0; transition:opacity .8s; }
  #verdict.show { opacity:1; }
  #verdict.consistent { color:var(--green); border:1px solid var(--green); }
  #verdict.failed { color:var(--red); border:1px solid var(--red); }
  .note { color:var(--dim); font-size:12px; margin-top:6px; }
  button { background:var(--blue); color:#06243f; border:0; padding:8px 18px;
           border-radius:6px; font:inherit; font-weight:bold; cursor:pointer; }
  button:disabled { opacity:.4; cursor:default; }
  .stat { display:inline-block; margin-right:18px; }
  .stat b { color:var(--blue); }
  .eq { opacity:.25; transition:opacity .4s; margin:4px 0; }
  .eq.on { opacity:1; }
  .eq .yes { color:var(--green); font-weight:bold; }
  .eq .no { color:var(--red); font-weight:bold; }
  .legend span { display:inline-block; width:11px; height:11px;
                 border-radius:3px; margin:0 4px 0 12px; vertical-align:-1px; }
</style>
</head>
<body>
<h1>specsync — verification-driven spec sync</h1>
<div class="sub" id="subtitle"></div>
<div class="panel">
  <button id="play">&#9654; Replay run</button>
  <span class="stat" style="margin-left:14px">changes <b id="s-chg">–</b></span>
  <span class="stat">properties/lang <b id="s-prop">–</b></span>
  <span class="stat">iterations <b id="s-iter">–</b></span>
  <span class="stat">repairs <b id="s-rep">–</b></span>
</div>
<div class="row">
  <div class="panel" style="flex:1.2">
    <h2>1 · semantic changeset (typed, not a text diff)</h2>
    <div id="changes"></div>
    <h2 style="margin-top:14px">2 · transformations applied</h2>
    <div id="edits"></div>
  </div>
  <div class="panel" style="flex:2">
    <h2>3 · spec-derived property grid — <span id="gridlang"></span>
      <span class="legend">untested<span style="background:#21262d"></span>
      pass<span style="background:var(--green)"></span>
      violation<span style="background:var(--red)"></span></span></h2>
    <div id="grid"></div>
    <div class="note">one cell per derived property (jqwik + hypothesis run
      the same catalogue; grid shows the union of both languages)</div>
    <h2 style="margin-top:14px">4 · verification &amp; repair loop</h2>
    <div id="log"></div>
  </div>
</div>
<div class="row">
  <div class="panel">
    <h2>5 · equivalence checks</h2>
    <div class="eq" id="eq-surface"></div>
    <div class="eq" id="eq-battery"></div>
  </div>
  <div class="panel" style="flex:1.4">
    <div id="verdict"></div>
    <div class="note">"consistent" means: every property derived from the new
      spec holds under generated property-based tests in both languages, the
      transformed code equals a from-scratch regeneration on its observable
      surface, and both bindings agree on a randomised operation battery.
      This is property-testing, <b>not</b> a formal proof.</div>
  </div>
</div>
<script>
const REPORT = __REPORT_JSON__;
const $ = id => document.getElementById(id);
const sleep = ms => new Promise(r => setTimeout(r, ms));

const props = REPORT.properties || [];
const iters = (REPORT.verification || {}).iterations || [];
const changes = REPORT.changeset || [];
const nRepairs = iters.reduce((a, i) => a + (i.repairs || []).length, 0);

$("subtitle").textContent =
  `${REPORT.old_spec.name} v${REPORT.old_spec.version} → ` +
  `v${REPORT.new_spec.version} · ${REPORT.old_spec.file} → ` +
  `${REPORT.new_spec.file} · ${REPORT.elapsed_seconds}s`;
$("s-chg").textContent = changes.length;
$("s-prop").textContent = props.length;
$("s-iter").textContent = iters.length;
$("s-rep").textContent = nRepairs;
$("gridlang").textContent = "java + python";

function build() {
  $("changes").innerHTML = changes.length
    ? changes.map((c, i) =>
        `<div class="chg" id="chg${i}"><b>${c.kind}</b> @ ${c.path}</div>`).join("")
    : '<div class="chg on">(empty changeset — specs identical)</div>';
  const edits = [];
  for (const lang of ["java", "python"])
    for (const e of (REPORT.transform_edits || {})[lang] || [])
      edits.push({lang, ...e});
  $("edits").innerHTML = edits.map((e, i) =>
    `<div class="edit ${e.action.includes("FAULT") ? "fault" : ""}" id="ed${i}">` +
    `[${e.lang}] ${e.file.split("/").pop()}: ${e.action}</div>`).join("");
  $("grid").innerHTML = props.map((p, i) =>
    `<div class="cell" id="c${i}" title="${p.id}\n${p.description}"></div>`)
    .join("");
  $("log").innerHTML = "";
  $("eq-surface").innerHTML = "";
  $("eq-battery").innerHTML = "";
  const v = $("verdict");
  v.className = ""; v.textContent = "";
}

function logLine(html, cls) {
  const d = document.createElement("div");
  d.className = "logline " + (cls || "");
  d.innerHTML = html;
  $("log").appendChild(d);
  $("log").scrollTop = $("log").scrollHeight;
}

async function replay() {
  $("play").disabled = true;
  build();
  await sleep(300);
  for (let i = 0; i < changes.length; i++) {
    $("chg" + i).classList.add("on");
    await sleep(350);
  }
  const edits = document.querySelectorAll(".edit");
  for (const e of edits) { e.classList.add("on"); await sleep(180); }
  await sleep(400);

  const idx = {}; props.forEach((p, i) => idx[p.id] = i);
  for (const it of iters) {
    logLine(`<span class="it">iteration ${it.iteration}</span> — running ` +
            `${props.length} generated property tests per language…`);
    await sleep(500);
    const failed = new Set();
    for (const lang of Object.keys(it.results)) {
      for (const pid of it.results[lang].failed_properties || [])
        failed.add(pid);
      if (it.results[lang].compile_error)
        logLine(`[${lang}] library failed to compile — all properties ` +
                `treated as violated`, "fail");
    }
    for (let i = 0; i < props.length; i++) {
      $("c" + i).className = "cell " +
        (failed.has(props[i].id) ? "fail" : "pass");
      if (i % 7 === 0) await sleep(18);
    }
    for (const lang of Object.keys(it.results)) {
      const r = it.results[lang];
      logLine(`[${lang}] ${r.passed}/${r.total} passed` +
              (r.failed_properties.length
               ? ` — ${r.failed_properties.length} violation(s)` : ""),
              r.green ? "ok" : "fail");
    }
    for (const pid of failed)
      logLine(`&nbsp;&nbsp;✗ ${pid}`, "fail");
    await sleep(700);
    for (const rep of it.repairs || []) {
      logLine(`&#128295; repair [${rep.language}] ${rep.description}`,
              "repair");
      await sleep(450);
    }
    if ((it.repairs || []).length) await sleep(500);
  }

  const se = REPORT.surface_equivalence || {};
  $("eq-surface").innerHTML =
    `transformed == regenerated (observable surface): java ` +
    `<span class="${se.java ? "yes" : "no"}">${se.java ? "✓" : "✗"}` +
    `</span> · python <span class="${se.python ? "yes" : "no"}">` +
    `${se.python ? "✓" : "✗"}</span>`;
  $("eq-surface").classList.add("on");
  await sleep(400);
  const xl = REPORT.cross_language || {};
  $("eq-battery").innerHTML =
    `cross-language battery (${xl.ops} ops): ` +
    `<span class="${xl.agree ? "yes" : "no"}">` +
    `${xl.agree ? "✓ outcomes + memory identical" : "✗ mismatch"}</span>`;
  $("eq-battery").classList.add("on");
  await sleep(600);

  const v = $("verdict");
  if (REPORT.verdict === "consistent") {
    v.textContent = "✓ CONSISTENT WITH SPEC (property-tested)";
    v.className = "consistent show";
  } else {
    v.textContent = "✗ FAILED — unresolved violations";
    v.className = "failed show";
  }
  $("play").disabled = false;
}

$("play").onclick = replay;
build();
replay();
</script>
</body>
</html>
"""


def render_dashboard(report: dict) -> str:
    title = (f"{report['old_spec']['name']} "
             f"v{report['old_spec']['version']} -> "
             f"v{report['new_spec']['version']}")
    return (TEMPLATE
            .replace("__TITLE__", title)
            .replace("__REPORT_JSON__", json.dumps(report)))


def write_dashboard(report_path: str | Path, out_path: str | Path) -> Path:
    report = json.loads(Path(report_path).read_text())
    out = Path(out_path)
    out.write_text(render_dashboard(report))
    return out
