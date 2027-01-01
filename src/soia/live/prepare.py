"""Budowa zestawu danych powiatu lub kilku sąsiednich powiatów dla modelu interaktywnego."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pyogrio
from rasterio import features
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from scipy.ndimage import uniform_filter

from soia.data import read_csv, table_path
from soia.inventory import apply_updates, read_updates
from soia.release import load_manifest
from soia.teryt import parse_teryt

from . import national, noise, sources
from .dataset import Dataset, Grid, load_dataset, powiat_codes, save_dataset

BUFFER_M = 10_000.0  # większy niż zasięg swobodny syreny 1200 W (9 487 m)
PROPOSAL_HEIGHT_M = 12.0
GUGIK_LABEL = "NMT GUGiK"
GUGIK_NOTE = "Teren: NMT GUGiK (PZGiK); poza Polską Copernicus DEM GLO-30"
COVER_NOTES = {
    "Las:": "Las: BDOT10k (GUGiK), las i zagajniki; poza obszarem ESA WorldCover 2021 v200, 10 m",
    "Zabudowa:": "Zabudowa: BDOT10k (GUGiK); poza obszarem OpenStreetMap (ODbL), warstwa V11",
}


def grid_for_bounds(bounds: tuple[float, float, float, float], cell: float, buffer: float) -> Grid:
    x0 = math.floor((bounds[0] - buffer) / 100) * 100
    y0 = math.ceil((bounds[3] + buffer) / 100) * 100
    cols = math.ceil((bounds[2] + buffer - x0) / cell)
    rows = math.ceil((y0 - bounds[1] + buffer) / cell)
    return Grid(float(x0), float(y0), cell, rows, cols)


def add_points(grid: Grid, xs: np.ndarray, ys: np.ndarray, values: np.ndarray) -> np.ndarray:
    cols = ((xs - grid.x0) // grid.cell).astype(np.int64)
    rows = ((grid.y0 - ys) // grid.cell).astype(np.int64)
    ok = (cols >= 0) & (cols < grid.cols) & (rows >= 0) & (rows < grid.rows)
    flat = np.bincount(
        rows[ok] * grid.cols + cols[ok], weights=values[ok], minlength=grid.rows * grid.cols
    )
    return flat.reshape(grid.shape).astype(np.float32)


def built_share(grid: Grid, xs: np.ndarray, ys: np.ndarray, areas: np.ndarray) -> np.ndarray:
    """Procent powierzchni pod budynkami w oknie ok. 50 m."""
    area = add_points(grid, xs, ys, areas)
    share = uniform_filter(area, max(1, round(50 / grid.cell)), mode="constant") / grid.cell**2
    return np.clip(share * 100, 0, 100).round().astype(np.uint8)


def load_area(layers: Path, codes: Sequence[str]) -> gpd.GeoDataFrame:
    """Gminy wskazanych powiatów, uporządkowane według powiatu i nazwy (EPSG:2180)."""
    if not codes or any(parse_teryt(code).level != "powiat" for code in codes):
        raise ValueError("Model interaktywny wymaga czterocyfrowych kodów powiatów")
    quoted = ",".join(f"'{code}'" for code in codes)
    gminy = pyogrio.read_dataframe(layers, layer="gminy", where=f"teryt_pow IN ({quoted})")
    missing = sorted(set(codes) - set(gminy.teryt_pow))
    if missing:
        raise ValueError(f"Brak powiatu {', '.join(missing)} w danych wydania")
    gminy = gminy.to_crs(2180).sort_values(["teryt_pow", "gmina"]).reset_index(drop=True)
    # Siatka obejmuje prostokąt wokół całości, więc odległe powiaty wymagają osobnych zestawów.
    if gminy.union_all().buffer(BUFFER_M).geom_type != "Polygon":
        raise ValueError("Powiaty leżą zbyt daleko od siebie; przygotuj osobne zestawy")
    return distinct_names(gminy)


def distinct_names(gminy: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Miasto i gmina wiejska o tej samej nazwie, np. Kamienna Góra, dostają rozróżniający dopisek."""
    double = gminy.gmina.duplicated(keep=False)
    if double.any():
        # Ostatnia cyfra kodu TERYT to rodzaj gminy: 1 oznacza miejską.
        kind = gminy.teryt_gmi.str[-1].map({"1": "miasto"}).fillna("gmina wiejska")
        gminy = gminy.assign(ewidencja=gminy.gmina.where(double),
                             gmina=gminy.gmina.where(~double, gminy.gmina + " (" + kind + ")"))
    return gminy


def _rename_by_place(items: list[dict[str, Any]], gminy: gpd.GeoDataFrame) -> list[dict[str, Any]]:
    """Przy powtórzonej nazwie z ewidencji o gminie syreny decyduje jej położenie."""
    if "ewidencja" not in gminy:
        return items
    points = gpd.GeoSeries(gpd.points_from_xy([i["lon"] for i in items], [i["lat"] for i in items]),
                           crs=4326).to_crs(2180)
    for row in gminy[gminy.ewidencja.notna()].itertuples():
        for item, inside in zip(items, points.within(row.geometry), strict=True):
            if inside and item["gmina"] == row.ewidencja:
                item["gmina"] = row.gmina
    return items


def area_name(powiaty: list[dict[str, str]]) -> str:
    """Nazwa do nagłówka: „powiat karkonoski i Jelenia Góra”; miasta mają kody od 61."""
    names = [
        p["nazwa"] if int(p["teryt"][2:]) >= 61 else f"powiat {p['nazwa']}" for p in powiaty
    ]
    return " i ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


CORRECTIONS = Path("data/corrections/live")
CORRECTIONS_NOTE = "Poprawki ewidencji:"


def _inventory(data_root: Path, layers: Path, corrections: Path | None) -> list[dict[str, str]]:
    """Ewidencja V9 z wydania i trwałe poprawki lokalne; pliki wydania zostają bez zmian.

    Każdy plik CSV z katalogu poprawek ma format nakładki krajowej (`operation`, `nr_ref`, …).
    """
    rows = read_csv(table_path(data_root, "inventory-v9.csv"))
    files = sorted(corrections.glob("*.csv")) if corrections and corrections.is_dir() else []
    if not files:
        return rows
    codes = set(pyogrio.read_dataframe(
        layers, layer="gminy", columns=["teryt_gmi"], read_geometry=False
    ).teryt_gmi)
    for path in files:
        updates = read_updates(path)
        rows, _ = apply_updates(rows, updates, valid_gmina_codes=codes)
        reasons = {row["nr_ref"]: row.get("reason", "") for row in updates}
        for row in rows:
            if row["nr_ref"] in reasons:
                row["poprawka"] = reasons[row["nr_ref"]] or path.stem
    return [row for row in rows if row.get("active", "1") != "0"]


def _corrections_note(sirens: list[dict[str, Any]]) -> list[str]:
    changed = [s for s in sirens if s.get("poprawka")]
    return [f"{CORRECTIONS_NOTE} dane lokalnej PSP, syreny dodane lub zmienione: {len(changed)}"] if changed else []


def _sirens(rows: list[dict[str, str]], area: Any, powiat: Any) -> list[dict[str, Any]]:
    points = gpd.GeoSeries(
        gpd.points_from_xy([float(r["lon"]) for r in rows], [float(r["lat"]) for r in rows]),
        crs=4326,
    ).to_crs(2180)
    near, inside = points.within(area).to_numpy(), points.within(powiat).to_numpy()
    return [
        {
            "nr_ref": row["nr_ref"],
            "lat": float(row["lat"]),
            "lon": float(row["lon"]),
            "moc_w": float(row["moc_w"]),
            "wysokosc_nad_terenem_m": float(row["wysokosc_nad_terenem_m"]),
            "rodzaj_syreny": row["rodzaj_syreny"],
            "wlasciciel": row.get("wlasciciel", ""),
            "gsm": row.get("gsm_flag") == "1",
            "gmina": row["gmina"],
            "in_powiat": bool(inside[i]),
            **({"poprawka": row["poprawka"]} if row.get("poprawka") else {}),
        }
        for i, row in enumerate(rows)
        if near[i]
    ]


# Kandydat bez budynku publicznego w pobliżu; nazwa jak w metodzie V13 liczonej w aplikacji.
PROPOSAL_PLACES = {"gap_centroid": "punkt w luce, brak budynku"}


def _proposals(layers: Path, codes: Sequence[str]) -> list[dict[str, Any]]:
    where = " OR ".join(f"teryt_gmi LIKE '{code}%'" for code in codes)
    frame = pyogrio.read_dataframe(layers, layer="candidates", where=where)
    return [
        {
            "nr_ref": row.candidate_id,
            "lat": float(row.lat),
            "lon": float(row.lon),
            "moc_w": float(row.recommended_power_class_w),
            "wysokosc_nad_terenem_m": PROPOSAL_HEIGHT_M,
            "gmina": row.gmina,
            "new_population": float(row.new_pop_ge65_proxy),
            "place": PROPOSAL_PLACES.get(row.candidate_type, row.candidate_type),
            "action": row.recommended_action,
        }
        for row in frame.itertuples()
    ]


def _boundary(gminy: gpd.GeoDataFrame) -> dict[str, Any]:
    powiaty = [group.union_all().simplify(10) for _, group in gminy.groupby("teryt_pow")]
    outline = gpd.GeoDataFrame(
        {
            "level": ["gmina"] * len(gminy) + ["powiat"] * len(powiaty),
            "nazwa": [*gminy.gmina, *[""] * len(powiaty)],
        },
        geometry=[*gminy.geometry.simplify(10), *powiaty], crs=2180,
    ).to_crs(4326)
    outline.geometry = outline.geometry.set_precision(1e-5)
    return json.loads(outline.to_json())


def dataset_code(codes: Sequence[str]) -> str:
    """Kod zestawu, także nazwa jego katalogu: 2403 albo 0206-0261."""
    return "-".join(sorted(set(codes)))


def prepare(
    teryt: str | Sequence[str],
    *,
    data_root: Path,
    manifest_path: Path,
    cache: Path,
    output: Path,
    terrain_source: str = "auto",
    cell_m: float = 25.0,
    surface_cell_m: float = 10.0,
    name: str | None = None,
    corrections: Path | None = CORRECTIONS,
) -> dict[str, Any]:
    codes = sorted({teryt} if isinstance(teryt, str) else set(teryt))
    layers = data_root / "layers/soia-quickstart.gpkg"
    gminy = load_area(layers, codes)
    powiaty = [
        {"teryt": code, "nazwa": str(group.powiat.iloc[0])}
        for code, group in gminy.groupby("teryt_pow")
    ]
    powiat = gminy.union_all()
    grid = grid_for_bounds(powiat.bounds, cell_m, 0.0)
    surface = grid_for_bounds(powiat.bounds, surface_cell_m, BUFFER_M)
    # Komórka należy do gminy, w której leży jej środek.
    gmina = features.rasterize(
        [(geom, i + 1) for i, geom in enumerate(gminy.geometry)], out_shape=grid.shape,
        transform=from_origin(grid.x0, grid.y0, grid.cell, grid.cell), fill=0, dtype="uint8",
    )

    print("Las i teren…", flush=True)
    forest = sources.worldcover_forest(surface, cache)
    terrain = sources.copernicus_surface(surface, cache)
    terrain_label = "Copernicus 30 m"
    terrain_note = (
        "Teren: Copernicus DEM GLO-30, 30 m; zawiera część wysokości lasu i zabudowy, "
        "więc może zawyżać przeszkody"
    )
    if terrain_source != "copernicus":
        try:
            terrain = sources.blend_terrain(sources.gugik_terrain(surface, cache), terrain)
            terrain_label, terrain_note = GUGIK_LABEL, GUGIK_NOTE
        except sources.SourceError as error:
            if terrain_source == "gugik":
                raise
            print(f"Uwaga: {error}\nUżywam Copernicus DEM.", flush=True)

    print("Budynki i ludność…", flush=True)
    archive = next(a for a in load_manifest(manifest_path)["archives"] if a["role"] == "derived")
    v11 = {
        name: sources.fetch_zip_member(
            archive["url"], archive["size_bytes"], f"/{name}_V11.gpkg", cache / f"{name}_V11.gpkg"
        )
        for name in ("building_population", "grid_residual_population")
    }
    buildings = pyogrio.read_dataframe(
        v11["building_population"], bbox=surface.bounds, columns=["area_m2", "pop_night"]
    )
    bx, by = buildings.geometry.x.to_numpy(), buildings.geometry.y.to_numpy()
    built = built_share(surface, bx, by, buildings.area_m2.to_numpy())
    residual = pyogrio.read_dataframe(
        v11["grid_residual_population"], bbox=grid.bounds, columns=["pop_night"]
    )
    population = add_points(grid, bx, by, buildings.pop_night.to_numpy())
    if not residual.empty:
        population += add_points(
            grid, residual.geometry.x.to_numpy(), residual.geometry.y.to_numpy(),
            residual.pop_night.to_numpy(),
        )
    population[gmina == 0] = 0

    v10 = sources.warp_to_grid(
        [data_root / "rasters/coverage-class-v10.cog.tif"], grid, Resampling.nearest
    )
    sirens = _sirens(_inventory(data_root, layers, corrections), powiat.buffer(BUFFER_M), powiat)
    _rename_by_place(sirens, gminy)
    dataset = Dataset(
        meta={
            "teryt": dataset_code(codes),
            "nazwa": powiaty[0]["nazwa"] if len(powiaty) == 1 else name or area_name(powiaty),
            "obszar": name or area_name(powiaty),
            "powiaty": powiaty,
            "terrain": terrain_label,
            "created": datetime.now(UTC).date().isoformat(),
            "gminy": [
                {"teryt": r.teryt_gmi, "nazwa": r.gmina} for r in gminy.itertuples()
            ],
            "sources": [
                "Syreny: inwentaryzacja KG PSP, wydanie 2026.05 (V9)",
                *_corrections_note(sirens),
                terrain_note,
                "Las: ESA WorldCover 2021 v200, 10 m, tylko zwarte kompleksy",
                "Zabudowa: OpenStreetMap (ODbL), warstwa V11",
                "Ludność: GUS NSP 2021, rozdzielona na budynki w modelu V11",
                "Granice: PRG, GUGiK",
            ],
        },
        grid=grid, surface_grid=surface, terrain=terrain, forest=forest, built=built,
        gmina=gmina, population=population, v10_class=np.nan_to_num(v10).astype(np.uint8),
        sirens=sirens, proposals=_rename_by_place(_proposals(layers, codes), gminy), boundary=_boundary(gminy),
    )
    save_dataset(dataset, output)
    return {
        "output": str(output),
        "obszar": dataset.meta["obszar"],
        "sirens": len(sirens),
        "sirens_in_powiat": sum(s["in_powiat"] for s in sirens),
        "proposals": len(dataset.proposals),
        "population": round(float(population.sum())),
        "terrain": terrain_note,
        "terrain_range_m": [round(float(terrain.min())), round(float(terrain.max()))],
    }


def replace_sirens(root: Path, data_root: Path, corrections: Path | None = CORRECTIONS) -> dict[str, Any]:
    """Odtwarza syreny gotowego zestawu z wydania i poprawek lokalnych; reszta danych bez zmian."""
    dataset = load_dataset(root)
    layers = data_root / "layers/soia-quickstart.gpkg"
    gminy = load_area(layers, powiat_codes(dataset.meta))
    powiat = gminy.union_all()
    before = {siren["nr_ref"]: siren for siren in dataset.sirens}
    dataset.sirens = _rename_by_place(
        _sirens(_inventory(data_root, layers, corrections), powiat.buffer(BUFFER_M), powiat), gminy
    )
    after = {siren["nr_ref"]: siren for siren in dataset.sirens}
    listed = [s for s in dataset.meta["sources"] if not s.startswith(CORRECTIONS_NOTE)]
    place = next((i + 1 for i, s in enumerate(listed) if s.startswith("Syreny:")), 0)
    dataset.meta["sources"] = [*listed[:place], *_corrections_note(dataset.sirens), *listed[place:]]
    dataset.meta["created"] = datetime.now(UTC).date().isoformat()
    save_dataset(dataset, root)
    return {
        "output": str(root), "syreny": len(after),
        "dodane": sorted(after.keys() - before.keys()), "usuniete": sorted(before.keys() - after.keys()),
        "zmienione": sorted(ref for ref in after.keys() & before.keys() if after[ref] != before[ref]),
    }


def check_sources(root: Path, cache: Path) -> dict[str, Any]:
    """Próba GUGiK na wycinku 2 km w środku powiatu, bez zmiany danych."""
    dataset = load_dataset(root)
    grid = dataset.surface_grid
    rows, cols = np.nonzero(dataset.gmina)
    x = dataset.grid.x0 + float(np.median(cols)) * dataset.grid.cell
    y = dataset.grid.y0 - float(np.median(rows)) * dataset.grid.cell
    row, col = grid.index(x, y)
    n = round(2000 / grid.cell)
    probe = Grid(grid.x0 + col * grid.cell, grid.y0 - row * grid.cell, grid.cell, n, n)
    nmt = sources.gugik_terrain(probe, cache / "proba")
    # Po podmianie terenu różnica jest bliska zera.
    difference = nmt - dataset.terrain[row : row + n, col : col + n]
    if not np.isfinite(difference).any():
        raise sources.SourceError("NMT GUGiK nie zwrócił danych w środku powiatu")
    median = float(np.nanmedian(difference))
    return {
        "nmt": "ok" if abs(median) < 30 else "podejrzana wysokość",
        "pokrycie_procent": round(float(np.isfinite(nmt).mean()) * 100, 1),
        "wysokosc_m": [round(float(np.nanmin(nmt)), 1), round(float(np.nanmax(nmt)), 1)],
        "roznica_do_obecnego_terenu_m": round(median, 1),
        "obecny_teren": dataset.meta["terrain"],
        "bdot10k": {
            code: sources.bdot10k_status(code) for code in powiat_codes(dataset.meta)
        },
    }


def _powiat_masks(dataset: Dataset) -> dict[str, np.ndarray]:
    """Maska każdego powiatu zestawu na siatce odbiorników."""
    codes = powiat_codes(dataset.meta)
    if len(codes) == 1:
        return {codes[0]: dataset.mask}
    owner = [""] + [gmina["teryt"][:4] for gmina in dataset.meta["gminy"]]
    return {code: np.array([o == code for o in owner])[dataset.gmina] for code in codes}


def _on_surface(dataset: Dataset, area: np.ndarray) -> np.ndarray:
    """Maska z siatki odbiorników przeniesiona na siatkę pokrycia terenu."""
    grid, surface = dataset.grid, dataset.surface_grid
    ys = surface.y0 - (np.arange(surface.rows) + 0.5) * surface.cell
    xs = surface.x0 + (np.arange(surface.cols) + 0.5) * surface.cell
    rows = ((grid.y0 - ys) // grid.cell).astype(np.int64)
    cols = ((xs - grid.x0) // grid.cell).astype(np.int64)
    r = np.flatnonzero((rows >= 0) & (rows < grid.rows))
    c = np.flatnonzero((cols >= 0) & (cols < grid.cols))
    mask = np.zeros(surface.shape, dtype=bool)
    mask[np.ix_(r, c)] = area[np.ix_(rows[r], cols[c])]
    return mask


def replace_cover(root: Path, cache: Path) -> dict[str, Any]:
    """Podmienia las i zabudowę w powiatach zestawu na BDOT10k; bufor i reszta danych bez zmian."""
    dataset = load_dataset(root)
    surface = dataset.surface_grid
    trees, buildings = sources.bdot10k_layers(powiat_codes(dataset.meta), cache)
    if trees.empty or buildings.empty:
        raise sources.SourceError("BDOT10k: pusta warstwa lasu lub budynków; dane bez zmian")
    inside = _on_surface(dataset, dataset.mask)
    forest = features.rasterize(
        ((geometry, 1) for geometry in trees.geometry), out_shape=surface.shape,
        transform=from_origin(surface.x0, surface.y0, surface.cell, surface.cell),
        fill=0, dtype="uint8",
    )
    centres = buildings.geometry.centroid
    built = built_share(
        surface, centres.x.to_numpy(), centres.y.to_numpy(), buildings.area.to_numpy()
    )
    ratio = {}
    for code, area in _powiat_masks(dataset).items():
        part = _on_surface(dataset, area)
        before, after = (float(layer[part].sum()) for layer in (dataset.built, built))
        # Paczka innego powiatu albo ucięta różni się od obecnej zabudowy wielokrotnie.
        if after == 0 or (before > 0 and not 0.5 <= after / before <= 2):
            raise sources.SourceError(
                f"BDOT10k: zabudowa nie pasuje do powiatu {code}; dane bez zmian"
            )
        ratio[code] = round(after / before, 3) if before else None

    def forest_km2() -> float:
        return round(float(dataset.forest[inside].sum()) * surface.cell**2 / 1e6, 1)

    forest_before = forest_km2()
    dataset.forest = np.where(inside, forest, dataset.forest).astype(np.uint8)
    dataset.built = np.where(inside, built, dataset.built).astype(np.uint8)
    dataset.meta["sources"] = [
        next((note for prefix, note in COVER_NOTES.items() if item.startswith(prefix)), item)
        for item in dataset.meta["sources"]
    ]
    dataset.meta["created"] = datetime.now(UTC).date().isoformat()
    save_dataset(dataset, root)
    return {
        "output": str(root),
        "las_km2": {"przed": forest_before, "po": forest_km2()},
        "budynki": len(buildings),
        "zabudowa_po_do_przed": ratio,
    }


# Budynki BDOT10k, na których syrena bywa montowana, od najbardziej typowych.
MOUNT_KINDS = (
    "straż pożarna", "urząd gminy", "urząd miasta", "urząd miasta i gminy",
    "starostwo powiatowe", "inny urząd administracji publicznej", "policja",
    "szkoła podstawowa", "szkoła ponadpodstawowa", "szkoła wyższa", "przedszkole", "żłobek",
    "dom kultury", "biblioteka", "hala sportowa", "sala gimnastyczna", "klub sportowy",
    "placówka ochrony zdrowia", "szpital", "dom opieki społecznej", "dworzec kolejowy",
    "dworzec autobusowy",
)
SITE_SPACING_M = 100.0
# Obiekty zamieszkania zbiorowego (kategoria ZL V i podobne), od największych do najmniejszych.
LODGING_KINDS = (
    "hotel", "sanatorium", "ośrodek szkoleniowo-wypoczynkowy", "dom studencki",
    "internat lub bursa szkolna", "schronisko turystyczne", "dom wypoczynkowy", "pensjonat",
    "zajazd", "dom rekolekcyjny", "dom dziecka", "placówka opiekuńczo-wychowawcza",
)
LODGING_SPACING_M = 200.0
LODGING_MIN_M2 = 200.0   # mniejsze budynki to zwykle domki i kwatery prywatne


def _lodging_sites(buildings: gpd.GeoDataFrame, public: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hotele, pensjonaty i internaty tam, gdzie w pobliżu nie ma budynku publicznego."""
    return _building_sites(
        buildings[buildings.area >= LODGING_MIN_M2], LODGING_KINDS, LODGING_SPACING_M, "zl", public)


def _public_sites(buildings: gpd.GeoDataFrame) -> list[dict[str, Any]]:
    return _building_sites(buildings, MOUNT_KINDS, SITE_SPACING_M, "bdot10k")


def _building_sites(
    buildings: gpd.GeoDataFrame, kinds: Sequence[str], spacing: float, source: str,
    taken: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Jedno miejsce na `spacing` metrów: zostaje najbardziej typowy i największy budynek."""

    def rank(value: Any) -> int:
        # Budynek z kilkoma funkcjami ma w GML listę; liczy się najbardziej typowa z nich.
        names = [value] if isinstance(value, str) else [] if value is None else list(value)
        return min((kinds.index(n) for n in names if n in kinds), default=-1)

    ranks = buildings["funkcjaSzczegolowaBudynku"].map(rank)
    frame, ranks = buildings[ranks >= 0], ranks[ranks >= 0]
    centres = frame.geometry.representative_point()
    rows = sorted(
        (int(kind), -area, x, y)
        for kind, area, x, y in zip(ranks, frame.area, centres.x, centres.y, strict=True)
    )
    kept: list[dict[str, Any]] = []
    for kind, _, x, y in rows:
        if all(math.hypot(x - s["x"], y - s["y"]) >= spacing for s in (*taken, *kept)):
            kept.append({
                "id": f"B{x:.0f}-{y:.0f}", "x": round(x, 1), "y": round(y, 1),
                "kind": kinds[kind], "source": source,
            })
    return kept


def _v10_loss(dataset: Dataset, frames: dict[str, Any]) -> np.ndarray:
    """Kary V10 z BDOT10k na siatce powiatu, w 0,1 dB."""
    grid = national.national_grid(dataset.grid)
    fine = Grid(grid.x0, grid.y0, 10.0, grid.rows * 10, grid.cols * 10)
    transform = from_origin(fine.x0, fine.y0, fine.cell, fine.cell)
    values, shapes = [0.0], []
    for layer, kinds in national.COVER_LOSS_DB.items():
        frame = frames.get(layer)
        if frame is None:
            continue
        names = frame["rodzaj"] if "rodzaj" in frame else [None] * len(frame)
        for geometry, name in zip(frame.geometry, names, strict=True):
            loss = kinds.get(name, kinds.get("*"))
            if loss is None:
                raise sources.SourceError(f"BDOT10k {layer}: nieznany rodzaj {name}")
            if loss not in values[1:]:
                values.append(loss)
            shapes.append((geometry, values.index(loss, 1)))
    classes = features.rasterize(
        shapes, out_shape=fine.shape, transform=transform, fill=0, dtype="uint8"
    )
    loss_db = national.dominant_loss(classes, values, 10)
    touched = features.rasterize(
        ((geometry, 1) for geometry in sources.standing(frames["OT_BUBD_A"]).geometry),
        out_shape=grid.shape, all_touched=True, fill=0, dtype="uint8",
        transform=from_origin(grid.x0, grid.y0, grid.cell, grid.cell),
    )
    loss_db += touched * national.BUILDING_LOSS_DB
    return national.refine(dataset.grid, np.round(loss_db * 10).astype(np.uint8))


def add_national_models(root: Path, cache: Path, manifest_path: Path) -> dict[str, Any]:
    """Dodaje dane do V10 z BDOT10k, V13 i doboru miejsc; reszta zestawu bez zmian."""
    dataset = load_dataset(root)
    grid = dataset.grid
    layers = {name: ["rodzaj"] for name in national.COVER_LOSS_DB}
    layers["OT_BUBD_A"] = ["kategoriaIstnienia", "funkcjaSzczegolowaBudynku"]
    frames = sources.bdot10k_frames(
        powiat_codes(dataset.meta), cache, layers, required=("OT_BUBD_A", "OT_PTZB_A")
    )
    dataset.v10_loss = _v10_loss(dataset, frames)

    archive = next(a for a in load_manifest(manifest_path)["archives"] if a["role"] == "derived")

    def member(suffix: str) -> Path:
        return sources.fetch_zip_member(
            archive["url"], archive["size_bytes"], suffix, cache / suffix.split("/")[-1]
        )

    risk = sources.warp_to_grid(
        [member("/riskzone_class_V12_100m.tif")], grid, Resampling.nearest
    )
    dataset.risk = np.nan_to_num(risk).astype(np.uint8)
    mounts = pyogrio.read_dataframe(
        member("/candidate_mount_sites_PL_2180.gpkg"), bbox=grid.bounds, columns=["osm_id", "bldg"]
    )
    national_sites = [
        {"id": f"O{row.osm_id}", "x": round(row.geometry.x, 1), "y": round(row.geometry.y, 1),
         "kind": row.bldg, "source": "osm"}
        for row in mounts.itertuples()
    ]
    buildings = sources.standing(frames["OT_BUBD_A"])
    public = _public_sites(buildings)
    dataset.sites = [
        site for site in national_sites + public + _lodging_sites(buildings, public)
        if (cell := grid.index(site["x"], site["y"])) and dataset.gmina[cell]
    ]
    kinds = ("V10 z BDOT10k:", "Strefy powodziowe:")
    dataset.meta["sources"] = [
        item for item in dataset.meta["sources"] if not item.startswith(kinds)
    ] + [
        "V10 z BDOT10k: metoda krajowa V10, kary według pokrycia i budynków BDOT10k (GUGiK)",
        "Strefy powodziowe: ISOK MZP/MRP, raster V12 z wydania 2026.05",
    ]
    save_dataset(dataset, root)
    count = {name: sum(s["source"] == name for s in dataset.sites) for name in ("osm", "bdot10k", "zl")}
    return {
        "output": str(root), "miejsca": count,
        "ludnosc_w_strefie": round(float(dataset.population[dataset.risk > 0].sum())),
    }


def add_noise(root: Path, cache: Path) -> dict[str, Any]:
    """Dodaje rodzaj hałasu tła z BDOT10k; reszta zestawu bez zmian."""
    dataset = load_dataset(root)
    frames = sources.bdot10k_frames(
        powiat_codes(dataset.meta), cache, noise.LAYERS, required=("OT_PTZB_A", "OT_SKJZ_L")
    )
    try:
        classes = noise.classify(dataset.grid, frames)
    except ValueError as error:
        raise sources.SourceError(str(error)) from error
    dataset.noise = np.where(dataset.mask, classes, 0).astype(np.uint8)
    label = "Hałas tła:"
    dataset.meta["sources"] = [
        item for item in dataset.meta["sources"] if not item.startswith(label)
    ] + [f"{label} rodzaj terenu i klasy dróg z BDOT10k (GUGiK), poziomy przyjęte jako założenie"]
    save_dataset(dataset, root)
    return {
        "output": str(root),
        "ludnosc_wedlug_tla": {
            name: round(float(dataset.population[dataset.noise == i].sum()))
            for i, (name, _) in enumerate(noise.CLASSES, 1)
        },
    }


def replace_terrain(root: Path, cache: Path) -> dict[str, Any]:
    """Podmienia teren gotowego zestawu na NMT GUGiK; reszta danych bez zmian."""
    dataset = load_dataset(root)
    if dataset.meta["terrain"] == GUGIK_LABEL:
        return {"output": str(root), "terrain": GUGIK_LABEL, "zmiana": "brak, teren już podmieniony"}
    nmt = sources.gugik_terrain(dataset.surface_grid, cache)
    inside = np.isfinite(nmt)
    # Powiat musi być pokryty w całości; ubytki są dopuszczalne tylko w buforze za granicą.
    grid, surface = dataset.grid, dataset.surface_grid
    covered = {}
    for code, area in _powiat_masks(dataset).items():
        rows, cols = np.nonzero(area)
        r = ((surface.y0 - (grid.y0 - (rows + 0.5) * grid.cell)) // surface.cell).astype(int)
        c = ((grid.x0 + (cols + 0.5) * grid.cell - surface.x0) // surface.cell).astype(int)
        covered[code] = float(inside[r, c].mean())
        if covered[code] < 0.99:
            raise sources.SourceError(
                f"NMT GUGiK pokrywa tylko {covered[code]:.1%} powiatu {code}; dane bez zmian"
            )
    before = dataset.terrain
    dataset.terrain = sources.blend_terrain(nmt, before)
    dataset.meta["terrain"] = GUGIK_LABEL
    dataset.meta["sources"] = [
        GUGIK_NOTE if item.startswith("Teren:") else item for item in dataset.meta["sources"]
    ]
    dataset.meta["created"] = datetime.now(UTC).date().isoformat()
    save_dataset(dataset, root)
    change = (dataset.terrain - before)[inside]
    return {
        "output": str(root),
        "terrain": GUGIK_LABEL,
        "pokrycie_powiatu": {code: round(share, 4) for code, share in covered.items()},
        "zmiana_wysokosci_m": {
            f"p{q}": round(float(np.percentile(change, q)), 1) for q in (5, 50, 95)
        },
    }
