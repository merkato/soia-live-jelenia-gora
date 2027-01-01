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
LEGENDS.voice = LEGENDS.v10;
LEGENDS.audible = [["#3987e5", "słychać: tło + 15 dB lub więcej"], ["#fab219", "≥ 65 dB(A), ale za cicho wobec tła"], ["#c9a5ab", "poza zasięgiem"]];
const SITE_NAMES = { school: "szkoła", kindergarten: "przedszkole", office: "biuro lub urząd", public: "budynek publiczny", civic: "budynek publiczny", fire_station: "remiza", city_hall: "ratusz", government: "urząd", sports_centre: "obiekt sportowy", transportation: "transport" };
const PLACE_HELP = {
  published: "Kandydaci z wydania krajowego 2026.05: tylko strefy powodziowe, zasięg według V10.",
  v13: "Ta sama metoda dla bieżącego scenariusza: strefy powodziowe, zasięg V10 z BDOT10k. Liczba osób to ludność luki, a nie policzony zasięg.",
  all: "Miejsca, które w modelu terenowym obejmą najwięcej osób spoza zasięgu. Pierwsze liczenie dla danej mocy trwa do minuty.",
  plan: "Najlepsze miejsca dla podanej liczby syren. Liczą się mieszkańcy wskazanego terenu, którzy są dziś poza zasięgiem 65 dB(A).",
};

let config, area, base, map, overlay, summary, layer = "coverage", adding = false, controller, toastTimer;
const ops = new Map();          // nr_ref -> operacja (jeden format z CSV i API)
const sirens = new Map(), proposals = new Map(), markers = new Map();

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `Błąd ${response.status}`;
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : "Niepoprawne dane: sprawdź wpisane wartości i położenie";
    } catch { /* odpowiedź bez JSON */ }
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return response;
}
const post = (path, body, extra = {}) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), ...extra });
const operations = () => [...ops.values()];
let background = null;          // własne poziomy hałasu tła; null = domyślne
const edits = new Map();        // zmienione parametry wyłączonych syren, do przywrócenia

const isOff = (op) => op?.operation === "disable" || (op?.operation === "add" && op.active === false);

function setActive(ref, on) {
  const op = ops.get(ref);
  if (op?.operation === "add") {
    ops.set(ref, { ...op, active: on });
    return;
  }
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
    const next = await (await post(`${base}/scenario`, { operations: operations(), background }, { signal: mine.signal })).json();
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
  const url = `${base}/render/${summary.key}/${layer}.png${layer === "audible" && background ? `?tlo=${background.join(",")}` : ""}`;
  const next = L.imageOverlay(url, config.bounds, { className: "coverage" });
  const previous = overlay;
  overlay = next.addTo(map);
  next.once("load", () => previous?.remove());
  next.once("error", () => { previous?.remove(); toast("Nie udało się pobrać warstwy"); });
  $("legend").innerHTML = LEGENDS[layer].map(([color, text]) => `<div><i style="background:${color}"></i>${text}</div>`).join("");
}

function drawStats() {
  const chosen = $("threshold").value, field = /^\d+$/.test(chosen) ? `ge${chosen}` : chosen;
  const [now, base] = [summary.population, summary.baseline];
  const share = (row) => (row.total ? (100 * row[field]) / row.total : 0);
  const change = now[0][field] - base[0][field];
  $("pct").textContent = `${pf.format(share(now[0]))}%`;
  $("delta").textContent = change ? `${signed(change)} os.` : "";
  $("delta").className = `delta ${change > 0 ? "up" : "down"}`;
  $("people").textContent = `${nf.format(now[0][field])} z ${nf.format(now[0].total)} mieszkańców, poza zasięgiem ${nf.format(now[0].total - now[0][field])}`;
  // Dla hałasu tła i głosu model krajowy nie ma odpowiednika.
  $("v10").hidden = !field.startsWith("ge");
  if (!$("v10").hidden) $("v10").textContent = `Model krajowy V10 dla tych samych danych o ludności: ${pf.format(share(config.v10_population[0]))}%${summary.v10_bdot ? `, V10 z BDOT10k dla tego scenariusza: ${pf.format(share(summary.v10_bdot))}%` : ""}`;
  const criteria = [["audible", "Słychać ponad hałasem tła"], ["voice65", "Głos z syren cyfrowych, ≥ 65 dB(A)"], ["voice_audible", "Głos ponad hałasem tła"]];
  $("criteria").innerHTML = criteria.filter(([name]) => name in now[0]).map(([name, text]) => {
    const d = now[0][name] - base[0][name];
    return `<tr><td>${text}</td><td>${pf.format(now[0].total ? (100 * now[0][name]) / now[0].total : 0)}%</td><td class="${d > 0 ? "up" : "down"}">${d ? signed(d) : ""}</td></tr>`;
  }).join("");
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
  for (const op of ops.values()) if (op.operation === "add") wanted.set(op.nr_ref, isOff(op) ? "added off" : "added");
  if ($("show-proposals").checked) for (const ref of proposals.keys()) if (!wanted.has(ref)) wanted.set(ref, "proposal");
  for (const [ref, marker] of markers) if (!wanted.has(ref)) { marker.remove(); markers.delete(ref); }
  for (const [ref, state] of wanted) {
    const item = state === "proposal" ? proposals.get(ref) : current(ref);
    const size = 8 + Math.min(item.moc_w, 1200) / 150;
    const look = `${state}|${size}`;
    let marker = markers.get(ref);
    if (!marker) {
      marker = L.marker([item.lat, item.lon], { draggable: state.startsWith("added"), title: ref, keyboard: true });
      marker.bindPopup(() => popup(ref), { autoPanPaddingTopLeft: [10, 100] });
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
      if (marker.dragging) state.startsWith("added") ? marker.dragging.enable() : marker.dragging.disable();
    }
    marker.setLatLng([item.lat, item.lon]);
  }
}

// Obszar może mieć własne nazwy rodzajów syren; bez nich zostają nazwy z ewidencji.
const sirenKind = (item) => config.siren_kinds[item.rodzaj_syreny] ?? item.rodzaj_syreny ?? "";
const kindText = (item) => {
  const own = config.siren_kinds[item.rodzaj_syreny];
  return sirenKind(item) ? `<p>Rodzaj: <b>${esc(sirenKind(item))}</b>${own ? ` <span class="muted">(w ewidencji: ${esc(item.rodzaj_syreny)})</span>` : ""}</p>` : "";
};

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
  const off = isOff(op);
  const added = op?.operation === "add";
  const only = summary?.only_covered_by[ref];
  const power = [300, 600, 900, 1200].find((w) => item.moc_w <= w + 150) ?? 1200;
  box.innerHTML = `<h3>${esc(ref)}</h3>
    ${item.gmina ? `<p>${esc(item.gmina)}</p>` : ""}
    ${kindText(item)}
    ${item.wlasciciel ? `<p>Właściciel: <b>${esc(item.wlasciciel)}</b></p>` : ""}
    ${item.poprawka ? `<p class="muted">Poprawka lokalna: ${esc(item.poprawka)}</p>` : ""}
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
  if (off) {
    button("Włącz ponownie", () => setActive(ref, true));
    if (added) button("Usuń", () => ops.delete(ref));
  } else {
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
    button("Wyłącz", () => setActive(ref, false));
    if (added) button("Usuń", () => ops.delete(ref));
    else {
      if (op) button("Przywróć", () => ops.delete(ref));
    }
  }
  return box;
}

// -- propozycje miejsc ------------------------------------------------------------
let placeMode = "published";    // tryb propozycji pokazanych na mapie
const siteName = (item) => (item.place ? SITE_NAMES[item.place] ?? item.place : "");
const people = (item) => nf.format(Math.round(item.new_population));
const byModel = () => placeMode === "all" || placeMode === "plan";
const proposalNote = (item) => byModel()
  ? `Po uwzględnieniu wcześniejszych propozycji z listy obejmie ${people(item)} osób spoza zasięgu.`
  : `Luka w strefie powodziowej: ${people(item)} osób poza zasięgiem według V10. Zasięg tej syreny nie był liczony.`;

function enableProposal(item) {
  const reason = { published: "propozycja z analizy krajowej V13", v13: "propozycja metodą V13 na BDOT10k", all: "dobór dla wszystkich mieszkańców", plan: "plan rozmieszczenia nowych syren" }[placeMode];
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
    li.innerHTML = `<button class="link" title="Pokaż na mapie">${esc(item.gmina)}${item.place ? `, ${esc(siteName(item))}` : ""}<small>${nf.format(item.moc_w)} W, ${byModel() ? "+" : "luka "}${people(item)} os.</small></button>`;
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

const useLodging = () => config.lodging && $("place-lodging").checked;

function changeMode() {
  const mode = $("place-mode").value;
  $("place-help").textContent = PLACE_HELP[mode];
  $("place").hidden = mode === "published";
  $("place-options").hidden = mode === "published" || mode === "plan";
  $("plan").hidden = mode !== "plan";
  $("place-power-label").hidden = mode !== "all";
  $("place-masts-label").hidden = mode !== "all" && mode !== "plan";
  $("place-lodging-label").hidden = $("place-masts-label").hidden || !config.lodging;
  showProposals(mode === "published" ? config.proposals : [], mode);
}

// -- plan dla posiadanych syren albo budżetu --------------------------------------------
const deviceInputs = () => [...document.querySelectorAll("[data-device]")];
const planDevices = () => deviceInputs().map((input) => ({ moc_w: +input.dataset.device, count: +input.value }));
const planCount = () => planDevices().reduce((sum, d) => sum + d.count, 0);

function drawPlanCost() {
  $("plan-cost").textContent = `Razem: ${nf.format(planCount())} szt., szacunkowo ${nf.format(planCount() * config.siren_price)} zł (${nf.format(config.siren_price)} zł za syrenę bez względu na moc, według KG PSP).`;
}

function useBudget() {
  if ($("plan-budget").value === "") return;
  const affordable = Math.floor(+$("plan-budget").value / config.siren_price);
  for (const input of deviceInputs()) input.value = input.dataset.device === "600" ? Math.min(affordable, config.max_devices) : 0;
  if (affordable < 1) toast(`To mniej niż koszt jednej syreny, ${nf.format(config.siren_price)} zł`);
  if (affordable > config.max_devices) toast(`Jeden plan obejmuje najwyżej ${config.max_devices} syren`);
  drawPlanCost();
}

function buildPlan() {
  const [all, ...gminy] = config.v10_population;
  const powiaty = config.powiaty.filter((p) => config.powiaty.length > 1 && gminy.filter((g) => g.teryt.startsWith(p.teryt)).length > 1);
  $("plan-scope").replaceChildren(new Option(`cały obszar: ${config.obszar ?? all.nazwa}`, ""),
    ...powiaty.map((p) => new Option(`powiat ${p.nazwa}`, p.teryt)),
    ...gminy.map((g) => new Option(`gmina ${g.nazwa}`, g.teryt)));
  for (const input of deviceInputs()) input.oninput = () => { $("plan-budget").value = ""; drawPlanCost(); };
  $("plan-budget").oninput = useBudget;
  drawPlanCost();
}

function planResult(found) {
  const share = (n) => `${pf.format(found.total ? (100 * n) / found.total : 0)}%`;
  const place = $("plan-scope").selectedOptions[0].textContent;
  return `${place[0].toLocaleUpperCase("pl")}${place.slice(1)}: zasięg wzrośnie z ${share(found.covered)} do ${share(found.covered_after)} mieszkańców (+${nf.format(found.covered_after - found.covered)}).`
    + (found.outside ? ` Poza tym terenem przybędzie ${nf.format(found.outside)} osób.` : "")
    + (found.unused ? ` Niewykorzystane syreny: ${nf.format(found.unused)}, bo nie objęłyby nikogo nowego.` : "")
    + ` Sprawdzono ${nf.format(found.available)} miejsc.`;
}

async function findPlaces() {
  if ($("place-mode").value === "plan") {
    if (!deviceInputs().every((input) => input.value !== "" && input.checkValidity()) || planCount() < 1 || planCount() > config.max_devices) return toast(`Podaj od 1 do ${config.max_devices} syren`);
  } else if (!$("place-count").checkValidity()) return toast("Liczba miejsc musi mieścić się w zakresie 1–30");
  const mode = $("place-mode").value;
  $("place").disabled = $("place-mode").disabled = true;
  $("place").textContent = "Liczę…";
  try {
    const found = await (await post(`${base}/placement`, { mode, operations: operations(), moc_w: +$("place-power").value, count: +$("place-count").value, masts: $("place-masts").checked, lodging: useLodging(), ...(mode === "plan" ? { devices: planDevices(), scope: $("plan-scope").value } : {}) })).json();
    showProposals(found.proposals, mode);
    $("place-help").textContent = mode === "plan" ? planResult(found) : mode === "all"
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
    const text = isOff(op) && op.operation === "add" ? "dodana, teraz wyłączona" : { add: "dodana", disable: "wyłączona", update: "zmieniona" }[op.operation];
    li.innerHTML = `<span>${esc(op.nr_ref)}<small>${text}${op.operation === "disable" ? "" : `, ${nf.format(item.moc_w)} W, ${nf.format(item.wysokosc_nad_terenem_m)} m`}</small></span>`;
    li.firstChild.style.cursor = "pointer";
    li.firstChild.onclick = () => map.setView([item.lat, item.lon], Math.max(map.getZoom(), 13));
    const undo = document.createElement("button");
    undo.className = "link";
    undo.textContent = op.operation === "add" ? "Usuń" : "Cofnij";
    undo.onclick = () => { ops.delete(op.nr_ref); refresh(); };
    if (op.operation === "add") {
      const toggle = Object.assign(document.createElement("button"), { className: "link", textContent: isOff(op) ? "Włącz" : "Wyłącz" });
      toggle.onclick = () => { setActive(op.nr_ref, isOff(op)); refresh(); };
      li.append(toggle);
    }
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
// `adding` to rodzaj wskazywanego miejsca: "siren", "measure" albo false.
function setAdding(what) {
  adding = what;
  for (const [id, own, text] of [["add", "siren", "Wskaż miejsce na mapie"], ["m-add", "measure", "Wskaż punkt pomiaru na mapie"]]) {
    $(id).setAttribute("aria-pressed", what === own);
    $(id).textContent = what === own ? "Kliknij mapę (Esc przerywa)" : text;
  }
  $("map").classList.toggle("adding", !!what);
}

async function mapClick({ latlng }) {
  const place = { lat: +latlng.lat.toFixed(6), lon: +latlng.lng.toFixed(6) };
  if (adding === "measure") {
    setAdding(false);
    return openMeasure(place);
  }
  if (adding) {
    if (!$("new-height").checkValidity()) return toast("Wysokość musi mieścić się w zakresie 3–30 m");
    let n = 1;
    while (ops.has(`LOKALNA-${String(n).padStart(3, "0")}`)) n += 1;
    const ref = `LOKALNA-${String(n).padStart(3, "0")}`;
    const op = { operation: "add", nr_ref: ref, ...place, moc_w: +$("new-power").value, wysokosc_nad_terenem_m: +$("new-height").value, rodzaj_syreny: "cyfrowa", reason: "planowana lokalizacja" };
    setAdding(false);
    try {
      await post(`${base}/point`, { ...place, operations: [] });
      ops.set(ref, op);
      refresh();
    } catch (error) { toast(error.message); }
    return;
  }
  try {
    const found = await (await post(`${base}/point`, { ...place, operations: operations(), background })).json();
    const loudest = found.sirens[0]?.db, need = found.noise?.required;
    const verdict = !found.noise ? "" : `<p>Tło: ${esc(found.noise.name.toLocaleLowerCase("pl"))}, przyjęte ${pf.format(found.noise.db)} dB(A). ${loudest >= need ? "Sygnał <b>słychać</b>" : "Sygnał jest <b>za cichy</b>"}: potrzeba co najmniej ${pf.format(need)} dB(A).</p>`;
    const voice = `<p>Komunikat głosowy: ${found.voice_db == null ? "żadna syrena cyfrowa nie przekracza tu 52 dB(A)" : `${pf.format(found.voice_db)} dB(A) z najgłośniejszej syreny cyfrowej`}.</p>`;
    const rows = found.sirens.map((s) => `<tr><td>${esc(s.nr_ref)}</td><td>${pf.format(s.db)} dB</td><td>${pf.format(s.distance_m / 1000)} km</td></tr>`).join("");
    L.popup({ minWidth: 250, autoPanPaddingTopLeft: [10, 100] }).setLatLng(latlng).setContent(`<div class="popup"><h3>${esc(found.gmina.nazwa)}, ${nf.format(found.elevation_m)} m n.p.m.</h3>
      ${rows ? `<table>${rows}</table>` : "<p>Żadna syrena nie przekracza tu 52 dB(A).</p>"}
      ${verdict}${voice}
      <p class="muted">Model V10: ${found.v10_class ? `≥ ${found.v10_class} dB(A)` : "poza zasięgiem"}</p></div>`).openOn(map);
  } catch (error) { toast(error.message); }
}

// -- pliki i linki ---------------------------------------------------------------
function loadOperations(list, levels = null) {
  setBackground(levels);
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

// -- hałas tła ----------------------------------------------------------------------
function setBackground(levels) {
  const kinds = config.noise?.classes ?? [];
  const valid = Array.isArray(levels) && levels.length === kinds.length && kinds.length > 0;
  background = valid && levels.some((db, i) => db !== kinds[i].db) ? levels : null;
  $("noise-levels").querySelectorAll("input").forEach((input, i) => { input.value = (background ?? kinds.map((k) => k.db))[i]; });
  $("noise-reset").hidden = !background;
}

function buildNoise() {
  const noise = config.noise;
  $("noise").hidden = document.querySelector('[data-layer="audible"]').hidden = !noise;
  for (const option of document.querySelectorAll("[data-noise]")) option.hidden = option.disabled = !noise;
  if (!noise) return;
  $("noise-levels").innerHTML = noise.classes.map((k) => `<label>${esc(k.name)} <span><input type="number" min="${noise.min}" max="${noise.max}" step="1" value="${k.db}"> dB</span></label>`).join("");
  const inputs = [...$("noise-levels").querySelectorAll("input")];
  for (const input of inputs) input.onchange = () => {
    if (!input.value || !input.checkValidity()) {
      toast(`Hałas tła podaj w całych dB, od ${noise.min} do ${noise.max}`);
      return setBackground(background);
    }
    setBackground(inputs.map((item) => +item.value));
    refresh();
  };
  $("noise-reset").onclick = () => { setBackground(null); refresh(); };
}

// -- zapisane analizy --------------------------------------------------------------
// Zapis jest w bazie na serwerze, a szkic bieżącej pracy w przeglądarce.
let analysis = null;            // otwarta analiza: { id, name, saved: operacje z chwili zapisu }
let analyses = [];
const OLD_DRAFT = "soia-draft";    // zapis sprzed podziału na obszary
const draftKey = () => `${OLD_DRAFT}:${area}:`;
// Bez własnego tła zapis wygląda jak dawniej, więc starsze szkice pozostają zgodne.
// Włączona syrena to stan domyślny, więc jej `active` nie jest zmianą.
const snapshot = (list, levels) => JSON.stringify(list, (key, value) => (key === "active" && value !== false ? undefined : value)) + (levels ? JSON.stringify(levels) : "");
const dirty = () => snapshot(operations(), background) !== (analysis?.saved ?? "[]");
const mayDiscard = () => !dirty() || confirm("Bieżące zmiany nie są zapisane i przepadną. Kontynuować?");
const hashId = () => location.hash.match(/^#s=([\w-]+)$/)?.[1];

function setAnalysis(next) {
  analysis = next;
  history.replaceState(null, "", next ? `#s=${next.id}` : location.pathname);
}

function keepDraft() {
  if (!config) return;          // przed wczytaniem szkicu nie ma czego zachować
  const text = JSON.stringify({ operations: operations(), background, analysis });
  // Karta ma własny szkic; wspólny przydaje się po zamknięciu przeglądarki.
  for (const storage of [sessionStorage, localStorage]) {
    try { storage.setItem(draftKey(), text); } catch { /* brak miejsca lub blokada */ }
  }
}

function readDraft() {
  for (const storage of [sessionStorage, localStorage]) {
    try {
      // Starszy szkic był zapisany bez kodu obszaru.
      const draft = JSON.parse(storage.getItem(draftKey()) ?? storage.getItem(OLD_DRAFT));
      if (Array.isArray(draft?.operations)) return draft;
    } catch { /* uszkodzony zapis */ }
  }
  return { operations: [], analysis: null };
}

function drawAnalysis() {
  const changed = dirty();
  $("analysis").textContent = analysis
    ? `Otwarta analiza: ${analysis.name}${changed ? " (niezapisane zmiany)" : ""}`
    : changed ? "Zmiany nie są jeszcze zapisane jako analiza." : "Wprowadź zmiany i zapisz je pod własną nazwą.";
  $("save").disabled = !changed;
  $("save-as").hidden = !analysis;
  $("new-analysis").hidden = !analysis && !ops.size && !background;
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
  try { analyses = (await (await api(`${base}/scenarios`)).json()).scenarios; }
  catch (error) { toast(error.message); }
  drawAnalysis();
}

async function copyLink(id) {
  const link = `${location.origin}${location.pathname}#s=${id}`;
  try { await navigator.clipboard.writeText(link); toast("Link jest w schowku."); }
  catch { prompt("Skopiuj link:", link); }
}

async function save(asNew) {
  const target = asNew ? null : analysis;
  const name = target ? target.name : prompt("Nazwa analizy", `Wariant ${analyses.length + 1}`)?.trim();
  if (!name) return;
  const list = operations(), levels = background;
  try {
    const body = JSON.stringify({ name, operations: list, background: levels });
    const { id } = await (await api(target ? `${base}/scenarios/${target.id}` : `${base}/scenarios`,
      { method: target ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body })).json();
    setAnalysis({ id, name, saved: snapshot(list, levels) });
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
    await api(`${base}/scenarios/${item.id}`, { method: "DELETE" });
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
    download(await (await post(`${base}/export`, { operations: operations() })).blob(), `zmiany_syren_${config.teryt}.csv`);
    const parked = operations().filter((op) => op.operation === "add" && isOff(op)).length;
    if (parked) toast(`Plik nie zawiera wyłączonych syren planowanych: ${parked}`);
  } catch (error) { toast(error.message); }
}

async function makeReport() {
  if (!$("place-count").checkValidity()) return toast("Liczba miejsc musi mieścić się w zakresie 1–30");
  const button = $("report"), text = button.textContent;
  button.disabled = true;
  button.textContent = "Przygotowuję raport, do minuty…";
  try {
    const name = analysis ? `${analysis.name}${dirty() ? " (z niezapisanymi zmianami)" : ""}` : "";
    const pdf = await (await post(`${base}/report`, { operations: operations(), name, threshold: +$("threshold").value || 65, background, moc_w: +$("place-power").value, count: +$("place-count").value, masts: $("place-masts").checked, lodging: useLodging() })).blob();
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
    const { operations: list } = await (await api(`${base}/import`, { method: "POST", headers: { "Content-Type": "text/csv" }, body: file })).json();
    if (!mayDiscard()) return;
    setAnalysis(null);
    if (loadOperations(list, background)) toast(`Wczytano zmiany: ${list.length}`);
  } catch (error) { toast(error.message); }
}

async function openSaved(id) {
  if (!mayDiscard()) {
    setAnalysis(analysis);
    return;
  }
  try {
    const saved = await (await api(`${base}/scenarios/${id}`)).json();
    setAnalysis({ id, name: saved.name, saved: snapshot(saved.operations, saved.background) });
    if (loadOperations(saved.operations, saved.background)) toast(`Otwarto: ${saved.name}`);
  } catch (error) {
    if (error.status === 404 && analysis?.id === id) analysis = null;
    setAnalysis(analysis);
    keepDraft();
    drawAnalysis();
    toast(error.status === 404 ? "Tej analizy nie ma już na serwerze." : error.message);
  }
}

// -- pomiary ----------------------------------------------------------------------
const M_TEXT = ["point", "note"], M_NUMBERS = ["level_db", "background_db", "sti", "wind_ms", "wind_dir", "temperature_c", "humidity"];
const M_REASON = {
  near_background: "za blisko tła, bez porównania",
  below_model: "poza zasięgiem liczonym przez model",
  no_siren: "syreny nie ma już w ewidencji",
  outside: "poza obszarem modelu",
};
let measures = { items: [], summary: null }, measured = null;   // edytowany punkt: { id?, lat, lon }
const measureMarkers = [];
const sdb = (n) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${pf.format(Math.abs(n))} dB`;
const sirenName = (ref) => (ref === "*" ? "wszystkie syreny naraz" : ref);
const measureLabel = (item) => item.point || item.gmina || "Punkt";
// Różnice do 3 dB mieszczą się w zwykłej niepewności, więc nie dostają koloru.
const measureSide = (item) => (item.difference_db == null || Math.abs(item.difference_db) <= 3 ? "" : item.difference_db < 0 ? "over" : "under");

async function loadMeasures() {
  try { measures = await (await api(`${base}/measurements`)).json(); }
  catch (error) { toast(error.message); }
  drawMeasures();
}

function measureStats() {
  const { summary } = measures;
  if (!summary) return "";
  const verdict = (s) => (Math.abs(s.mean) < 1 ? "średnio zgodny z pomiarami" : `średnio ${s.mean < 0 ? "zawyża" : "zaniża"} o ${pf.format(Math.abs(s.mean))} dB`);
  const part = (title, own) => {
    if (!own.total) return "";
    if (!own.all) return `<p>${title}: żadnego z ${nf.format(own.total)} pomiarów nie da się porównać z modelem.</p>`;
    const few = own.all.count < summary.few;
    return `<p>${title}: ${few ? `średnia różnica <b>${sdb(own.all.mean)}</b>, ale to za mało pomiarów, by oceniać model` : `model <b>${verdict(own.all)}</b>`}.</p><p class="muted">Porównane pomiary: ${nf.format(own.all.count)}${own.skipped ? `, pominięte: ${nf.format(own.skipped)}` : ""}${own.all.spread == null ? "" : `, rozrzut ±${pf.format(own.all.spread)} dB`}. Do 5 dB różnicy: ${nf.format(own.all.within5)}.</p>`;
  };
  const rows = [...summary.distance, ...summary.surroundings].map((r) => `<tr><td>${esc(r.name)}</td><td>${nf.format(r.count)}</td><td>${sdb(r.mean)}</td></tr>`).join("");
  return part("Sygnał", summary.signal) + part("Głos", summary.voice)
    + (rows ? `<details><summary>Różnice według odległości i terenu</summary><table><thead><tr><th>Grupa</th><th>Pomiary</th><th>Pomiar − model</th></tr></thead><tbody>${rows}</tbody></table></details>` : "");
}

function drawMeasures() {
  const { items } = measures;
  $("m-count").textContent = items.length ? `(${items.length})` : "";
  $("m-summary").innerHTML = measureStats();
  $("m-export").disabled = !items.length;
  const list = $("m-list");
  list.replaceChildren();
  for (const marker of measureMarkers.splice(0)) marker.remove();
  for (const item of items) {
    const result = item.difference_db == null ? M_REASON[item.status] : `pomiar − model: ${sdb(item.difference_db)}`;
    const li = document.createElement("li");
    li.innerHTML = `<button class="link" title="Pokaż na mapie">${esc(measureLabel(item))}<small>${esc(sirenName(item.siren))}, ${esc(item.kind)}, ${esc(item.measured_at.replace("T", " "))}</small><small>${pf.format(item.level_db)} dB(A), ${result}</small></button>`;
    let marker;
    if ($("m-show").checked) {
      marker = L.marker([item.lat, item.lon], {
        title: `Pomiar: ${measureLabel(item)}`, zIndexOffset: 500,
        icon: L.divIcon({ className: `measure ${measureSide(item)}`, iconSize: [34, 20], html: item.difference_db == null ? "–" : `${item.difference_db > 0 ? "+" : item.difference_db < 0 ? "−" : ""}${Math.round(Math.abs(item.difference_db))}` }),
      }).addTo(map).bindPopup(() => measurePopup(item), { autoPanPaddingTopLeft: [10, 100] });
      measureMarkers.push(marker);
    }
    li.firstChild.onclick = () => { map.setView([item.lat, item.lon], Math.max(map.getZoom(), 14)); marker?.openPopup(); };
    const edit = Object.assign(document.createElement("button"), { className: "link", textContent: "Zmień" });
    edit.onclick = () => openMeasure(item);
    const remove = Object.assign(document.createElement("button"), { className: "link", textContent: "Usuń" });
    remove.onclick = () => removeMeasure(item);
    li.append(edit, remove);
    list.append(li);
  }
}

function measurePopup(item) {
  const row = (name, value) => (value == null || value === "" ? "" : `<tr><td>${name}</td><td>${value}</td></tr>`);
  const db = (value) => value == null ? null : `${pf.format(value)} dB(A)`;
  const weather = [item.wind_ms == null ? "" : `wiatr ${pf.format(item.wind_ms)} m/s${item.wind_dir == null ? "" : ` z ${nf.format(item.wind_dir)}°`}`, item.temperature_c == null ? "" : `${pf.format(item.temperature_c)}°C`, item.humidity == null ? "" : `wilgotność ${nf.format(item.humidity)}%`].filter(Boolean).join(", ");
  return `<div class="popup"><h3>Pomiar: ${esc(measureLabel(item))}</h3>
    <p>${esc(sirenName(item.siren))}, ${esc(item.kind)}, ${esc(item.measured_at.replace("T", " "))}</p>
    <table>${row("Zmierzono z syreną", db(item.level_db))}${row("Hałas tła", db(item.background_db))}${row("Sama syrena", item.background_db == null ? null : db(item.corrected_db))}${row("Model", db(item.model_db))}${row("Pomiar − model", item.difference_db == null ? null : `<b>${sdb(item.difference_db)}</b>`)}${row("Odległość", item.distance_m == null ? null : `${nf.format(item.distance_m)} m`)}${row("STI", item.sti == null ? null : String(item.sti).replace(".", ","))}</table>
    ${item.status === "ok" ? "" : `<p>Bez różnicy: ${M_REASON[item.status]}.</p>`}
    ${item.margin_db == null ? "" : `<p>${item.margin_db >= 15 ? "Zmierzony poziom spełnia" : "Zmierzony poziom <b>nie spełnia</b>"} warunku tło + 15 dB (różnica ${pf.format(item.margin_db)} dB).</p>`}
    <p class="muted">${esc([item.surroundings, weather, item.note].filter(Boolean).join(". "))}</p></div>`;
}

function openMeasure(item) {
  measured = { id: item.id, lat: item.lat, lon: item.lon };
  $("m-form").reset();
  $("m-title").textContent = item.id ? "Zmiana pomiaru" : "Nowy pomiar";
  $("m-place").textContent = `Punkt: ${item.lat.toFixed(5)}, ${item.lon.toFixed(5)}${item.accuracy ? `, dokładność ok. ${nf.format(Math.round(item.accuracy))} m` : ""}`;
  // Lista od najbliższej syreny; wybór jest świadomy, bo od niego zależy porównanie.
  const away = (siren) => map.distance([item.lat, item.lon], [siren.lat, siren.lon]);
  const near = [...sirens.values()].map((s) => [away(s), s]).sort((a, b) => a[0] - b[0]).filter(([d], i) => i < 5 || d < 10000);
  const options = [new Option("wybierz syrenę…", ""), new Option("wszystkie naraz (próba ogólna)", "*"),
    ...near.map(([d, s]) => new Option(`${pf.format(d / 1000)} km: ${s.nr_ref}, ${sirenKind(s)}, ${nf.format(s.moc_w)} W`, s.nr_ref))];
  if (item.siren && !options.some((o) => o.value === item.siren)) options.push(new Option(item.siren, item.siren));
  $("m-siren").replaceChildren(...options);
  $("m-siren").value = item.siren ?? "";
  $("m-kind").value = item.kind ?? "sygnał";
  const now = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  $("m-measured_at").value = item.measured_at ?? now;
  for (const name of [...M_TEXT, ...M_NUMBERS]) $(`m-${name}`).value = item[name] ?? "";
  $("m-form").querySelector("details").open = [...M_TEXT, "sti", "wind_ms", "wind_dir", "temperature_c", "humidity"].some((name) => item[name] != null && item[name] !== "");
  $("group-measures").open = true;
  $("m-form").hidden = false;
  $("m-form").scrollIntoView({ block: "start" });
  $("m-siren").focus({ preventScroll: true });
}

function closeMeasure() {
  measured = null;
  $("m-form").hidden = true;
}

async function saveMeasure(event) {
  event.preventDefault();
  const body = { siren: $("m-siren").value, kind: $("m-kind").value, measured_at: $("m-measured_at").value, lat: measured.lat, lon: measured.lon };
  for (const name of M_TEXT) body[name] = $(`m-${name}`).value.trim();
  for (const name of M_NUMBERS) body[name] = $(`m-${name}`).value === "" ? null : +$(`m-${name}`).value;
  const button = $("m-form").querySelector("[type=submit]");
  button.disabled = true;
  try {
    await api(measured.id ? `${base}/measurements/${measured.id}` : `${base}/measurements`,
      { method: measured.id ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    closeMeasure();
    toast("Pomiar zapisany.");
    await loadMeasures();
  } catch (error) { toast(error.message); }
  button.disabled = false;
}

async function removeMeasure(item) {
  if (!confirm(`Usunąć pomiar „${measureLabel(item)}” z ${item.measured_at.replace("T", " ")}? Tego nie można cofnąć.`)) return;
  try { await api(`${base}/measurements/${item.id}`, { method: "DELETE" }); }
  catch (error) { if (error.status !== 404) return toast(error.message); }
  if (measured?.id === item.id) closeMeasure();
  await loadMeasures();
}

function measureHere() {
  if (!navigator.geolocation) return toast("Ta przeglądarka nie podaje położenia");
  $("m-here").disabled = true;
  const done = () => { $("m-here").disabled = false; };
  navigator.geolocation.getCurrentPosition(({ coords }) => {
    done();
    const place = { lat: +coords.latitude.toFixed(6), lon: +coords.longitude.toFixed(6), accuracy: coords.accuracy };
    map.setView([place.lat, place.lon], 15);
    openMeasure(place);
  }, () => { done(); toast("Nie udało się odczytać położenia. Sprawdź zgodę w przeglądarce albo wskaż punkt na mapie."); },
  { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
}

function startMeasures() {
  $("m-add").onclick = () => setAdding(adding === "measure" ? false : "measure");
  $("m-here").onclick = measureHere;
  $("m-form").onsubmit = saveMeasure;
  $("m-cancel").onclick = closeMeasure;
  $("m-show").onchange = drawMeasures;
  $("m-export").onclick = async () => {
    try { download(await (await api(`${base}/measurements.csv`)).blob(), `pomiary_syren_${config.teryt}.csv`); }
    catch (error) { toast(error.message); }
  };
  $("m-import").onclick = () => $("m-file").click();
  $("m-file").onchange = async (event) => {
    const [file] = event.target.files;
    event.target.value = "";
    if (!file) return;
    try {
      const { added, skipped } = await (await api(`${base}/measurements/import`, { method: "POST", headers: { "Content-Type": "text/csv" }, body: file })).json();
      toast(`Dodano pomiary: ${added}${skipped ? `, pominięto już zapisane: ${skipped}` : ""}`);
      await loadMeasures();
    } catch (error) { toast(error.message); }
  };
}

async function start() {
  const { areas: [only] } = await (await api("/api/session")).json();
  area = only.code;
  base = `/api/areas/${area}`;
  config = await (await api(`${base}/config`)).json();
  document.title = `SOIA live: ${config.obszar}`;
  $("title").textContent = `Zasięg syren: ${config.obszar}`;
  $("subtitle").textContent = `TERYT ${config.powiaty.map((p) => p.teryt).join(", ")}, siatka ${nf.format(config.cell_m)} m, teren: ${config.terrain}`;
  $("sources").innerHTML = config.sources.map((text) => `<li>${esc(text)}</li>`).join("");
  for (const siren of config.sirens) sirens.set(siren.nr_ref, siren);

  buildSirenList();
  buildNoise();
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
  buildPlan();
  changeMode();
  $("threshold").onchange = drawStats;
  $("add").onclick = () => setAdding(adding === "siren" ? false : "siren");
  startMeasures();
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
  loadOperations(draft.operations, draft.background);
  const id = linked ?? analysis?.id;
  // Niezapisane poprawki otwartej analizy mają pierwszeństwo przed wersją z serwera.
  if (id && !(id === analysis?.id && dirty())) await openSaved(id);
  else setAnalysis(analysis);
  await Promise.all([loadAnalyses(), loadMeasures()]);
}
// -- zwijane grupy panelu; przeglądarka pamięta zwinięte ------------------------------
function startGroups() {
  const key = "soia-live-zwiniete", groups = [...document.querySelectorAll(".group")];
  let closed = [];
  try { closed = JSON.parse(localStorage.getItem(key)) ?? []; } catch { /* bez pamięci wszystko zostaje rozwinięte */ }
  const anyOpen = () => groups.some((group) => group.open);
  const label = () => { $("groups-toggle").textContent = anyOpen() ? "Zwiń wszystkie" : "Rozwiń wszystkie"; };
  for (const group of groups) {
    group.open = !closed.includes(group.id);
    group.ontoggle = () => {
      label();
      try { localStorage.setItem(key, JSON.stringify(groups.filter((g) => !g.open).map((g) => g.id))); } catch { /* jw. */ }
    };
  }
  $("groups-toggle").onclick = () => { const open = !anyOpen(); for (const group of groups) group.open = open; };
  label();
}
startGroups();
start().catch((error) => { $("subtitle").textContent = `Nie udało się uruchomić: ${error.message}`; });
