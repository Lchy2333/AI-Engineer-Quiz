/* Keepstack single-page client. Vanilla JS, no build step. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = { token: localStorage.getItem("keepstack_token"), user: null,
  q: "", media: "", sort: "newest", collection: "", includeTags: new Set(), excludeTags: new Set(), page: 1 };

// ---------- API helper ----------
async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  if (opts.json) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) { logout(); throw new Error("unauthorised"); }
  if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

function toast(msg, kind = "ok") {
  const t = $("#toast"); t.textContent = msg; t.className = "toast " + kind;
  setTimeout(() => t.classList.add("hidden"), 2600);
}
const fmtBytes = (b) => { if (!b) return "0 B"; const u = ["B","KB","MB","GB","TB"]; const i = Math.floor(Math.log(b)/Math.log(1024)); return (b/Math.pow(1024,i)).toFixed(i?1:0)+" "+u[i]; };
const esc = (s) => (s ?? "").toString().replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

// ---------- auth ----------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    // Use POST because fetch defaults to GET, which cannot carry the JSON body.
    const r = await api("/api/auth/login", {
      method: "POST",
      json: { username: $("#login-user").value, password: $("#login-pass").value },
    });
    state.token = r.token; localStorage.setItem("keepstack_token", r.token);
    state.user = r.user; enterApp();
  } catch { $("#login-error").textContent = "Invalid credentials"; $("#login-error").classList.remove("hidden"); }
});
$("#btn-logout").addEventListener("click", logout);
function logout() { localStorage.removeItem("keepstack_token"); state.token = null; state.user = null;
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

function enterApp() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#user-label").textContent = `${state.user.username} (${state.user.role})`;
  const isAdmin = state.user.role === "admin";
  $$(".admin-only").forEach(el => el.classList.toggle("hidden", !isAdmin));
  loadFilterOptions();
  loadLibrary();
}

// ---------- navigation ----------
$$(".nav-item").forEach(btn => btn.addEventListener("click", () => {
  $$(".nav-item").forEach(b => b.classList.remove("active")); btn.classList.add("active");
  const view = btn.dataset.view;
  $$(".view").forEach(v => v.classList.add("hidden"));
  $("#view-" + (view === "library" ? "library" : view)).classList.remove("hidden");
  if (view === "library") { loadFilterOptions(); loadLibrary(); }
  if (view === "collections") loadCollections();
  if (view === "dashboard") loadDashboard();
  if (view === "users") loadUsers();
  if (view === "audit") loadAudit();
}));

// ---------- library / search ----------
let searchTimer;
let libraryRequest = 0;
const pageSizeSelect = $("#page-size");
const pageStatus = $("#page-status");
const previousPage = $("#previous-page");
const nextPage = $("#next-page");
const libraryRetry = $("#library-retry");
const exportCsv = $("#export-csv");
const collectionFilter = $("#filter-collection");
const mediaFilter = $("#filter-media");
const tagFilters = [
  { picker: $("#filter-include"), selected: state.includeTags, hint: "Must have all selected tags." },
  { picker: $("#filter-exclude"), selected: state.excludeTags, hint: "Exclude assets that have any selected tag." },
];

$("#search").addEventListener("input", (e) => {
  state.q = e.target.value;
  state.page = 1;
  libraryRequest++;
  clearTimeout(searchTimer);
  renderActiveFilters();
  showLibraryLoading();
  searchTimer = setTimeout(loadLibrary, 250);
});
$("#sort").addEventListener("change", (e) => { state.sort = e.target.value; loadLibraryFromStart(); });
collectionFilter.addEventListener("change", () => { state.collection = collectionFilter.value; loadLibraryFromStart(); });
mediaFilter.addEventListener("change", () => { state.media = mediaFilter.value; loadLibraryFromStart(); });
for (const { picker, selected } of tagFilters) {
  picker.addEventListener("change", ({ target }) => {
    if (target.checked) selected.add(target.value);
    else selected.delete(target.value);
    loadLibraryFromStart();
  });
}
document.addEventListener("click", ({ target }) => {
  for (const { picker } of tagFilters) {
    if (picker.open && !picker.contains(target)) picker.open = false;
  }
});
$("#clear-filters").addEventListener("click", () => {
  state.q = $("#search").value = "";
  state.media = state.collection = "";
  state.includeTags.clear();
  state.excludeTags.clear();
  loadLibraryFromStart();
});
previousPage.addEventListener("click", () => { state.page--; loadLibrary(); });
nextPage.addEventListener("click", () => { state.page++; loadLibrary(); });
pageSizeSelect.addEventListener("change", loadLibraryFromStart);
libraryRetry.addEventListener("click", loadLibrary);
exportCsv.addEventListener("click", downloadCsv);

async function loadFilterOptions() {
  try {
    const [{ collections }, { tags }] = await Promise.all([api("/api/collections"), api("/api/tags")]);
    collectionFilter.replaceChildren(new Option("All collections", ""),
      ...collections.map(({ id, name }) => new Option(name, id)));
    for (const { picker, hint } of tagFilters) {
      const help = document.createElement("p");
      help.textContent = tags.length ? hint : "No tags available.";
      const options = tags.map(({ name }) => {
        const option = document.createElement("label");
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = name;
        option.append(checkbox, document.createTextNode(name));
        return option;
      });
      $(".tag-options", picker).replaceChildren(help, ...options);
    }
    renderActiveFilters();
  } catch {
    if (state.token) toast("Could not load collections and tags.", "error");
  }
}

function renderActiveFilters() {
  collectionFilter.value = state.collection;
  mediaFilter.value = state.media;
  for (const { picker, selected } of tagFilters) {
    const summary = $(".tag-summary", picker);
    if (selected.size) {
      summary.replaceChildren(...Array.from(selected, (tag) => {
        const name = document.createElement("span");
        name.className = "tag-summary-name";
        name.textContent = tag;
        return name;
      }));
    } else {
      summary.textContent = "Choose tags";
    }
    for (const checkbox of $$("input", picker)) checkbox.checked = selected.has(checkbox.value);
  }
  const chips = $("#filter-chips");
  chips.replaceChildren();

  function addChip(label, remove) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip";
    button.textContent = label;
    button.setAttribute("aria-label", `Remove ${label}`);
    button.addEventListener("click", () => { remove(); loadLibraryFromStart(); });
    chips.append(button);
  }

  if (state.q.trim()) addChip(`Keyword: ${state.q.trim()}`, () => { state.q = $("#search").value = ""; });
  if (state.collection) {
    const name = collectionFilter.selectedOptions[0]?.text || state.collection;
    addChip(`Collection: ${name}`, () => { state.collection = ""; });
  }
  if (state.media) addChip(`Media type: ${state.media}`, () => { state.media = ""; });
  for (const tag of state.includeTags) addChip(`Include: ${tag}`, () => state.includeTags.delete(tag));
  for (const tag of state.excludeTags) addChip(`Exclude: ${tag}`, () => state.excludeTags.delete(tag));
  $("#active-filters").classList.toggle("hidden", !chips.childElementCount);
}

function loadLibraryFromStart() {
  state.page = 1;
  loadLibrary();
}

function showLibraryLoading() {
  previousPage.disabled = nextPage.disabled = true;
  pageStatus.textContent = "";
  libraryRetry.classList.add("hidden");
  $("#result-title").textContent = "Library";
  $("#grid").replaceChildren();
  $("#empty").textContent = "Loading assets…";
  $("#empty").classList.remove("hidden");
}

function assetQueryParams() {
  const p = new URLSearchParams({ q: state.q, sort: state.sort });
  if (state.media) p.set("media_type", state.media);
  if (state.collection) p.set("collection_id", state.collection);
  for (const tag of state.includeTags) p.append("include_tags", tag);
  for (const tag of state.excludeTags) p.append("exclude_tags", tag);
  return p;
}

async function downloadCsv() {
  exportCsv.disabled = true;
  try {
    const response = await api("/api/assets/export.csv?" + assetQueryParams());
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "assets.csv";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    toast("Could not download CSV. Try again.", "err");
  } finally {
    exportCsv.disabled = false;
  }
}

async function loadLibrary() {
  clearTimeout(searchTimer);
  const request = ++libraryRequest;
  renderActiveFilters();
  showLibraryLoading();
  const pageSize = Number(pageSizeSelect.value);
  const p = assetQueryParams();
  p.set("limit", pageSize);
  p.set("offset", (state.page - 1) * pageSize);
  try {
    const data = await api("/api/assets?" + p.toString());
    if (request !== libraryRequest) return;
    const pageCount = Math.max(1, Math.ceil(data.total / pageSize));
    if (state.page > pageCount) {
      state.page = pageCount;
      return loadLibrary();
    }
    mediaFilter.replaceChildren(new Option("All media types", ""),
      ...data.facets.media_types.map(({ value }) => new Option(value, value)));
    mediaFilter.value = state.media;
    renderGrid(data.items, data.total);
    pageStatus.textContent = data.total ? `Page ${state.page} of ${pageCount}` : "No pages";
    previousPage.disabled = state.page <= 1;
    nextPage.disabled = state.page >= pageCount;
  } catch {
    if (request !== libraryRequest || !state.token) return;
    $("#empty").textContent = "Could not load assets. Try again.";
    libraryRetry.classList.remove("hidden");
  }
}

function renderGrid(items, total) {
  const filtered = $("#filter-chips").childElementCount > 0;
  $("#result-title").textContent = filtered ? `Results (${total})` : `Library (${total})`;
  $("#empty").textContent = filtered ? "No assets match these filters." : "No assets yet. Click Upload to get started.";
  $("#empty").classList.toggle("hidden", items.length > 0);
  $("#grid").innerHTML = items.map(a => `
    <div class="card" data-uuid="${a.uuid}">
      <img class="thumb" loading="lazy" src="/api/assets/${a.uuid}/thumb" alt="${esc(a.alt_text || a.title)}">
      <div class="meta">
        <span class="title" title="${esc(a.title)}">${esc(a.title)}</span>
        <span class="sub"><span class="badge">${a.media_type}</span><span>${fmtBytes(a.size)}</span></span>
      </div>
    </div>`).join("");
  $$("#grid .card").forEach(c => c.addEventListener("click", () => openAsset(c.dataset.uuid)));
}

// ---------- asset detail drawer ----------
const drawer = $("#drawer");
$("#drawer-close").addEventListener("click", closeDrawer);
$(".drawer-backdrop").addEventListener("click", closeDrawer);
function closeDrawer() { drawer.classList.add("hidden"); document.body.classList.remove("modal-open"); }

async function openAsset(uuid) {
  drawer.classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("#drawer-body").innerHTML = '<p class="muted">Loading...</p>';
  const [d, meta, sim] = await Promise.all([
    api("/api/assets/" + uuid),
    api("/api/assets/" + uuid + "/metadata"),
    api("/api/assets/" + uuid + "/similar"),
  ]);
  const a = d.asset;
  const canEdit = ["admin","editor","contributor"].includes(state.user.role);
  const preview = a.media_type === "image"
    ? `<img class="detail-preview" src="/api/assets/${uuid}/preview" alt="${esc(a.alt_text||a.title)}">`
    : `<img class="detail-preview" src="/api/assets/${uuid}/thumb" alt="${esc(a.title)}">`;
  const dc = a.dublin_core || {};
  $("#drawer-body").innerHTML = `
    ${preview}
    <h2 class="detail-title">${esc(a.title)}</h2>
    <p class="muted">${a.media_type} &middot; ${a.ext?.toUpperCase()} &middot; ${fmtBytes(a.size)} ${a.width?`&middot; ${a.width}&times;${a.height}`:""}</p>
    <div class="btn-row">
      <a class="btn" href="/api/assets/${uuid}/file" download>Download</a>
      ${canEdit?`<button class="btn" id="d-share">Create share link</button>`:""}
      ${["admin","editor"].includes(state.user.role)?`<button class="btn btn-danger" id="d-delete">Delete</button>`:""}
    </div>

    ${canEdit ? `<div class="detail-section"><h4>Edit metadata</h4>
      <div class="edit-grid">
        <label>Title<input id="e-title" value="${esc(a.title)}"></label>
        <label>Description<textarea id="e-description" rows="2">${esc(a.description)}</textarea></label>
        <label>Alt text (accessibility)<input id="e-alt_text" value="${esc(a.alt_text)}"></label>
        <label>Creator<input id="e-dc_creator" value="${esc(a.dc_creator)}"></label>
        <label>Rights / license<input id="e-rights_statement" value="${esc(a.rights_statement)}"></label>
        <label>Retention until<input id="e-retention_until" type="date" value="${esc((a.retention_until||'').slice(0,10))}"></label>
      </div>
      <div class="btn-row"><button class="btn btn-primary" id="d-save">Save changes</button></div></div>` : ""}

    <div class="detail-section"><h4>Tags</h4>
      <div class="tag-row" id="tag-row">
        ${d.tags.map(t => `<span class="tag ${t.source==='ai'?'ai':''}">${esc(t.name)}${canEdit?`<span class="rm" data-tag="${esc(t.name)}">&times;</span>`:""}</span>`).join("")}
        ${canEdit?`<input class="tag-add" id="tag-add" placeholder="+ add tag">`:""}
      </div></div>

    ${sim.items.length?`<div class="detail-section"><h4>Similar assets</h4>
      <div class="similar-strip">${sim.items.slice(0,8).map(s=>`<img src="/api/assets/${s.uuid}/thumb" data-uuid="${s.uuid}" title="${esc(s.title)}">`).join("")}</div></div>`:""}

    <div class="detail-section"><h4>Dublin Core</h4>
      ${Object.entries(dc).filter(([,v])=>v).map(([k,v])=>`<div class="field-row"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join("")}
      <div class="btn-row"><a class="btn btn-ghost" href="/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai::${a.uuid}" target="_blank">View OAI-PMH XML</a></div>
    </div>

    ${Object.keys(meta.exif||{}).length||Object.keys(meta.iptc||{}).length?`<div class="detail-section"><h4>Embedded metadata (EXIF / IPTC)</h4>
      <div class="kv-scroll">${[...Object.entries(meta.iptc||{}),...Object.entries(meta.exif||{})].slice(0,40).map(([k,v])=>`<div class="field-row"><span class="k">${esc(k)}</span><span class="v">${esc(typeof v==='object'?JSON.stringify(v):v)}</span></div>`).join("")}</div></div>`:""}

    ${d.versions.length?`<div class="detail-section"><h4>Versions</h4>${d.versions.map(v=>`<div class="field-row"><span class="k">v${v.version_no}</span><span class="v">${esc(v.note||'')} &middot; ${fmtBytes(v.size)} &middot; ${(v.created_at||'').slice(0,10)}</span></div>`).join("")}</div>`:""}
  `;

  // wire detail actions
  $$("#drawer-body .similar-strip img").forEach(img => img.addEventListener("click", () => openAsset(img.dataset.uuid)));
  if (canEdit) {
    $("#d-save")?.addEventListener("click", async () => {
      const body = {};
      ["title","description","alt_text","dc_creator","rights_statement","retention_until"].forEach(f => { const el = $("#e-"+f); if (el) body[f] = el.value; });
      await api("/api/assets/"+uuid, { method: "PATCH", json: body });
      toast("Saved"); openAsset(uuid); loadLibrary();
    });
    $("#tag-add")?.addEventListener("keydown", async (e) => {
      if (e.key === "Enter" && e.target.value.trim()) {
        await api("/api/assets/"+uuid+"/tags", { method: "POST", json: { name: e.target.value.trim() } });
        openAsset(uuid); loadFilterOptions(); loadLibrary();
      }
    });
    $$("#tag-row .rm").forEach(rm => rm.addEventListener("click", async () => {
      const params = new URLSearchParams({ name: rm.dataset.tag });
      await api(`/api/assets/${uuid}/tags?${params}`, { method: "DELETE" });
      openAsset(uuid); loadLibrary();
    }));
    $("#d-share")?.addEventListener("click", async () => {
      const r = await api("/api/shares", { json: { target_type: "asset", target_id: a.id, permission: "download" } });
      await navigator.clipboard?.writeText(r.url).catch(()=>{});
      toast("Share link copied: " + r.url);
    });
  }
  $("#d-delete")?.addEventListener("click", async () => {
    if (!confirm("Delete this asset?")) return;
    await api("/api/assets/"+uuid, { method: "DELETE" });
    toast("Deleted"); closeDrawer(); loadLibrary();
  });
}

// ---------- upload ----------
const uploadModal = $("#upload-modal");
$("#btn-upload").addEventListener("click", () => { uploadModal.classList.remove("hidden"); document.body.classList.add("modal-open"); });
$("#upload-cancel").addEventListener("click", () => { uploadModal.classList.add("hidden"); document.body.classList.remove("modal-open"); loadLibrary(); });
$(".modal-backdrop").addEventListener("click", () => { uploadModal.classList.add("hidden"); document.body.classList.remove("modal-open"); });
const dz = $("#dropzone"), fileInput = $("#file-input");
dz.addEventListener("click", () => fileInput.click());
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("drag"); });
dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("drag"); uploadFiles(e.dataTransfer.files); });
fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

async function uploadFiles(files) {
  const list = $("#upload-list");
  for (const file of files) {
    const row = document.createElement("div");
    row.className = "upload-item"; row.innerHTML = `<span>${esc(file.name)}</span><span>uploading...</span>`;
    list.prepend(row);
    const fd = new FormData(); fd.append("files", file); fd.append("run_ai", $("#ai-toggle").checked);
    try {
      const r = await api("/api/assets", { method: "POST", body: fd });
      const created = r.created[0];
      row.classList.add(created.duplicate ? "dup" : "ok");
      row.lastChild.textContent = created.duplicate ? "duplicate (deduped)" : "done";
    } catch (err) { row.classList.add("err"); row.lastChild.textContent = "failed"; }
  }
  loadFilterOptions();
  loadLibrary();
}

// ---------- collections ----------
async function loadCollections() {
  const data = await api("/api/collections");
  $("#collection-list").innerHTML = data.collections.map(c =>
    `<div class="collection-card" data-id="${c.id}"><span class="n">${esc(c.name)}</span><span class="muted">${c.asset_count} assets</span><span class="muted">${esc(c.description||"")}</span></div>`).join("")
    || '<p class="muted">No collections yet.</p>';
  $$("#collection-list .collection-card").forEach(card => card.addEventListener("click", () => {
    state.collection = card.dataset.id;
    $$(".nav-item").forEach(b => b.classList.remove("active"));
    $('.nav-item[data-view="library"]').classList.add("active");
    $$(".view").forEach(v => v.classList.add("hidden")); $("#view-library").classList.remove("hidden");
    loadFilterOptions(); loadLibraryFromStart();
  }));
}
$("#btn-new-collection").addEventListener("click", async () => {
  const name = prompt("Collection name"); if (!name) return;
  await api("/api/collections", { method: "POST", json: { name } }); loadCollections();
});

// ---------- dashboard ----------
async function loadDashboard() {
  const s = await api("/api/stats");
  const cards = [
    ["Total assets", s.total_assets], ["Storage used", fmtBytes(s.total_bytes)],
    ["Saved by dedup", fmtBytes(s.dedup_saved_bytes)], ["Tags", s.tags], ["Collections", s.collections],
    ...Object.entries(s.by_type).map(([k,v]) => [k.charAt(0).toUpperCase()+k.slice(1), v]),
  ];
  $("#stat-cards").innerHTML = cards.map(([l,n]) => `<div class="stat-card"><div class="n">${n}</div><div class="l">${l}</div></div>`).join("");
}
$("#btn-fixity").addEventListener("click", async () => {
  $("#fixity-result").textContent = "Checking...";
  const r = await api("/api/admin/fixity", { method: "POST" });
  $("#fixity-result").textContent = r.ok ? `All ${r.checked} blobs verified. Integrity intact.` : `${r.failures.length} of ${r.checked} failed fixity.`;
});

// ---------- users ----------
async function loadUsers() {
  const data = await api("/api/users");
  $("#user-rows").innerHTML = data.users.map(u =>
    `<tr><td>${esc(u.username)}</td><td>${esc(u.email||"")}</td><td>${u.role}</td><td>${u.is_active?"Yes":"No"}</td><td>${(u.last_login||"").slice(0,16).replace("T"," ")}</td></tr>`).join("");
}
$("#btn-new-user").addEventListener("click", async () => {
  const username = prompt("Username"); if (!username) return;
  const password = prompt("Temporary password"); if (!password) return;
  const role = prompt("Role (admin/editor/contributor/viewer)", "contributor") || "viewer";
  await api("/api/users", { json: { username, password, role } }); loadUsers();
});

// ---------- audit ----------
async function loadAudit() {
  const data = await api("/api/audit");
  $("#audit-rows").innerHTML = data.entries.map(e =>
    `<tr><td>${(e.ts||"").slice(0,19).replace("T"," ")}</td><td>${esc(e.username||"-")}</td><td>${esc(e.action)}</td>
     <td>${esc(e.target_type||"")} ${esc((e.target_id||"").slice(0,8))}</td><td>${esc(e.detail||"")}</td><td>${esc(e.ip||"")}</td></tr>`).join("");
}

// ---------- boot ----------
(async function boot() {
  if (state.token) {
    try { state.user = await api("/api/auth/me"); enterApp(); return; } catch {}
  }
  $("#login").classList.remove("hidden");
})();
