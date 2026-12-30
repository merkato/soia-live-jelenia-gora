"use strict";
const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat("pl-PL");
const pf = new Intl.NumberFormat("pl-PL", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const signed = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + nf.format(Math.abs(n));

const LEGENDS = {
  coverage: [["#8fb8ee", "65–70 dB(A)"], ["#3987e5", "70–75 dB(A)"], ["#184f95", "75 dB(A) i więcej"], ["#c9a5ab", "poniżej 65 dB(A)"]],
  diff: [["#008300", "nowy zasięg"], ["#eb6834", "utracony zasięg"], ["#dadde2", "bez zmian, w zasięgu"], ["#a9afb8", "bez zmian, poza zasięgiem"]],
  redundancy: [["#fab219", "1 syrena"], ["#8fb8ee", "2 syreny"], ["#3987e5", "3 syreny"], ["#184f95", "4 i więcej"], ["#c9a5ab", "brak"]],
  v10: [["#8fb8ee", "65–70 dB(A)"], ["#3987e5", "70–75 dB(A)"], ["#184f95", "75 dB(A) i więcej"], ["#c9a5ab", "poniżej 65 dB(A)"]],
};
LEGENDS.v10bdot = LEGENDS.v10;
const SITE_NAMES = { school: "szkoła", kindergarten: "przedszkole", office: "biuro lub urząd", public: "budynek publiczny", civic: "budynek publiczny", fire_station: "remiza", city_hall: "ratusz", government: "urząd", sports_centre: "obiekt sportowy", transportation: "transport" };
const PLACE_HELP = {
  published: "Kandydaci z wydania krajowego 2026.05: tylko strefy powodziowe, zasięg według V10.",
  v13: "Ta sama metoda dla bieżącego scenariusza: strefy powodziowe, zasięg V10 z BDOT10k. Liczba osób to ludność luki, a nie policzony zasięg.",
  all: "Miejsca, które w modelu terenowym obejmą najwięcej osób spoza zasięgu. Pierwsze liczenie dla danej mocy trwa do minuty.",
};

let config, map, overlay, summary, layer = "coverage", adding = false, controller, toastTimer;
const ops = new Map();          // nr_ref -> operacja (jeden format z CSV i API)
const sirens = new Map(), proposals = new Map(), markers = new Map();

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `Błąd ${response.status}`;
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : "Niepoprawne dane: sprawdź moc, wysokość i położenie";
    } catch { /* odpowiedź bez JSON */ }
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return response;
}
const post = (path, body, extra = {}) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), ...extra });
const operations = () => [...ops.values()];
const edits = new Map();        // zmienione parametry wyłączonych syren, do przywrócenia

function setActive(ref, on) {
  const op = ops.get(ref);
  if (on && op?.operation === "disable") {
    if (edits.has(ref)) ops.set(ref, edits.get(ref));
    else ops.delete(ref);
    edits.delete(ref);
  } else if (!on && op?.operation !== "disable") {
    if (op) edits.set(ref, op);
    ops.set(ref, { operation: "disable", nr_ref: ref });
  }
}

function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 4500);
}

// -- przeliczanie ------------------------------------------------------------
async function refresh() {
  controller?.abort();
  const mine = (controller = new AbortController());
  keepDraft();
  drawAnalysis();
  drawMarkers();
  drawChanges();
  drawProposals();
  drawSirenList();
  try {
    const next = await (await post("/api/scenario", { operations: operations() }, { signal: mine.signal })).json();
    if (mine !== controller) return;
    summary = next;
    drawOverlay();
    drawStats();
    drawSirenList();
    for (const marker of markers.values()) if (marker.isPopupOpen()) marker.getPopup().update();
  } catch (error) {
    if (error.name !== "AbortError") toast(error.message);
  }
}

function drawOverlay() {
  const url = `/api/render/${summary.key}/${layer}.png`;
  const next = L.imageOverlay(url, config.bounds, { className: "coverage" });
  const previous = overlay;
  overlay = next.addTo(map);
  next.once("load", () => previous?.remove());
  next.once("error", () => { previous?.remove(); toast("Nie udało się pobrać warstwy"); });
  $("legend").innerHTML = LEGENDS[layer].map(([color, text]) => `<div><i style="background:${color}"></i>${text}</div>`).join("");
}

function drawStats() {
  const field = `ge${$("threshold").value}`;
  const [now, base] = [summary.population, summary.baseline];
  const share = (row) => (row.total ? (100 * row[field]) / row.total : 0);
  const change = now[0][field] - base[0][field];
  $("pct").textContent = `${pf.format(share(now[0]))}%`;
  $("delta").textContent = change ? `${signed(change)} os.` : "";
  $("delta").className = `delta ${change > 0 ? "up" : "down"}`;
  $("people").textContent = `${nf.format(now[0][field])} z ${nf.format(now[0].total)} mieszkańców, poza zasięgiem ${nf.format(now[0].total - now[0][field])}`;
  $("v10").textContent = `Model krajowy V10 dla tych samych danych o ludności: ${pf.format(share(config.v10_population[0]))}%${summary.v10_bdot ? `, V10 z BDOT10k dla tego scenariusza: ${pf.format(share(summary.v10_bdot))}%` : ""}`;
  const line = (row, d, tag = "td") => `<tr><${tag}>${esc(row.nazwa)}</${tag}><td>${pf.format(share(row))}%</td><td class="${d > 0 ? "up" : d < 0 ? "down" : ""}">${d ? signed(d) : "0"}</td></tr>`;
  const rows = now.slice(1).map((row, i) => ({ row, d: row[field] - base[i + 1][field] }));
  const sum = (list, value) => list.reduce((total, item) => total + value(item), 0);
  $("gminy").innerHTML = config.powiaty.map((powiat) => {
    const own = config.powiaty.length > 1 ? rows.filter(({ row }) => row.teryt.startsWith(powiat.teryt)) : rows;
    const lines = own.map(({ row, d }) => line(row, d)).join("");
    // Suma powiatu ma sens tylko w zestawie kilku powiatów; miasto na prawach powiatu to jedna gmina.
    if (config.powiaty.length === 1 || own.length < 2) return lines;
    const total = { nazwa: `Powiat ${powiat.nazwa}`, total: sum(own, (o) => o.row.total), [field]: sum(own, (o) => o.row[field]) };
    return line(total, sum(own, (o) => o.d), "th") + lines;
  }).join("");
}

// -- syreny na mapie ----------------------------------------------------------
function current(ref) {
  const op = ops.get(ref);
  if (op?.operation === "add") return op;
  const siren = sirens.get(ref);
  if (op?.operation !== "update") return siren;
  return { ...siren, ...Object.fromEntries(Object.entries(op).filter(([, v]) => v != null && v !== "")) };
}

function drawMarkers() {
  const wanted = new Map();
  for (const ref of sirens.keys()) {
    const state = { disable: "off", update: "edited" }[ops.get(ref)?.operation] ?? "";
    wanted.set(ref, `${state}${sirens.get(ref).in_powiat ? "" : " outside"}`);
  }
  for (const op of ops.values()) if (op.operation === "add") wanted.set(op.nr_ref, "added");
  if ($("show-proposals").checked) for (const ref of proposals.keys()) if (!wanted.has(ref)) wanted.set(ref, "proposal");
  for (const [ref, marker] of markers) if (!wanted.has(ref)) { marker.remove(); markers.delete(ref); }
  for (const [ref, state] of wanted) {
    const item = state === "proposal" ? proposals.get(ref) : current(ref);
    const size = 8 + Math.min(item.moc_w, 1200) / 150;
    const look = `${state}|${size}`;
    let marker = markers.get(ref);
    if (!marker) {
      marker = L.marker([item.lat, item.lon], { draggable: state === "added", title: ref, keyboard: true });
      marker.bindPopup(() => popup(ref), { autoPanPaddingTopLeft: [10, 70] });
      marker.on("dragend", () => {
        const { lat, lng } = marker.getLatLng();
        ops.set(ref, { ...ops.get(ref), lat: +lat.toFixed(6), lon: +lng.toFixed(6) });
        refresh();
      });
      markers.set(ref, marker.addTo(map));
    }
    if (marker.look !== look) {
      marker.look = look;
      marker.setIcon(L.divIcon({ className: `siren ${state}`, iconSize: [size, size] }));
      if (marker.dragging) state === "added" ? marker.dragging.enable() : marker.dragging.disable();
    }
    marker.setLatLng([item.lat, item.lon]);
  }
}

// Ewidencja dzieli syreny na analogowe i cyfrowe; tutaj pokazujemy, czym wytwarzają dźwięk.
const SIREN_KINDS = { analogowa: "mechaniczna", cyfrowa: "elektroniczna" };
const sirenKind = (item) => SIREN_KINDS[item.rodzaj_syreny] ?? item.rodzaj_syreny ?? "";

function popup(ref) {
  const box = document.createElement("div");
  box.className = "popup";
  const op = ops.get(ref);
  if (proposals.has(ref) && !op) {
    const item = proposals.get(ref);
    box.innerHTML = `<h3>Propozycja ${esc(ref)}</h3><p>${esc([item.gmina, siteName(item), `${nf.format(item.moc_w)} W`].filter(Boolean).join(", "))}</p>
      <p class="muted">${proposalNote(item)}</p>
      <div class="buttons"><button class="primary">Włącz do scenariusza</button></div>`;
    box.querySelector("button").onclick = () => {
      enableProposal(item);
      map.closePopup();
      refresh();
    };
    return box;
  }
  const item = current(ref);
  const off = op?.operation === "disable";
  const added = op?.operation === "add";
  const only = summary?.only_covered_by[ref];
  const power = [300, 600, 900, 1200].find((w) => item.moc_w <= w + 150) ?? 1200;
  box.innerHTML = `<h3>${esc(ref)}</h3>
    ${item.gmina ? `<p>${esc(item.gmina)}</p>` : ""}
    ${sirenKind(item) ? `<p>Rodzaj: <b>${esc(sirenKind(item))}</b>${SIREN_KINDS[item.rodzaj_syreny] ? ` <span class="muted">(w ewidencji: ${esc(item.rodzaj_syreny)})</span>` : ""}</p>` : ""}
    ${added ? "" : `<p>Właściciel: <b>${esc(item.wlasciciel || "brak danych")}</b></p>`}
    ${off ? "<p><b>Wyłączona w tym scenariuszu.</b></p>" : `<p>${only ? `Tylko ta syrena obejmuje <b>${nf.format(only)}</b> osób.` : "Jej zasięg pokrywają też inne syreny."}</p>
    <div class="row"><label>Moc <select>${[300, 600, 900, 1200].map((w) => `<option value="${w}"${w === power ? " selected" : ""}>${w} W</option>`).join("")}</select></label>
    <label>Wys. <input type="number" min="3" max="30" step="0.5" value="${esc(item.wysokosc_nad_terenem_m)}"> m</label></div>`}
    <div class="buttons"></div>`;
  const buttons = box.querySelector(".buttons");
  const button = (text, action) => {
    const node = document.createElement("button");
    node.textContent = text;
    node.onclick = () => { action(); map.closePopup(); refresh(); };
    buttons.append(node);
  };
  if (off) button("Włącz ponownie", () => setActive(ref, true));
  else {
    const [select, input] = [box.querySelector("select"), box.querySelector("input")];
    const edit = () => {
      if (!input.checkValidity()) return toast("Wysokość musi mieścić się w zakresie 3–30 m");
      const values = { moc_w: +select.value, wysokosc_nad_terenem_m: +input.value };
      if (+select.value === power) values.moc_w = item.moc_w;
      const before = op?.lat != null ? { lat: op.lat, lon: op.lon } : {};
      ops.set(ref, added ? { ...op, ...values } : { operation: "update", nr_ref: ref, ...before, ...values });
      refresh();
    };
    select.onchange = edit;
    input.onchange = edit;
    if (added) button("Usuń", () => ops.delete(ref));
    else {
      button("Wyłącz", () => setActive(ref, false));
      if (op) button("Przywróć", () => ops.delete(ref));
    }
  }
  return box;
}

// -- propozycje miejsc ------------------------------------------------------------
let placeMode = "published";    // tryb propozycji pokazanych na mapie
const siteName = (item) => (item.place ? SITE_NAMES[item.place] ?? item.place : "");
const people = (item) => nf.format(Math.round(item.new_population));
const proposalNote = (item) => placeMode === "all"
  ? `Po uwzględnieniu wcześniejszych propozycji z listy obejmie ${people(item)} osób spoza zasięgu.`
  : `Luka w strefie powodziowej: ${people(item)} osób poza zasięgiem według V10. Zasięg tej syreny nie był liczony.`;

function enableProposal(item) {
  const reason = { published: "propozycja z analizy krajowej V13", v13: "propozycja metodą V13 na BDOT10k", all: "dobór dla wszystkich mieszkańców" }[placeMode];
  ops.set(item.nr_ref, { operation: "add", nr_ref: item.nr_ref, lat: item.lat, lon: item.lon, moc_w: item.moc_w, wysokosc_nad_terenem_m: item.wysokosc_nad_terenem_m, rodzaj_syreny: "cyfrowa", reason });
}

function showProposals(list, mode) {
  placeMode = mode;
  // Marker starej propozycji mógłby zostać z nieaktualnym położeniem.
  for (const ref of proposals.keys()) if (!ops.has(ref)) { markers.get(ref)?.remove(); markers.delete(ref); }
  proposals.clear();
  for (const item of list) proposals.set(item.nr_ref, item);
  drawMarkers();
  drawProposals();
}

function drawProposals() {
  const list = $("place-list");
  list.replaceChildren();
  for (const item of proposals.values()) {
    const li = document.createElement("li");
    li.innerHTML = `<button class="link" title="Pokaż na mapie">${esc(item.gmina)}${item.place ? `, ${esc(siteName(item))}` : ""}<small>${nf.format(item.moc_w)} W, ${placeMode === "all" ? "+" : "luka "}${people(item)} os.</small></button>`;
    li.firstChild.onclick = () => {
      map.setView([item.lat, item.lon], Math.max(map.getZoom(), 13));
      if (!$("show-proposals").checked) { $("show-proposals").checked = true; drawMarkers(); }
      markers.get(item.nr_ref)?.openPopup();
    };
    const toggle = document.createElement("button");
    toggle.className = "link";
    toggle.textContent = ops.has(item.nr_ref) ? "Usuń" : "Włącz";
    toggle.onclick = () => { ops.has(item.nr_ref) ? ops.delete(item.nr_ref) : enableProposal(item); refresh(); };
    li.append(toggle);
    list.append(li);
  }
  $("place-all").hidden = ![...proposals.keys()].some((ref) => !ops.has(ref));
}

function changeMode() {
  const mode = $("place-mode").value;
  $("place-help").textContent = PLACE_HELP[mode];
  $("place-options").hidden = $("place").hidden = mode === "published";
  $("place-power-label").hidden = $("place-masts-label").hidden = mode !== "all";
  showProposals(mode === "published" ? config.proposals : [], mode);
}

async function findPlaces() {
  if (!$("place-count").checkValidity()) return toast("Liczba miejsc musi mieścić się w zakresie 1–30");
  const mode = $("place-mode").value;
  $("place").disabled = $("place-mode").disabled = true;
  $("place").textContent = "Liczę…";
  try {
    const found = await (await post("/api/placement", { mode, operations: operations(), moc_w: +$("place-power").value, count: +$("place-count").value, masts: $("place-masts").checked })).json();
    showProposals(found.proposals, mode);
    $("place-help").textContent = mode === "all"
      ? `Sprawdzono ${nf.format(found.available)} miejsc. Poza zasięgiem jest ${nf.format(found.uncovered)} osób, propozycje obejmą ${nf.format(Math.round(found.proposals.reduce((sum, p) => sum + p.new_population, 0)))} z nich.`
      : `Luk w strefach powodziowych: ${nf.format(found.available)}, mieszka w nich ${nf.format(found.uncovered)} osób. Pokazano najwyżej ocenione.`;
    if (!found.proposals.length) toast("Nie znaleziono miejsc, które coś poprawią");
  } catch (error) { toast(error.message); }
  $("place").disabled = $("place-mode").disabled = false;
  $("place").textContent = "Wyznacz miejsca";
}

function drawChanges() {
  const list = $("changes");
  list.replaceChildren();
  for (const op of ops.values()) {
    const li = document.createElement("li");
    const item = current(op.nr_ref);
    const text = { add: "dodana", disable: "wyłączona", update: "zmieniona" }[op.operation];
    li.innerHTML = `<span>${esc(op.nr_ref)}<small>${text}${op.operation === "disable" ? "" : `, ${nf.format(item.moc_w)} W, ${nf.format(item.wysokosc_nad_terenem_m)} m`}</small></span>`;
    li.firstChild.style.cursor = "pointer";
    li.firstChild.onclick = () => map.setView([item.lat, item.lon], Math.max(map.getZoom(), 13));
    const undo = document.createElement("button");
    undo.className = "link";
    undo.textContent = "Cofnij";
    undo.onclick = () => { ops.delete(op.nr_ref); refresh(); };
    li.append(undo);
    list.append(li);
  }
  $("change-count").textContent = ops.size ? `(${ops.size})` : "";
  $("no-changes").hidden = ops.size > 0;
  $("reset").hidden = !ops.size;
  $("export").disabled = !ops.size;
}

// -- lista z włącznikami --------------------------------------------------------
const siteGroups = new Map();   // nazwa grupy -> { box, summary, rows }

function buildSirenList() {
  const groups = new Map();
  const gminy = new Set(config.v10_population.slice(1).map((row) => row.nazwa));
  for (const siren of sirens.values()) {
    // Współrzędne w powiecie, ale gmina z ewidencji spoza niego: prawdopodobny błąd danych.
    const name = !siren.in_powiat ? "Sąsiednie powiaty" : gminy.has(siren.gmina) ? siren.gmina : `Do sprawdzenia: w ewidencji ${siren.gmina}`;
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(siren.nr_ref);
  }
  const names = [...groups.keys()].sort((a, b) => (a === "Sąsiednie powiaty") - (b === "Sąsiednie powiaty") || a.localeCompare(b, "pl"));
  for (const name of names) {
    const details = document.createElement("details");
    details.innerHTML = `<summary><input type="checkbox" aria-label="Wszystkie syreny: ${esc(name)}">${esc(name)}<span></span></summary>`;
    const all = details.querySelector("input");
    all.onclick = (event) => event.stopPropagation();
    all.onchange = () => { for (const ref of groups.get(name)) setActive(ref, all.checked); refresh(); };
    const rows = new Map();
    for (const ref of groups.get(name)) {
      const row = document.createElement("div");
      row.className = "siren-row";
      row.innerHTML = `<input type="checkbox" aria-label="Syrena ${esc(ref)}"><button title="Pokaż na mapie">${esc(ref.replace(/^SOiA-/, ""))}<small>${esc([sirenKind(sirens.get(ref)), sirens.get(ref).wlasciciel].filter(Boolean).join(", "))}</small></button><small class="reach"></small>`;
      row.querySelector("input").onchange = (event) => { setActive(ref, event.target.checked); refresh(); };
      row.querySelector("button").onclick = () => {
        const item = current(ref);
        map.setView([item.lat, item.lon], Math.max(map.getZoom(), 13));
        markers.get(ref).openPopup();
      };
      rows.set(ref, row);
      details.append(row);
    }
    siteGroups.set(name, { details, all, count: details.querySelector("summary span"), rows });
    $("siren-list").append(details);
  }
}

function drawSirenList() {
  for (const { all, count, rows } of siteGroups.values()) {
    let active = 0;
    for (const [ref, row] of rows) {
      const on = ops.get(ref)?.operation !== "disable";
      active += on;
      row.querySelector("input").checked = on;
      const only = on ? summary?.only_covered_by[ref] : 0;
      row.querySelector(".reach").textContent = `${nf.format(current(ref).moc_w)} W${only ? `, wyłącznie ${nf.format(only)} os.` : ""}`;
    }
    all.checked = active === rows.size;
    all.indeterminate = active > 0 && active < rows.size;
    count.textContent = `${active} z ${rows.size}`;
  }
}

function filterSirens() {
  const text = $("siren-filter").value.trim().toLocaleLowerCase("pl");
  for (const [name, { details, rows }] of siteGroups) {
    const whole = name.toLocaleLowerCase("pl").includes(text);
    let shown = 0;
    for (const [ref, row] of rows) {
      const siren = sirens.get(ref);
      const words = [ref, sirenKind(siren), siren.wlasciciel ?? ""].join(" ").toLocaleLowerCase("pl");
      row.hidden = !(whole || words.includes(text));
      shown += !row.hidden;
    }
    details.hidden = !shown;
    if (text) details.open = !whole || shown < 12;
  }
}

// -- dodawanie i odczyt punktu ---------------------------------------------------
function setAdding(on) {
  adding = on;
  $("add").setAttribute("aria-pressed", on);
  $("add").textContent = on ? "Kliknij mapę (Esc przerywa)" : "Wskaż miejsce na mapie";
  $("map").classList.toggle("adding", on);
}

async function mapClick({ latlng }) {
  const place = { lat: +latlng.lat.toFixed(6), lon: +latlng.lng.toFixed(6) };
  if (adding) {
    if (!$("new-height").checkValidity()) return toast("Wysokość musi mieścić się w zakresie 3–30 m");
    let n = 1;
    while (ops.has(`LOKALNA-${String(n).padStart(3, "0")}`)) n += 1;
    const ref = `LOKALNA-${String(n).padStart(3, "0")}`;
    const op = { operation: "add", nr_ref: ref, ...place, moc_w: +$("new-power").value, wysokosc_nad_terenem_m: +$("new-height").value, rodzaj_syreny: "cyfrowa", reason: "planowana lokalizacja" };
    setAdding(false);
    try {
      await post("/api/point", { ...place, operations: [] });
      ops.set(ref, op);
      refresh();
    } catch (error) { toast(error.message); }
    return;
  }
  try {
    const found = await (await post("/api/point", { ...place, operations: operations() })).json();
    const rows = found.sirens.map((s) => `<tr><td>${esc(s.nr_ref)}</td><td>${pf.format(s.db)} dB</td><td>${pf.format(s.distance_m / 1000)} km</td></tr>`).join("");
    L.popup({ minWidth: 250 }).setLatLng(latlng).setContent(`<div class="popup"><h3>${esc(found.gmina.nazwa)}, ${nf.format(found.elevation_m)} m n.p.m.</h3>
      ${rows ? `<table>${rows}</table>` : "<p>Żadna syrena nie przekracza tu 52 dB(A).</p>"}
      <p class="muted">Model V10: ${found.v10_class ? `≥ ${found.v10_class} dB(A)` : "poza zasięgiem"}</p></div>`).openOn(map);
  } catch (error) { toast(error.message); }
}

// -- pliki i linki ---------------------------------------------------------------
function loadOperations(list) {
  ops.clear();
  edits.clear();
  // Po aktualizacji danych syrena z zapisu może zniknąć z ewidencji, a dodana już w niej być.
  const skipped = list.filter((op) => (op.operation === "add") === sirens.has(op.nr_ref));
  for (const op of list) if (!skipped.includes(op)) ops.set(op.nr_ref, op);
  // Marker dodanej syreny może zmienić rolę lub położenie, więc rysujemy od nowa.
  for (const marker of markers.values()) marker.remove();
  markers.clear();
  refresh();
  if (skipped.length) toast(`Pominięto zmiany niezgodne z aktualną ewidencją: ${skipped.map((op) => op.nr_ref).join(", ")}`);
  return !skipped.length;
}

// -- zapisane analizy --------------------------------------------------------------
// Zapis jest w bazie na serwerze, a szkic bieżącej pracy w przeglądarce.
let analysis = null;            // otwarta analiza: { id, name, saved: operacje z chwili zapisu }
let analyses = [];
const DRAFT = "soia-draft";
const dirty = () => JSON.stringify(operations()) !== (analysis?.saved ?? "[]");
const mayDiscard = () => !dirty() || confirm("Bieżące zmiany nie są zapisane i przepadną. Kontynuować?");
const hashId = () => location.hash.match(/^#s=([\w-]+)$/)?.[1];

function setAnalysis(next) {
  analysis = next;
  history.replaceState(null, "", next ? `#s=${next.id}` : location.pathname);
}

function keepDraft() {
  const text = JSON.stringify({ operations: operations(), analysis });
  // Karta ma własny szkic; wspólny przydaje się po zamknięciu przeglądarki.
  for (const storage of [sessionStorage, localStorage]) {
    try { storage.setItem(DRAFT, text); } catch { /* brak miejsca lub blokada */ }
  }
}

function readDraft() {
  for (const storage of [sessionStorage, localStorage]) {
    try {
      const draft = JSON.parse(storage.getItem(DRAFT));
      if (Array.isArray(draft?.operations)) return draft;
    } catch { /* uszkodzony zapis */ }
  }
  try { return { operations: JSON.parse(sessionStorage.getItem("soia-ops")) ?? [], analysis: null }; }
  catch { return { operations: [], analysis: null }; }
}

function drawAnalysis() {
  const changed = dirty();
  $("analysis").textContent = analysis
    ? `Otwarta analiza: ${analysis.name}${changed ? " (niezapisane zmiany)" : ""}`
    : changed ? "Zmiany nie są jeszcze zapisane jako analiza." : "Wprowadź zmiany i zapisz je pod własną nazwą.";
  $("save").disabled = !changed;
  $("save-as").hidden = !analysis;
  $("new-analysis").hidden = !analysis && !ops.size;
  const list = $("analyses");
  list.replaceChildren();
  for (const item of analyses) {
    const li = document.createElement("li");
    if (item.id === analysis?.id) li.className = "current";
    const when = new Date(item.created).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" });
    li.innerHTML = `<button class="link" title="Otwórz">${esc(item.name)}<small>${esc(when)}, liczba zmian: ${nf.format(item.changes)}</small></button><button class="link">Kopiuj link</button><button class="link">Usuń</button>`;
    const [open, copy, remove] = li.children;
    open.onclick = () => openSaved(item.id);
    copy.onclick = () => copyLink(item.id);
    remove.onclick = () => removeAnalysis(item);
    list.append(li);
  }
  $("no-analyses").hidden = analyses.length > 0;
}

async function loadAnalyses() {
  try { analyses = (await (await api("/api/scenarios")).json()).scenarios; }
  catch (error) { toast(error.message); }
  drawAnalysis();
}

async function copyLink(id) {
  const link = `${location.origin}/#s=${id}`;
  try { await navigator.clipboard.writeText(link); toast("Link jest w schowku."); }
  catch { prompt("Skopiuj link:", link); }
}

async function save(asNew) {
  const target = asNew ? null : analysis;
  const name = target ? target.name : prompt("Nazwa analizy", `Wariant ${analyses.length + 1}`)?.trim();
  if (!name) return;
  const list = operations();
  try {
    const body = JSON.stringify({ name, operations: list });
    const { id } = await (await api(target ? `/api/scenarios/${target.id}` : "/api/scenarios",
      { method: target ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body })).json();
    setAnalysis({ id, name, saved: JSON.stringify(list) });
    toast(`Zapisano: ${name}`);
  } catch (error) {
    if (target && error.status === 404) {
      setAnalysis(null);
      toast("Tę analizę usunięto. Zapisz zmiany jako nową.");
    } else toast(error.message);
  }
  keepDraft();
  await loadAnalyses();
}

async function removeAnalysis(item) {
  if (!confirm(`Usunąć analizę „${item.name}”? Tego nie można cofnąć.`)) return;
  try {
    await api(`/api/scenarios/${item.id}`, { method: "DELETE" });
    toast(`Usunięto: ${item.name}`);
  } catch (error) { if (error.status !== 404) return toast(error.message); }
  // Zmiany z usuniętej analizy zostają na mapie jako niezapisane.
  if (analysis?.id === item.id) setAnalysis(null);
  keepDraft();
  await loadAnalyses();
}

function newAnalysis() {
  if (!mayDiscard()) return;
  setAnalysis(null);
  loadOperations([]);
}

function download(blob, name) {
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function exportCsv() {
  try {
    download(await (await post("/api/export", { operations: operations() })).blob(), `zmiany_syren_${config.teryt}.csv`);
  } catch (error) { toast(error.message); }
}

async function makeReport() {
  if (!$("place-count").checkValidity()) return toast("Liczba miejsc musi mieścić się w zakresie 1–30");
  const button = $("report"), text = button.textContent;
  button.disabled = true;
  button.textContent = "Przygotowuję raport, do minuty…";
  try {
    const name = analysis ? `${analysis.name}${dirty() ? " (z niezapisanymi zmianami)" : ""}` : "";
    const pdf = await (await post("/api/report", { operations: operations(), name, threshold: +$("threshold").value, moc_w: +$("place-power").value, count: +$("place-count").value, masts: $("place-masts").checked })).blob();
    download(pdf, `raport_syren_${config.teryt}_${new Date().toLocaleDateString("sv")}.pdf`);
    toast("Raport jest w pobranych plikach.");
  } catch (error) { toast(error.message); }
  button.disabled = false;
  button.textContent = text;
}

async function importCsv(event) {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  try {
    const { operations: list } = await (await api("/api/import", { method: "POST", headers: { "Content-Type": "text/csv" }, body: file })).json();
    if (!mayDiscard()) return;
    setAnalysis(null);
    if (loadOperations(list)) toast(`Wczytano zmiany: ${list.length}`);
  } catch (error) { toast(error.message); }
}

async function openSaved(id) {
  if (!mayDiscard()) {
    setAnalysis(analysis);
    return;
  }
  try {
    const saved = await (await api(`/api/scenarios/${id}`)).json();
    setAnalysis({ id, name: saved.name, saved: JSON.stringify(saved.operations) });
    if (loadOperations(saved.operations)) toast(`Otwarto: ${saved.name}`);
  } catch (error) {
    if (error.status === 404 && analysis?.id === id) analysis = null;
    setAnalysis(analysis);
    keepDraft();
    drawAnalysis();
    toast(error.status === 404 ? "Tej analizy nie ma już na serwerze." : error.message);
  }
}

async function start() {
  config = await (await api("/api/config")).json();
  document.title = `SOIA live: ${config.obszar}`;
  $("title").textContent = `Zasięg syren: ${config.obszar}`;
  $("subtitle").textContent = `TERYT ${config.powiaty.map((p) => p.teryt).join(", ")}, siatka ${nf.format(config.cell_m)} m, teren: ${config.terrain}`;
  $("sources").innerHTML = config.sources.map((text) => `<li>${esc(text)}</li>`).join("");
  for (const siren of config.sirens) sirens.set(siren.nr_ref, siren);

  buildSirenList();
  $("siren-filter").oninput = filterSirens;

  map = L.map("map", { zoomControl: true, preferCanvas: true });
  const geoportal = (service, name) => L.tileLayer.wms(`https://mapy.geoportal.gov.pl/wss/service/${service}`, { layers: name, format: "image/jpeg", version: "1.1.1", maxZoom: 19, attribution: "© GUGiK, geoportal.gov.pl" });
  const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© autorzy OpenStreetMap" }).addTo(map);
  L.control.layers({ "OpenStreetMap": osm, "Ortofotomapa": geoportal("PZGIK/ORTO/WMS/StandardResolution", "Raster") }, null, { position: "bottomleft" }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);
  const border = L.geoJSON(config.boundary, { interactive: false, style: (f) => ({ color: "#17202b", weight: f.properties.level === "powiat" ? 2.5 : 1, opacity: f.properties.level === "powiat" ? 0.9 : 0.45, fill: false }) }).addTo(map);
  map.fitBounds(border.getBounds(), { padding: [10, 10] });
  map.on("click", mapClick);

  document.querySelectorAll("#layers button").forEach((node) => {
    node.onclick = () => {
      layer = node.dataset.layer;
      document.querySelectorAll("#layers button").forEach((other) => other.setAttribute("aria-pressed", other === node));
      if (summary) drawOverlay();
    };
  });
  document.querySelector('[data-layer="v10bdot"]').hidden = !config.placement;
  for (const option of $("place-mode").options) option.disabled = option.value !== "published" && !config.placement;
  $("place-mode").onchange = changeMode;
  $("place").onclick = findPlaces;
  $("place-all").onclick = () => { for (const item of proposals.values()) if (!ops.has(item.nr_ref)) enableProposal(item); refresh(); };
  changeMode();
  $("threshold").onchange = drawStats;
  $("add").onclick = () => setAdding(!adding);
  $("show-proposals").onchange = drawMarkers;
  $("reset").onclick = () => { ops.clear(); edits.clear(); refresh(); };
  $("save").onclick = () => save(false);
  $("save-as").onclick = () => save(true);
  $("new-analysis").onclick = newAnalysis;
  $("export").onclick = exportCsv;
  $("report").onclick = makeReport;
  $("import").onclick = () => $("file").click();
  $("file").onchange = importCsv;
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") setAdding(false); });
  window.addEventListener("hashchange", () => { const id = hashId(); if (id && id !== analysis?.id) openSaved(id); });
  const draft = readDraft(), linked = hashId();
  analysis = draft.analysis;
  loadOperations(draft.operations);
  const id = linked ?? analysis?.id;
  // Niezapisane poprawki otwartej analizy mają pierwszeństwo przed wersją z serwera.
  if (id && !(id === analysis?.id && dirty())) await openSaved(id);
  else setAnalysis(analysis);
  await loadAnalyses();
}
start().catch((error) => { $("subtitle").textContent = `Nie udało się uruchomić: ${error.message}`; });
