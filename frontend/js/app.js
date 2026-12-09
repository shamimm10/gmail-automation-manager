// Gmail Automation Manager — vanilla JS dashboard (no build step).
// All data comes from /api/*; demo rows are labelled DEMO and can be cleared.
const PAGES = ["Overview","Gmail Accounts","Import Accounts","Automation Queue","Automation Rules","Inbox Manager","Compose & Send","Bulk Send","Account Health","Security Audit","Daily Reports","Costs & Quota","Team & Access","Activity Logs","Settings"];
let page = "Overview";
const nav = document.getElementById("nav");
PAGES.forEach(p => { const b = document.createElement("button"); b.textContent = p; b.onclick = () => { page = p; render(); }; nav.appendChild(b); });
function role() { return document.getElementById("role").value; }
async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "X-Role": role(), "X-Actor": role(), ...(opts.headers || {}) } });
  const t = await r.text();
  try { return { ok: r.ok, status: r.status, data: JSON.parse(t) }; } catch { return { ok: r.ok, status: r.status, data: t }; }
}
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
async function render() {
  [...nav.children].forEach((b, i) => b.classList.toggle("active", PAGES[i] === page));
  const m = document.getElementById("main");
  if (page === "Overview") {
    const { data } = await api("/api/overview");
    m.innerHTML = `<h1>Overview</h1>
    <div class="cards">
      <div class="card"><div class="n">${data.total_accounts}</div><div class="l">Total accounts</div></div>
      <div class="card"><div class="n">${data.connected}</div><div class="l">Connected</div></div>
      <div class="card"><div class="n">${data.needs_authorization}</div><div class="l">Needs authorization</div></div>
      <div class="card"><div class="n">${data.failed}</div><div class="l">Failed</div></div>
      <div class="card"><div class="n">${data.completed_tasks}</div><div class="l">Completed tasks</div></div>
    </div>
    <div class="panel"><b>24/7 worker</b><p class="muted">Persistent jobs: ${JSON.stringify(data.persistent_jobs)} — the cloud worker runs when you are offline. Start it with <code>docker compose up</code> or <code>python -m worker.worker</code> on your server. See README § 24/7.</p>
    <p class="muted">Latest run: ${data.latest_run ? esc(data.latest_run.status) + " #" + data.latest_run.id : "none yet"}</p></div>
    <div class="panel"><b>What this is not</b><p class="muted">No passwords are stored. Gmail work needs each owner's Google OAuth consent. Unauthorised accounts honestly show “authorization_required”, never fake success.</p></div>`;
  } else if (page === "Gmail Accounts") {
    const { data } = await api("/api/accounts");
    m.innerHTML = `<h1>Gmail Accounts</h1>${data.some(a => a.is_demo) ? '<div class="demo">DEMO data — sample accounts only. <button class="btn ghost" onclick="clearDemo()">Clear demo data</button></div>' : ""}
    <div class="panel"><table><tr><th>Email</th><th>Label</th><th>Status</th><th>Demo</th></tr>${data.map(a => `<tr><td>${esc(a.email)}</td><td>${esc(a.label)}</td><td><span class="badge ${esc(a.auth_status)}">${esc(a.auth_status)}</span></td><td>${a.is_demo ? "DEMO" : ""}</td></tr>`).join("")}</table></div>`;
  } else if (page === "Import Accounts") {
    m.innerHTML = `<h1>Import Accounts</h1><div class="panel"><p class="muted">CSV columns: email, label, auth_status, notes. No password column — files with one are rejected. <a href="/api/accounts" style="color:#4f8cff">Example CSV is in db/seed_demo.csv</a></p>
    <input type="file" id="csv" accept=".csv"><button class="btn" onclick="uploadCsv()">Import CSV</button><pre id="impOut"></pre></div>
    <div class="panel"><h3>Manual entry</h3><input id="em" placeholder="name@gmail.com"> <input id="lb" placeholder="Label / client"> <button class="btn" onclick="addAccount()">Add account</button><pre id="addOut"></pre></div>`;
  } else if (page === "Automation Queue") {
    const { data } = await api("/api/queue/status");
    m.innerHTML = `<h1>Automation Queue</h1><div class="panel"><button class="btn" onclick="startQueue()">Start Queue</button> <button class="btn ghost" onclick="queueAction('pause')">Pause</button> <button class="btn ghost" onclick="queueAction('resume')">Resume</button> <button class="btn ghost" onclick="queueAction('stop')">Stop</button> <pre id="qOut">${esc(JSON.stringify(data, null, 2))}</pre></div>
    <div class="panel"><h3>Schedules (DB-persisted)</h3><div id="sched"></div></div>`;
    const s = await api("/api/schedules"); document.getElementById("sched").innerHTML = `<table><tr><th>Name</th><th>Task</th><th>Interval</th><th>Time</th><th>Enabled</th></tr>${s.data.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(x.task)}</td><td>${x.interval_minutes ?? "—"}</td><td>${x.time_of_day ?? "—"}</td><td>${x.enabled}</td></tr>`).join("")}</table><p class="muted">Edit schedules via API: POST /api/schedules, POST /api/schedules/{id}/toggle</p>`;
  } else if (page === "Automation Rules") {
    const { data } = await api("/api/gmail/rules");
    m.innerHTML = `<h1>Automation Rules</h1><div class="panel"><p class="muted">Rules never delete mail. Important mail is never archived by a rule.</p><table><tr><th>Name</th><th>Type</th><th>Sender / subject</th><th>Target label</th><th>Enabled</th></tr>${data.map(r => `<tr><td>${esc(r.name)}</td><td>${esc(r.rule_type)}</td><td>${esc(r.sender || r.subject_contains || "")}</td><td>${esc(r.target_label || "")}</td><td>${r.enabled}</td></tr>`).join("")}</table></div>
    <div class="panel"><h3>Add rule</h3><input id="rn" placeholder="Name"> <select id="rt"><option value="sender_to_label">sender_to_label</option><option value="subject_filter">subject_filter</option><option value="newsletter_archive">newsletter_archive</option></select> <input id="rs" placeholder="Sender"> <input id="rl" placeholder="Target label"> <button class="btn" onclick="addRule()">Add</button></div>`;
  } else if (page === "Inbox Manager") {
    m.innerHTML = `<h1>Inbox Manager</h1><div class="panel"><p class="muted">Needs an authorized account (OAuth). Without a token the API returns 401 authorization_required — never fake mail.</p><input id="aid" placeholder="Account ID" type="number"> <input id="q" placeholder="Search query"> <button class="btn" onclick="searchInbox()">Search</button><pre id="inOut"></pre></div>`;
  } else if (page === "Compose & Send") {
    m.innerHTML = `<h1>Compose &amp; Send</h1><div class="panel"><p class="muted">Send from an OAuth-authorized account only. Attachments: PDF, TXT, DOC/DOCX, XLS/XLSX, CSV, PPT/PPTX, JPG/PNG, ZIP — max 25 MB total. Preview first, then confirm.</p>
    <input id="said" placeholder="Sender account ID" type="number"> <input id="sto" placeholder="To (comma-separated)" style="width:300px"><br><br>
    <input id="scc" placeholder="CC"> <input id="sbcc" placeholder="BCC"><br><br>
    <input id="ssub" placeholder="Subject" style="width:400px"><br><br>
    <textarea id="sbody" rows="6" cols="60" placeholder="Plain-text body — or attach a PDF / .txt file"></textarea><br><br>
    <div id="drop" style="border:1px dashed #4f8cff;padding:14px;border-radius:8px">Drag &amp; drop files here, or <input type="file" id="sfiles" multiple></div><pre id="attOut"></pre>
    <button class="btn ghost" onclick="previewSend()">Preview</button> <button class="btn" onclick="doSend(false)">Send Now</button> <button class="btn ghost" onclick="doSend(true)">Save Draft</button> <button class="btn ghost" onclick="sendTest()">Send Test Email</button><pre id="sendOut"></pre></div>`;
  } else if (page === "Bulk Send") {
    m.innerHTML = `<h1>Bulk Send — 100–200 per campaign</h1><div class="demo">⚠️ Only send to people who opted in. Unsolicited bulk mail risks spam flags and account suspension. Campaigns pause automatically on bounces.</div>
    <div class="panel"><p class="muted">Throttled: ≤10/min, ≤200/day per sender by default (Gmail personal ~500/day, Workspace ~2,000/day). Max 200 recipients per campaign.</p>
    <input id="bid" placeholder="Sender account ID" type="number"> <input id="bname" placeholder="Campaign name"> <input id="bsub" placeholder="Subject"><br><br>
    <textarea id="bbody" rows="4" cols="60" placeholder="Body (plain text)"></textarea><br><br>
    <textarea id="bcsv" rows="5" cols="60" placeholder="Recipients CSV — header: email,name"></textarea><br>
    <label><input type="checkbox" id="bconsent"> Recipients opted in — I confirm consent</label><br><br>
    <button class="btn" onclick="createBulk()">Create campaign (awaiting approval)</button><pre id="bulkOut"></pre></div>
    <div class="panel"><h3>Campaigns</h3><div id="bulkList"></div></div>`;
    const b = await api("/api/send/bulk"); document.getElementById("bulkList").innerHTML = `<table><tr><th>ID</th><th>Name</th><th>Status</th><th>Sent</th><th>Failed</th><th>Total</th></tr>${b.data.map(c => `<tr><td>${c.id}</td><td>${esc(c.name)}</td><td>${esc(c.status)}</td><td>${c.sent}</td><td>${c.failed}</td><td>${c.total}</td></tr>`).join("")}</table>`;
  } else if (page === "Account Health") {
    const { data } = await api("/api/admin/health/accounts");
    m.innerHTML = `<h1>Account Health</h1><div class="panel"><table><tr><th>Email</th><th>Status</th><th>Last sync</th><th>Last error</th><th>Pending</th><th>Completed</th></tr>${data.map(a => `<tr><td>${esc(a.email)}</td><td><span class="badge ${esc(a.auth_status)}">${esc(a.auth_status)}</span></td><td>${esc(a.last_successful_sync || "—")}</td><td>${esc(a.last_error || "—")}</td><td>${a.pending_tasks}</td><td>${a.completed_tasks}</td></tr>`).join("")}</table></div>`;
  } else if (page === "Costs & Quota") {
    const c = await api("/api/admin/costs"); const q = await api("/api/admin/quota");
    m.innerHTML = `<h1>Costs &amp; Quota</h1><div class="panel"><p class="muted">${esc(c.data.recommendation)}</p><table><tr><th>Host</th><th>Cost</th><th>Caveat</th></tr>${c.data.options.map(o => `<tr><td>${esc(o.host)}</td><td>${esc(String(o.cost))}</td><td>${esc(o.caveat)}</td></tr>`).join("")}</table></div>
    <div class="panel"><h3>Gmail quota today</h3><pre>${esc(JSON.stringify(q.data, null, 2))}</pre></div>`;
  } else if (page === "Security Audit") {
    m.innerHTML = `<h1>Security Audit</h1><div class="panel"><p class="muted">Checklist items the Gmail API cannot verify are “manual_review”, never “verified”. Password change is owner-action only via Google's official page.</p><input id="sid" placeholder="Account ID" type="number"> <button class="btn" onclick="loadChecklist()">Load checklist</button> <button class="btn ghost" onclick="pwChange()">Password-change steps</button><pre id="secOut"></pre></div>`;
  } else if (page === "Daily Reports") {
    const { data } = await api("/api/reports");
    m.innerHTML = `<h1>Daily Reports</h1><div class="panel"><button class="btn" onclick="genReport()">Generate today's report</button> <pre id="repOut"></pre><table><tr><th>Date</th><th>Total</th><th>Connected</th><th>Failed</th><th>Auth req.</th><th>Completed</th><th>Completion %</th></tr>${data.map(r => `<tr><td>${r.report_date}</td><td>${r.total_accounts}</td><td>${r.connected}</td><td>${r.failed}</td><td>${r.authorization_required}</td><td>${r.completed_tasks}</td><td>${Math.round(r.queue_completion_rate * 100)}%</td></tr>`).join("")}</table></div>`;
  } else if (page === "Team & Access") {
    const { data } = await api("/api/team");
    m.innerHTML = `<h1>Team &amp; Access</h1><div class="panel"><p class="muted">Roles: owner (full), admin, operator, viewer (read-only). Role is a stub header in this prototype — real auth is a Phase 6 item.</p><table><tr><th>Name</th><th>Email</th><th>Role</th></tr>${data.map(t => `<tr><td>${esc(t.name)}</td><td>${esc(t.email)}</td><td>${esc(t.role)}</td></tr>`).join("")}</table></div>`;
  } else if (page === "Activity Logs") {
    const { data } = await api("/api/activity");
    m.innerHTML = `<h1>Activity Logs</h1><div class="panel"><table><tr><th>When</th><th>Actor</th><th>Action</th><th>Account</th></tr>${data.map(a => `<tr><td>${esc(a.created_at)}</td><td>${esc(a.actor)} (${esc(a.role)})</td><td>${esc(a.action)}</td><td>${esc(a.account_email || "")}</td></tr>`).join("")}</table></div>`;
  } else {
    m.innerHTML = `<h1>Settings</h1><div class="panel"><p class="muted">Worker health: <span id="wh">…</span></p><p class="muted">OAuth: configure GOOGLE_CLIENT_ID / SECRET in .env — see docs/GOOGLE_OAUTH_SETUP.md. Encryption key: ENCRYPTION_KEY in .env, never in code.</p></div>`;
    const h = await api("/api/health/worker"); document.getElementById("wh").textContent = JSON.stringify(h.data);
  }
}
async function clearDemo() { const r = await api("/api/accounts/clear-demo", { method: "POST" }); alert(JSON.stringify(r.data)); render(); }
async function uploadCsv() { const f = document.getElementById("csv").files[0]; if (!f) return; const fd = new FormData(); fd.append("file", f); const r = await fetch("/api/accounts/import", { method: "POST", headers: { "X-Role": role() }, body: fd }); document.getElementById("impOut").textContent = await r.text(); }
async function addAccount() { const r = await api("/api/accounts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: document.getElementById("em").value, label: document.getElementById("lb").value }) }); document.getElementById("addOut").textContent = JSON.stringify(r.data); }
async function startQueue() { const r = await api("/api/queue/start", { method: "POST" }); document.getElementById("qOut").textContent = JSON.stringify(r.data, null, 2); }
async function queueAction(a) { const id = prompt("Run ID:"); if (!id) return; const r = await api(`/api/queue/${id}/${a}`, { method: "POST" }); document.getElementById("qOut").textContent = JSON.stringify(r.data, null, 2); }
async function addRule() { const r = await api("/api/gmail/rules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: document.getElementById("rn").value, rule_type: document.getElementById("rt").value, sender: document.getElementById("rs").value, target_label: document.getElementById("rl").value }) }); alert(JSON.stringify(r.data)); render(); }
async function searchInbox() { const r = await api(`/api/gmail/${document.getElementById("aid").value}/search?q=${encodeURIComponent(document.getElementById("q").value)}`); document.getElementById("inOut").textContent = JSON.stringify(r.data, null, 2); }
async function loadChecklist() { const r = await api(`/api/security/checklist/${document.getElementById("sid").value}`); document.getElementById("secOut").textContent = JSON.stringify(r.data, null, 2); }
async function pwChange() { const r = await api(`/api/security/password-change/${document.getElementById("sid").value}`); document.getElementById("secOut").textContent = JSON.stringify(r.data, null, 2); }
async function genReport() { const r = await api("/api/reports/generate", { method: "POST" }); document.getElementById("repOut").textContent = JSON.stringify(r.data, null, 2); }
async function previewSend() { const r = await api("/api/send/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: +document.getElementById("said").value, to: document.getElementById("sto").value.split(","), subject: document.getElementById("ssub").value, body: document.getElementById("sbody").value }) }); document.getElementById("sendOut").textContent = JSON.stringify(r.data, null, 2); }
async function doSend(draft) { const url = draft ? "/api/send/draft" : "/api/send/send"; const r = await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: +document.getElementById("said").value, to: document.getElementById("sto").value.split(","), cc: document.getElementById("scc").value.split(",").filter(Boolean), bcc: document.getElementById("sbcc").value.split(",").filter(Boolean), subject: document.getElementById("ssub").value, body: document.getElementById("sbody").value, confirm: !draft }) }); document.getElementById("sendOut").textContent = JSON.stringify(r.data, null, 2); }
async function sendTest() { const r = await api("/api/send/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: +document.getElementById("said").value, subject: document.getElementById("ssub").value || "Test email", body: document.getElementById("sbody").value || "Test" }) }); document.getElementById("sendOut").textContent = JSON.stringify(r.data, null, 2); }
async function createBulk() { const r = await api("/api/send/bulk", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: +document.getElementById("bid").value, name: document.getElementById("bname").value, subject: document.getElementById("bsub").value, body: document.getElementById("bbody").value, recipients_csv: document.getElementById("bcsv").value, consent_confirmed: document.getElementById("bconsent").checked }) }); document.getElementById("bulkOut").textContent = JSON.stringify(r.data, null, 2); }
document.getElementById("role").onchange = render;
render();
