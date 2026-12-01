"use strict";
/* Tiny hash-routed SPA driving the inventory API. Throwaway test scaffold —
   the real UI will be SvelteKit. Views: parts (+ vendor search/select, editing,
   enrichment, lots), categories, locations, intake, stocktake, live camera. */

const view = document.getElementById("view");
const status = document.getElementById("status");
const scanInput = document.getElementById("scan");

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const say = (message, bad = false) => {
  status.textContent = message;
  status.className = bad ? "error" : "";
};
const row = (cells) => `<tr>${cells.map((cell) => `<td>${cell}</td>`).join("")}</tr>`;
const optionTags = (entries, selected) => entries.map(([value, text]) =>
  `<option value="${esc(value)}"${String(value) === String(selected) ? " selected" : ""
  }>${esc(text)}</option>`).join("");

async function api(path, method = "GET", body) {
  const isForm = body instanceof FormData;
  const res = await fetch(path, {
    method,
    headers: body === undefined || isForm ? {} : { "Content-Type": "application/json" },
    body: body === undefined || isForm ? body : JSON.stringify(body),
  });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const error = new Error(typeof data?.detail === "string" ? data.detail : res.statusText);
    error.data = data;
    throw error;
  }
  return data;
}

/* ---------- omnibox: one scan input that resolves anything ---------- */

let intakeDraft = "";   // vendor label payload handed from the omnibox to the intake view

async function scanTarget({ label, part }, payload) {
  if (label?.table === "part_lot") return `#/parts/${(await api(`/lots/${label.id}`)).part_id}`;
  if (label?.table === "part") return `#/parts/${label.id}`;
  if (label?.table === "location") return `#/stocktake/${label.id}`;
  if (part) {
    /* A vendor label: check the stock first — a known part goes to its page
       (lots included), a new part goes to intake with the plan ready. */
    const plan = await api("/intake/preview", "POST", { payload });
    if (plan.part_id) return `#/parts/${plan.part_id}`;
    intakeDraft = payload;
    return "#/intake";
  }
  return null;
}

function goto(target) {
  if (target === null) say("not recognised", true);
  else if (location.hash === target) route();
  else location.hash = target;
}

document.getElementById("omnibox").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = scanInput.value;
  if (!payload.trim()) return;
  scanInput.value = "";
  try {
    goto(await scanTarget(await api("/scan/text", "POST", { payload }), payload));
  } catch (error) {
    say(error.message, true);
  }
});

/* Photo of a label: decode every code, follow the first one that means something. */
document.getElementById("camera").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  const form = new FormData();
  form.append("file", file, "label.png");
  try {
    const scans = await api("/scan/image", "POST", form);
    const found = scans.find((scan) => scan.label || scan.part);
    if (!found) {
      say(scans.length ? "codes found but none recognised" : "no codes in that photo", true);
      return;
    }
    goto(await scanTarget(found, found.code.payload));
  } catch (error) {
    say(error.message, true);
  }
});

/* ---------- shared widgets ---------- */

function treePaths(rows) {
  const byId = new Map(rows.map((r) => [r.id, r]));
  const paths = new Map();
  const walk = (row) => {
    if (!paths.has(row.id)) {
      const parent = row.parent_id && byId.get(row.parent_id);
      paths.set(row.id, parent ? `${walk(parent)}->${row.name}` : row.name);
    }
    return paths.get(row.id);
  };
  rows.forEach(walk);
  return paths;
}

async function fetchTree(table) {
  const rows = await api(`/${table}?limit=1000`);
  const paths = treePaths(rows);
  rows.sort((a, b) => paths.get(a.id).localeCompare(paths.get(b.id)));
  return { rows, paths };
}

const pathEntries = (tree) => tree.rows.map((r) => ({ value: r.id, label: tree.paths.get(r.id) }));
const pathIds = (tree) => new Map(pathEntries(tree).map((e) => [e.label, e.value]));

async function ensurePath(table, label) {
  return (await api(`/${table}/path`, "POST", { path: label })).id;
}

/* combo: a text input with a suggestion panel underneath; entries are {value, label}.
   Enter picks the first suggestion; with `create`, an unmatched text offers "+ create". */
function makeCombo(input, entries, { onPick, create = false } = {}) {
  const wrap = document.createElement("span");
  wrap.className = "combo";
  input.parentNode.insertBefore(wrap, input);
  wrap.append(input);
  const panel = document.createElement("span");
  panel.className = "combo-panel";
  panel.hidden = true;
  wrap.append(panel);
  input.autocomplete = "off";
  const choose = (entry) => {
    input.value = entry.label;
    panel.hidden = true;
    onPick?.(entry);
  };
  let firstChoice = null;   // Enter picks the top suggestion
  const render = () => {
    const q = input.value.trim().toLowerCase();
    const matches = entries.filter((e) => e.label.toLowerCase().includes(q)).slice(0, 12);
    panel.innerHTML = "";
    firstChoice = null;
    const add = (label, entry) => {
      const item = document.createElement("button");
      item.type = "button";
      item.textContent = label;
      const pick = (event) => {
        event?.preventDefault();   // don't let the input blur first — taps would miss (mobile)
        choose(entry);
      };
      item.addEventListener("pointerdown", pick);
      firstChoice ??= pick;
      panel.append(item);
    };
    for (const entry of matches) add(entry.label, entry);
    if (create && q && !matches.some((e) => e.label.toLowerCase() === q)) {
      add(`+ create "${input.value.trim()}"`, { value: null, label: input.value.trim(), create: true });
    }
    panel.hidden = panel.children.length === 0;
  };
  input.addEventListener("input", render);
  input.addEventListener("focus", render);
  input.addEventListener("blur", (event) => {
    // picking happens on pointerdown, before blur; anything else closes the panel
    if (!wrap.contains(event.relatedTarget)) panel.hidden = true;
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") panel.hidden = true;
    if (event.key === "Enter" && !panel.hidden && firstChoice) {
      event.preventDefault();
      firstChoice();
    }
  });
}

function wirePrintButtons(root) {
  root.querySelectorAll("[data-print]").forEach((button) =>
    button.addEventListener("click", async () => {
      try {
        await api(`/labels/${button.dataset.print}/print`, "POST");
        say(`printed ${button.dataset.print}`);
      } catch (error) {
        say(error.message, true);
      }
    }));
}

function wireLotQtyInputs(root, note) {
  root.querySelectorAll("input[data-lot]").forEach((input) =>
    input.addEventListener("change", async () => {
      try {
        await api(`/lots/${input.dataset.lot}`, "PATCH",
          { quantity: Number(input.value), reason: "adjust", note });
        say(`lot ${input.dataset.lot}: ${input.dataset.was} -> ${input.value}`);
        route();
      } catch (error) {
        say(error.message, true);
        route();
      }
    }));
}

/* Lot rows with a typed "where does it live" input; picking (or creating) a path
   writes the move movement at once. */
function wireLotHomeCombos(root, locationOptions) {
  root.querySelectorAll("input[data-homelot]").forEach((input) =>
    makeCombo(input, locationOptions, {
      create: true,
      onPick: async (entry) => {
        try {
          const locationId = entry.create
            ? await ensurePath("locations", entry.label)
            : (entry.value ?? null);
          await api(`/lots/${input.dataset.homelot}`, "PATCH", {
            location_id: locationId, reason: "move", note: "moved in the web UI",
          });
          say(`lot ${input.dataset.homelot} moved`);
          route();
        } catch (error) {
          say(error.message, true);
        }
      },
    }));
}

/* ---------- parts ---------- */

const LOT_TYPES = ["cut_tape", "reel", "tray", "tube", "bag", "boxed", "assembled_part", "other"];
let pendingOffer = null;   // vendor offer picked to prefill the new-part form

function prefillCreate(offer) {
  pendingOffer = offer;
  const form = document.getElementById("create");
  form.closest("details").open = true;
  form.elements.name.value = offer.mpn ?? "";
  form.elements.mpn.value = offer.mpn ?? "";
  form.elements.manufacturer.value = offer.manufacturer ?? "";
  form.elements.description.value = offer.description ?? "";
  document.getElementById("offer-note").textContent = `from ${offer.vendor}: ${offer.vendor_pn}`;
}

async function partsView() {
  view.innerHTML = `
    <form id="search"><input id="q" placeholder="search parts, locations, categories — or type an MPN" autocomplete="off"></form>
    <p><button id="vendor-search">search vendors for this MPN</button></p>
    <div id="offers"></div>
    <div id="also"></div>
    <details${pendingOffer ? " open" : ""}><summary>new part</summary>
      <form id="create" class="card">
        <input name="name" placeholder="name" required>
        <input name="mpn" placeholder="MPN">
        <input name="manufacturer" placeholder="manufacturer">
        <input name="description" placeholder="description">
        <input name="category" placeholder="category path, e.g. Resistors->Thick Film">
        <button>create part</button><span id="offer-note"></span>
      </form>
    </details>
    <table id="results"></table>`;
  const [categories, locations] = await Promise.all([
    fetchTree("categories"), fetchTree("locations")]);
  makeCombo(view.querySelector("#create [name=category]"), pathEntries(categories));
  const results = document.getElementById("results");   // captured: a late fetch may
  const also = document.getElementById("also");         // resolve after navigation away
  const linkList = (rows, base, paths) =>
    rows.map((r) => `<a href="#/${base}/${r.id}">${esc(paths.get(r.id))}</a>`).join(" · ");
  const show = (parts) => {
    results.innerHTML = parts.map((p) => row([
      `<a href="#/parts/${p.id}">${esc(p.name)}</a>`,
      esc(p.mpn), esc(p.manufacturer), esc(p.description),
    ])).join("") || row(["no parts"]);
  };
  const renderSearch = async () => {
    const q = document.getElementById("q").value.trim();
    show(await api(q ? `/parts?q=${encodeURIComponent(q)}` : "/parts"));
    if (!q) {
      also.innerHTML = "";
      return;
    }
    const needle = q.toLowerCase();
    const inTree = (tree) => tree.rows.filter((r) =>
      tree.paths.get(r.id).toLowerCase().includes(needle));
    const locs = inTree(locations);
    const cats = inTree(categories);
    also.innerHTML = [
      locs.length ? `<p>locations: ${linkList(locs, "stocktake", locations.paths)}</p>` : "",
      cats.length ? `<p>categories: ${linkList(cats, "categories", categories.paths)}</p>` : "",
    ].join("");
  };
  await renderSearch();
  document.getElementById("q").addEventListener("input", renderSearch);
  document.getElementById("vendor-search").addEventListener("click", async () => {
    const q = document.getElementById("q").value.trim();
    if (!q) return say("type an MPN or keyword first", true);
    const offersDiv = document.getElementById("offers");
    offersDiv.textContent = "searching vendors…";
    try {
      const offers = await api(`/vendors/search?q=${encodeURIComponent(q)}`);
      offersDiv.innerHTML = offers.length
        ? `<table>${offers.map((o, i) => row([
            esc(o.vendor), esc(o.vendor_pn), esc(o.mpn), esc(o.manufacturer),
            esc((o.description ?? "").slice(0, 60)), `<button data-offer="${i}">use</button>`,
          ])).join("")}</table>`
        : "no vendor results (are the API keys configured?)";
      offersDiv.querySelectorAll("[data-offer]").forEach((button) =>
        button.addEventListener("click", () => prefillCreate(offers[Number(button.dataset.offer)])));
    } catch (error) {
      offersDiv.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    }
  });
  if (pendingOffer) prefillCreate(pendingOffer);
  document.getElementById("create").addEventListener("submit", async (event) => {
    event.preventDefault();
    const entries = [...new FormData(event.target).entries()].filter(([, v]) => v.trim());
    try {
      const part = await api("/parts", "POST", Object.fromEntries(entries));
      if (pendingOffer) {
        try {
          await api("/vendor-parts", "POST", {
            part_id: part.id, vendor: pendingOffer.vendor,
            vendor_pn: pendingOffer.vendor_pn, url: pendingOffer.url,
          });
        } catch (error) {
          say(`part created, but the vendor link failed: ${error.message}`, true);
        }
        pendingOffer = null;
      }
      location.hash = `#/parts/${part.id}`;
    } catch (error) {
      say(error.message, true);
    }
  });
}

async function partView(id) {
  const [part, lots, vendorParts, categories, locations] = await Promise.all([
    api(`/parts/${id}`),
    api(`/lots?part_id=${id}`),
    api("/vendor-parts?limit=1000").then((all) => all.filter((v) => v.part_id === Number(id))),
    fetchTree("categories"),
    fetchTree("locations"),
  ]);
  const categoryOptions = pathEntries(categories);
  const categoryIds = pathIds(categories);
  const locationOptions = pathEntries(locations);
  const locationIds = pathIds(locations);
  const currentCategory = part.category_id ? categories.paths.get(part.category_id) : "";
  view.innerHTML = `
    <h1>${esc(part.name)}</h1>
    <p>${[part.mpn, part.manufacturer, part.description].filter(Boolean).map(esc).join(" · ")}</p>
    <p><button data-print="part/${part.id}">print part label</button>
    <button id="enrich">enrich from vendors</button></p>
    <details><summary>edit part</summary>
      <form id="edit" class="card">
        <label>name <input name="name" value="${esc(part.name)}" required></label>
        <label>MPN <input name="mpn" value="${esc(part.mpn)}"></label>
        <label>manufacturer <input name="manufacturer" value="${esc(part.manufacturer)}"></label>
        <label>description <input name="description" value="${esc(part.description)}"></label>
        <label>category <input name="category" value="${esc(currentCategory)}"
          placeholder="type to search, new paths are created"></label>
        <label><input name="no_enrich" type="checkbox" ${part.no_enrich ? "checked" : ""}>
          generic part — never enrich from vendors</label>
        <button>save changes</button>
      </form>
    </details>
    <h2>where to buy</h2>
    <table>${vendorParts.map((v) => row([
      esc(v.vendor), esc(v.vendor_pn), v.url ? `<a href="${esc(v.url)}">link</a>` : "",
    ])).join("") || row(["none — try enrich above"])}</table>
    <h2>stock</h2>
    <form id="addlot" class="card">
      <b>add a lot</b>
      <label>quantity <input name="quantity" type="number" min="0" required></label>
      <label>type <select name="lot_type">${optionTags(LOT_TYPES.map((t) => [t, t]), "bag")}</select></label>
      <label>location <input name="location" placeholder="type to search, new paths are created"></label>
      <button>add lot</button>
    </form>
    <table><tr><th>lot</th><th>qty</th><th>type</th><th>status</th><th>location</th><th></th></tr>
    ${lots.map((lot) => row([
      `#${lot.id}`,
      `<input type="number" min="0" value="${lot.quantity}" data-lot="${lot.id}" data-was="${lot.quantity}">`,
      esc(lot.lot_type), esc(lot.status),
      `<input data-homelot="${lot.id}" value="${esc(lot.location_id ? locations.paths.get(lot.location_id) : "")}" placeholder="—">`,
      `<button data-print="part_lot/${lot.id}">print</button>`,
    ])).join("") || row(["no stock"])}</table>`;
  wirePrintButtons(view);
  wireLotQtyInputs(view, "adjusted in the web UI");
  makeCombo(view.querySelector("#edit [name=category]"), categoryOptions, { create: true });
  makeCombo(view.querySelector("#addlot [name=location]"), locationOptions, { create: true });
  wireLotHomeCombos(view, locationOptions);
  document.getElementById("enrich").addEventListener("click", async () => {
    try {
      const { note } = await api(`/vendors/enrich/${id}`, "POST");
      say(note ?? "nothing to add");
      route();
    } catch (error) {
      say(error.message, true);
    }
  });
  document.getElementById("edit").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    const body = {};
    for (const key of ["name", "mpn", "manufacturer", "description"]) {
      const value = data.get(key).trim() || null;
      if (value !== part[key]) body[key] = value;
    }
    const typed = data.get("category").trim();
    if (typed !== currentCategory) {
      body.category_id = typed === "" ? null
        : (categoryIds.get(typed) ?? await ensurePath("categories", typed));
    }
    const noEnrich = data.get("no_enrich") === "on";
    if (noEnrich !== !!part.no_enrich) body.no_enrich = noEnrich;
    try {
      await api(`/parts/${id}`, "PATCH", body);
      say("part saved");
      route();
    } catch (error) {
      say(error.message, true);
    }
  });
  document.getElementById("addlot").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    const shelf = data.get("location").trim();
    try {
      await api("/lots", "POST", {
        part_id: Number(id), quantity: Number(data.get("quantity")),
        lot_type: data.get("lot_type"),
        location_id: shelf === "" ? undefined
          : (locationIds.get(shelf) ?? await ensurePath("locations", shelf)),
      });
      say("lot added");
      route();
    } catch (error) {
      say(error.message, true);
    }
  });
}

/* ---------- categories & locations ---------- */

function wirePathCreate(table) {
  document.getElementById("create").addEventListener("submit", async (event) => {
    event.preventDefault();
    const path = new FormData(event.target).get("path").trim();
    try {
      const leaf = await api(`/${table}/path`, "POST", { path });
      say(`${table.slice(0, -1)} ready: ${leaf.name}`);
      route();
    } catch (error) {
      say(error.message, true);
    }
  });
}

/* The per-node CRUD form: rename, re-parent (empty = top level), delete. Locations
   carry their slot fields in the same form via `extras`/`readExtras`. */
function manageCell(node, paths, extras = () => "") {
  return `
    <details><summary>manage</summary>
      <form class="card" data-node="${node.id}">
        <label>rename <input name="name" value="${esc(node.name)}" required></label>
        <label>move under <input name="parent"
          value="${esc(node.parent_id ? paths.get(node.parent_id) : "")}" placeholder="empty = top level"></label>
        ${extras(node)}
        <button>save</button>
        <button type="button" data-delete="${node.id}">delete</button>
      </form>
    </details>`;
}

function wireManage(table, tree, readExtras = null) {
  const ids = pathIds(tree);
  view.querySelectorAll("form[data-node]").forEach((form) => {
    makeCombo(form.elements.parent, pathEntries(tree));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const node = tree.rows.find((r) => r.id === Number(form.dataset.node));
      const body = {};
      const name = form.elements.name.value.trim();
      if (name !== node.name) body.name = name;
      const parent = form.elements.parent.value.trim();
      const currentParent = node.parent_id ? tree.paths.get(node.parent_id) : "";
      if (parent !== currentParent) {
        if (parent !== "" && !ids.has(parent)) return say(`no such ${table} path: ${parent}`, true);
        body.parent_id = parent === "" ? null : ids.get(parent);   // cycles rejected server-side
      }
      readExtras?.(form, body);
      try {
        await api(`/${table}/${node.id}`, "PATCH", body);
        say("saved");
        route();
      } catch (error) {
        say(error.message, true);
      }
    });
  });
  view.querySelectorAll("[data-delete]").forEach((button) =>
    button.addEventListener("click", async () => {
      if (!confirm(`delete ${table.slice(0, -1)} #${button.dataset.delete}?`)) return;
      try {
        await api(`/${table}/${button.dataset.delete}`, "DELETE");
        say("deleted");
        route();
      } catch (error) {
        say(`not deleted — still in use by parts, lots or child nodes? (${error.message})`, true);
      }
    }));
}

async function categoriesView() {
  const tree = await fetchTree("categories");
  const { rows, paths } = tree;
  view.innerHTML = `
    <h1>categories</h1>
    <form id="create" class="card">
      <input name="path" placeholder="new path, e.g. Resistors->Thin Film" required>
      <button>create / reuse path</button>
    </form>
    <table>${rows.map((c) => row([
      `<a href="#/categories/${c.id}">${esc(paths.get(c.id))}</a>`, manageCell(c, paths),
    ])).join("") || row(["no categories yet"])}</table>`;
  wirePathCreate("categories");
  wireManage("categories", tree);
}

async function categoryPartsView(id) {
  const [tree, parts] = await Promise.all([
    fetchTree("categories"), api(`/parts?category_id=${id}&limit=1000`)]);
  view.innerHTML = `
    <h1>${esc(tree.paths.get(Number(id)) ?? `category ${id}`)}</h1>
    <p><a href="#/categories">all categories</a> — includes child categories</p>
    <table><tr><th>part</th><th>MPN</th><th>manufacturer</th><th>category</th></tr>
    ${parts.map((p) => row([
      `<a href="#/parts/${p.id}">${esc(p.name)}</a>`, esc(p.mpn), esc(p.manufacturer),
      esc(p.category_id ? tree.paths.get(p.category_id) : ""),
    ])).join("") || row(["no parts in this category or its children"])}</table>`;
}

const SLOT_KINDS = ["standard", "reel", "pnp_feeder"];

const slotSummary = (l) => [
  l.slot_kind,
  l.tape_width_mm ? `≤${l.tape_width_mm}mm` : "",
  l.pnp_slot != null ? `pnp #${l.pnp_slot}` : "",
  l.accepts_cut_tape ? "+cut tape" : "",
  l.max_lots ? `max ${l.max_lots}` : "",
].filter(Boolean).join(" · ");

const slotFields = (l) => `
  <label>kind <select name="slot_kind">${optionTags(SLOT_KINDS.map((k) => [k, k]), l.slot_kind)}</select></label>
  <label>tape width mm <input name="tape_width_mm" type="number" min="1" value="${l.tape_width_mm ?? ""}"></label>
  <label>pnp slot <input name="pnp_slot" type="number" min="0" value="${l.pnp_slot ?? ""}"></label>
  <label><input name="accepts_cut_tape" type="checkbox"${l.accepts_cut_tape ? " checked" : ""}> accepts cut tape</label>
  <label>max lots <input name="max_lots" type="number" min="1" value="${l.max_lots ?? ""}"></label>`;

function readSlotFields(form, body) {
  const data = new FormData(form);
  const num = (key) => (data.get(key) === "" ? null : Number(data.get(key)));
  Object.assign(body, {
    slot_kind: data.get("slot_kind"), tape_width_mm: num("tape_width_mm"),
    pnp_slot: num("pnp_slot"), accepts_cut_tape: data.get("accepts_cut_tape") === "on",
    max_lots: num("max_lots"),
  });
}

async function locationsView() {
  const tree = await fetchTree("locations");
  const { rows, paths } = tree;
  view.innerHTML = `
    <h1>locations</h1>
    <form id="create" class="card">
      <input name="path" placeholder="new path, e.g. ARCHIVE->ARCHIVE_L0->B1" required>
      <button>create / reuse path</button>
    </form>
    <table><tr><th>path</th><th>slot</th><th></th></tr>
    ${rows.map((l) => row([
      esc(paths.get(l.id)), esc(slotSummary(l)),
      `<button data-print="location/${l.id}">print</button>${manageCell(l, paths, slotFields)}`,
    ])).join("") || row(["no locations yet"])}</table>`;
  wirePathCreate("locations");
  wirePrintButtons(view);
  wireManage("locations", tree, readSlotFields);
}

/* ---------- intake ---------- */

function planCard(p) {
  return `
    <div class="card">
      <b>${esc(p.scanned.vendor)} · ${esc(p.scanned.mpn)}</b>
      <span>match: ${esc(p.match)}${p.part_id ? ` (part #${p.part_id})` : " — a new part will be created"}</span>
      <span>quantity ${p.quantity ?? "?"} · ${esc(p.lot_type)}</span>
      ${p.duplicate_lot_ids.length ?
        `<span class="error">already received as lot(s) ${p.duplicate_lot_ids.join(", ")}</span>` : ""}
      ${p.other_part_ids.length ?
        `<span class="error">same MPN also on part(s) ${p.other_part_ids.join(", ")}</span>` : ""}
      <label>quantity <input type="number" min="0" id="qty" value="${p.quantity ?? ""}"></label>
      <label>category (new parts) <input id="cat" placeholder="type to search, new paths are created"></label>
      <label>shelf <input id="shelf" placeholder="type to search, new paths are created"></label>
      <label><input type="checkbox" id="print"> print lot label</label>
      <span><button id="receive">receive</button>
      <button id="again" hidden>receive anyway (duplicate)</button></span>
    </div>`;
}

async function intakeView() {
  const draft = intakeDraft;
  const [categories, locations] = await Promise.all([
    fetchTree("categories"), fetchTree("locations")]);
  view.innerHTML = `
    <form id="preview" class="card">
      <textarea name="payload" rows="4" placeholder="paste a scanned vendor label">${esc(draft)}</textarea>
      <button>preview</button>
    </form>
    <div id="plan"></div>`;
  intakeDraft = "";
  document.getElementById("preview").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = new FormData(event.target).get("payload");
    const plan = document.getElementById("plan");
    try {
      plan.innerHTML = planCard(await api("/intake/preview", "POST", { payload }));
    } catch (error) {
      plan.innerHTML = `<p class="error">${esc(error.message)}</p>`;
      return;
    }
    makeCombo(document.getElementById("cat"), pathEntries(categories), { create: true });
    makeCombo(document.getElementById("shelf"), pathEntries(locations), { create: true });
    const receive = (allowDuplicate) => async () => {
      const typed = document.getElementById("qty").value;
      const shelf = document.getElementById("shelf").value.trim();
      try {
        const result = await api("/intake", "POST", {
          payload,
          quantity: typed === "" ? undefined : Number(typed),
          category: document.getElementById("cat").value.trim() || undefined,
          location_id: shelf === "" ? undefined
            : (pathIds(locations).get(shelf) ?? await ensurePath("locations", shelf)),
          print_label: document.getElementById("print").checked,
          allow_duplicate: allowDuplicate,
        });
        if (result.print_error) say(result.print_error, true);
        else say(`received lot ${result.lot.id}${result.enrichment ? ` · ${result.enrichment}` : ""}`);
        location.hash = `#/parts/${result.lot.part_id}`;
      } catch (error) {
        say(error.message, true);
        if (error.data?.lot_ids) document.getElementById("again").hidden = false;
      }
    };
    document.getElementById("receive").addEventListener("click", receive(false));
    document.getElementById("again").addEventListener("click", receive(true));
  });
  if (draft) document.getElementById("preview").requestSubmit();   // scanned in: plan at once
}

/* ---------- stocktake & putaway ---------- */

async function partNamesFor(lots) {
  const names = new Map();
  for (const lot of lots) {
    if (!names.has(lot.part_id)) {
      names.set(lot.part_id, (await api(`/parts/${lot.part_id}`)).name);
    }
  }
  return names;
}

/* A working table of lots for reorg: qty editable (adjust), a "shelve at" combo
   per lot that writes the move at once, and a label print button. */
function lotTable(lots, partNames, locations, empty) {
  return `<table><tr><th>lot</th><th>part</th><th>qty</th><th>type</th><th>status</th>
    <th>location</th><th>shelve at</th><th></th></tr>
    ${lots.map((lot) => row([
      `#${lot.id}`, esc(partNames.get(lot.part_id)),
      `<input type="number" min="0" value="${lot.quantity}" data-lot="${lot.id}" data-was="${lot.quantity}">`,
      esc(lot.lot_type) + (lot.tape_width_mm ? ` ${lot.tape_width_mm}mm` : ""),
      esc(lot.status),
      lot.location_id ? esc(locations.paths.get(lot.location_id)) : "—",
      `<input data-homelot="${lot.id}" placeholder="—" value="">`,
      `<button data-print="part_lot/${lot.id}">print</button>`,
    ])).join("") || row([empty])}</table>`;
}

/* Lot finder: a scan (our L/P label or a vendor label), a bare lot number, or a
   part search string — all resolve to a list of lots. */
async function findLots(query) {
  const { label, part } = await api("/scan/text", "POST", { payload: query });
  if (label?.table === "part_lot") return [await api(`/lots/${label.id}`)];
  if (label?.table === "part") return api(`/lots?part_id=${label.id}&limit=1000`);
  if (part) {   // a vendor label: the lots of the part intake would match
    const plan = await api("/intake/preview", "POST", { payload: query });
    return plan.part_id ? api(`/lots?part_id=${plan.part_id}&limit=1000`) : [];
  }
  const found = new Map();
  if (/^\d+$/.test(query)) {
    try {
      const lot = await api(`/lots/${query}`);
      found.set(lot.id, lot);
    } catch { /* no such lot number — fall through to the part search */ }
  }
  for (const p of await api(`/parts?q=${encodeURIComponent(query)}&limit=1000`)) {
    for (const lot of await api(`/lots?part_id=${p.id}&limit=1000`)) found.set(lot.id, lot);
  }
  return [...found.values()];
}

function wireFindForm() {
  document.getElementById("find").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = document.getElementById("findq").value.trim();
    if (query) location.hash = `#/stocktake/find/${encodeURIComponent(query)}`;
  });
}

async function stocktakeView(id) {
  if (!id) {
    const [tree, unlocated] = await Promise.all([
      fetchTree("locations"), api("/lots?unlocated=true&limit=1000")]);
    view.innerHTML = `
      <h1>stocktake</h1>
      <form id="find"><input id="findq" autocomplete="off"
        placeholder="find lots — scan a label, type a lot # or a part"></form>
      <p><a href="#/stocktake/unlocated">unlocated lots (${unlocated.length})</a> — received but never shelved</p>
      <p>or pick a location to count:</p>
      <input id="pick" placeholder="type to filter locations">
      <ul>${tree.rows.map((l) =>
        `<li><a href="#/stocktake/${l.id}">${esc(tree.paths.get(l.id))}</a></li>`).join("")}</ul>`;
    wireFindForm();
    makeCombo(document.getElementById("pick"), pathEntries(tree), {
      onPick: (entry) => { location.hash = `#/stocktake/${entry.value}`; },
    });
    return;
  }
  if (id === "unlocated") {
    const [lots, locations] = await Promise.all([
      api("/lots?unlocated=true&limit=1000"), fetchTree("locations")]);
    const partNames = await partNamesFor(lots);
    view.innerHTML = `
      <h1>unlocated lots</h1>
      <p><a href="#/stocktake">all locations</a> — type or scan a shelf for each lot; picking one writes the move.</p>
      ${lotTable(lots, partNames, locations, "nothing waiting — everything is shelved")}`;
    wireLotQtyInputs(view, "stocktake unlocated");
    wireLotHomeCombos(view, pathEntries(locations));
    wirePrintButtons(view);
    return;
  }
  const [location, lots] = await Promise.all([
    api(`/locations/${id}`), api(`/lots?location_id=${id}`)]);
  const partNames = await partNamesFor(lots);
  view.innerHTML = `
    <h1>stocktake: ${esc(location.name)}</h1>
    <p>count each lot; changing a number writes an adjustment with a stocktake note.</p>
    <table><tr><th>lot</th><th>part</th><th>expected</th><th>counted</th></tr>
    ${lots.map((lot) => row([
      `#${lot.id}`, esc(partNames.get(lot.part_id)), lot.quantity,
      `<input type="number" min="0" value="${lot.quantity}" data-lot="${lot.id}" data-was="${lot.quantity}">`,
    ])).join("") || row(["empty — nothing expected here"])}</table>`;
  wireLotQtyInputs(view, `stocktake ${location.name}`);
}

/* Lot finder results: stays on its own hash so a move or count re-renders the
   same result list with the lot's new state. */
async function stocktakeFindView(query) {
  const [lots, locations] = await Promise.all([findLots(query), fetchTree("locations")]);
  const partNames = await partNamesFor(lots);
  view.innerHTML = `
    <h1>find lots</h1>
    <form id="find"><input id="findq" value="${esc(query)}" autocomplete="off"
      placeholder="scan a label, type a lot # or a part"></form>
    <p>${lots.length} lot(s) — edit a count or pick a shelf; both write at once.
    <a href="#/stocktake">all locations</a></p>
    ${lotTable(lots, partNames, locations, "no lots match")}`;
  wireFindForm();
  wireLotQtyInputs(view, `reorg: ${query}`);
  wireLotHomeCombos(view, pathEntries(locations));
  wirePrintButtons(view);
}

/* ---------- live camera: frame snapshots decoded by the server ---------- */

let stopLive = null;   // releases the camera and the snapshot loop when leaving the view

function showLiveHits(scans, uploadedWidth, known) {
  const video = document.getElementById("cam");
  const overlay = document.getElementById("overlay");
  const hits = document.getElementById("hits");
  if (!video || !overlay || !hits) return;
  overlay.width = video.clientWidth;
  overlay.height = video.clientHeight;
  const k = overlay.width / uploadedWidth;   // uploaded pixels -> CSS pixels
  const ctx = overlay.getContext("2d");
  ctx.clearRect(0, 0, overlay.width, overlay.height);
  for (const scan of scans) {
    known.set(scan.code.payload, scan);   // chips persist until tapped, even out of view
    ctx.strokeStyle = scan.label ? "#6cb6ff" : scan.part ? "#3fb950" : "#d29922";
    ctx.lineWidth = 2;
    ctx.beginPath();
    scan.code.box.forEach(([x, y], i) => (i ? ctx.lineTo(x * k, y * k) : ctx.moveTo(x * k, y * k)));
    ctx.closePath();
    ctx.stroke();
  }
  hits.innerHTML = "";
  for (const scan of known.values()) {
    const chip = document.createElement("button");
    const kind = scan.label ? "label" : scan.part ? "part" : "unknown";
    chip.className = `chip-${kind}`;
    chip.textContent = scan.label ? `${scan.label.table} #${scan.label.id}`
      : scan.part ? `${scan.part.vendor} ${scan.part.mpn ?? "?"}` : "?";
    chip.addEventListener("click", async () => {
      known.delete(scan.code.payload);
      try {
        goto(await scanTarget(scan, scan.code.payload));
      } catch (error) {
        say(error.message, true);
      }
    });
    hits.append(chip);
  }
}

async function liveView() {
  view.innerHTML = `
    <div id="camwrap"><video id="cam" autoplay playsinline muted></video><canvas id="overlay"></canvas></div>
    <div id="hits"></div>
    <p><button id="clear-hits">clear list</button> codes stay listed until you tap one —
    vendor labels go to the part (or intake when new), our labels to their record.</p>`;
  const video = document.getElementById("cam");
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
  } catch (error) {
    view.innerHTML = `<p class="error">camera unavailable: ${esc(error.message)}
      (browsers only allow cameras on localhost or https)</p>`;
    return;
  }
  video.srcObject = stream;
  const known = new Map();   // payload -> scan: everything detected this session
  document.getElementById("clear-hits").addEventListener("click", () => known.clear());
  const snap = document.createElement("canvas");
  let busy = false, stopped = false;
  const tick = async () => {
    if (stopped || busy || !video.videoWidth) return;
    busy = true;
    try {
      const scale = Math.min(1, 960 / video.videoWidth);
      snap.width = Math.round(video.videoWidth * scale);
      snap.height = Math.round(video.videoHeight * scale);
      snap.getContext("2d").drawImage(video, 0, 0, snap.width, snap.height);
      const blob = await new Promise((resolve) => snap.toBlob(resolve, "image/jpeg", 0.8));
      const form = new FormData();
      form.append("file", blob, "frame.jpg");
      showLiveHits(await api("/scan/image", "POST", form), snap.width, known);
    } catch {
      /* a transient decode or network failure: keep scanning */
    } finally {
      busy = false;
    }
  };
  const timer = setInterval(tick, 500);
  stopLive = () => {
    stopped = true;
    clearInterval(timer);
    stream.getTracks().forEach((track) => track.stop());
  };
}

/* ---------- router ---------- */

const routes = [
  [/^\/parts$/, partsView],
  [/^\/parts\/(\d+)$/, partView],
  [/^\/categories$/, categoriesView],
  [/^\/categories\/(\d+)$/, categoryPartsView],
  [/^\/locations$/, locationsView],
  [/^\/intake$/, intakeView],
  [/^\/stocktake\/find\/(.+)$/, (query) => stocktakeFindView(decodeURIComponent(query))],
  [/^\/stocktake(?:\/(\d+|unlocated))?$/, stocktakeView],
  [/^\/live$/, liveView],
];

async function route() {
  if (stopLive) {
    stopLive();
    stopLive = null;
  }
  const path = location.hash.slice(1) || "/parts";
  for (const [pattern, handler] of routes) {
    const match = pattern.exec(path);
    if (!match) continue;
    view.textContent = "…";
    try {
      await handler(...match.slice(1));
    } catch (error) {
      view.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    }
    return;
  }
  location.hash = "#/parts";
}

window.addEventListener("hashchange", () => {
  say("");   // messages belong to the view that made them; navigation clears them
  route();
});
route();
