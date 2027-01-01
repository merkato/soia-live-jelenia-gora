"""Przeliczanie scenariuszy: suma zasięgów syren, ludność, porównanie z bazą."""

from __future__ import annotations

import hashlib
import io
import json
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numba import njit
from PIL import Image
from pyproj import Transformer

from soia.inventory import InventoryUpdateError

from . import national, noise, placement
from .acoustics import (
    AcousticParams,
    Footprint,
    compute_footprint,
    decode_level,
    encode_level,
    profile_for_power,
)
from .dataset import Dataset

# Pula wątków Numby nie jest reentrantna, a żądania HTTP i silniki różnych obszarów są współbieżne.
_COMPUTE = threading.Lock()

THRESHOLDS = (65, 70, 75)
FOOTPRINT_CACHE = 2000
SCENARIO_CACHE = 24
REACH_CACHE = 3000
MAX_DEVICES = 30
NEW_KIND = "cyfrowa"  # rodzaj dodanej syreny, gdy go nie podano
NEW_HEIGHT_M = 12.0  # wysokość montażu proponowanych syren, źródła jej nie podają
EDITABLE = ("lat", "lon", "moc_w", "wysokosc_nad_terenem_m", "rodzaj_syreny")


@njit(cache=True, nogil=True)
def _merge(best, count, levels, row0, col0, threshold):
    for r in range(levels.shape[0]):
        for c in range(levels.shape[1]):
            v = levels[r, c]
            if v > best[row0 + r, col0 + c]:
                best[row0 + r, col0 + c] = v
            if v >= threshold:
                count[row0 + r, col0 + c] += 1


@njit(cache=True, nogil=True)
def _exclusive(count, levels, population, row0, col0, threshold):
    total = 0.0
    for r in range(levels.shape[0]):
        for c in range(levels.shape[1]):
            if levels[r, c] >= threshold and count[row0 + r, col0 + c] == 1:
                total += population[row0 + r, col0 + c]
    return total


def is_digital(siren: dict[str, Any]) -> bool:
    return "cyfr" in (siren.get("rodzaj_syreny") or "").lower()


@dataclass
class Result:
    key: str
    best: np.ndarray
    voice: np.ndarray  # najgłośniejsza syrena cyfrowa, bo tylko taka nada komunikat głosowy
    count: np.ndarray
    summary: dict[str, Any]
    active: list[dict[str, Any]]


def in_use(operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Zmiany bez planowanych syren, które użytkownik wyłączył na próbę."""
    return [op for op in operations if op["operation"] != "add" or op.get("active") is not False]


class Engine:
    def __init__(self, dataset: Dataset, params: AcousticParams | None = None):
        self.data = dataset
        self.params = params or AcousticParams()
        self.mask = dataset.mask
        self.codes = {t: encode_level(t) for t in THRESHOLDS}
        self._to_2180 = Transformer.from_crs(4326, 2180, always_xy=True)
        self._footprints: OrderedDict[tuple, Footprint] = OrderedDict()
        self._results: OrderedDict[str, Result] = OrderedDict()
        self._compute_lock = _COMPUTE
        self._cache_lock = threading.Lock()
        self.by_ref = {siren["nr_ref"]: siren for siren in dataset.sirens}
        self.bounds, self._pixel_index = self._web_mercator_index()
        self.v10_population = self._population_by_class(
            {t: dataset.v10_class >= t for t in THRESHOLDS}
        )
        self._to_4326 = Transformer.from_crs(2180, 4326, always_xy=True)
        self._reach: dict[int, dict[str, np.ndarray]] = {}
        self._placement_lock = threading.Lock()
        self._v10_cache: tuple[str, np.ndarray] | None = None
        self.baseline = self.evaluate([])

    # -- zasięgi pojedynczych syren -------------------------------------------------

    def project(self, lon: float, lat: float) -> tuple[float, float]:
        return self._to_2180.transform(lon, lat)

    def footprint(self, siren: dict[str, Any]) -> Footprint:
        x, y = self.project(float(siren["lon"]), float(siren["lat"]))
        height = float(siren["wysokosc_nad_terenem_m"])
        key = (round(x, 1), round(y, 1), height, profile_for_power(float(siren["moc_w"])))
        with self._cache_lock:
            if key in self._footprints:
                self._footprints.move_to_end(key)
                return self._footprints[key]
        with self._compute_lock:
            footprint = compute_footprint(
                x=x, y=y, height_m=height, power_w=key[3],
                terrain=self.data.terrain, forest=self.data.forest, built=self.data.built,
                terrain_origin=self.data.surface_grid.origin,
                terrain_cell=self.data.surface_grid.cell,
                mask=self.mask, grid_origin=self.data.grid.origin,
                grid_cell=self.data.grid.cell, params=self.params,
            )
        with self._cache_lock:
            self._footprints[key] = footprint
            while len(self._footprints) > FOOTPRINT_CACHE:
                self._footprints.popitem(last=False)
        return footprint

    # -- scenariusze ----------------------------------------------------------------

    def gmina_at(self, lon: float, lat: float) -> dict[str, str] | None:
        cell = self.data.grid.index(*self.project(lon, lat))
        code = int(self.data.gmina[cell]) if cell else 0
        return self.data.meta["gminy"][code - 1] if code else None

    def apply(self, operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Nakłada operacje add/update/disable i zwraca aktywne syreny scenariusza."""
        active = {ref: siren for ref, siren in self.by_ref.items()}
        seen: set[str] = set()
        for op in operations:
            ref = op["nr_ref"]
            if ref in seen:
                raise InventoryUpdateError(f"{ref}: więcej niż jedna operacja")
            seen.add(ref)
            if op["operation"] == "add":
                if ref in self.by_ref:
                    raise InventoryUpdateError(f"{ref}: rekord już istnieje")
                missing = [name for name in EDITABLE[:4] if op.get(name) is None]
                if missing:
                    raise InventoryUpdateError(f"{ref}: brak pól {', '.join(missing)}")
                if self.gmina_at(op["lon"], op["lat"]) is None:
                    raise InventoryUpdateError(f"{ref}: lokalizacja poza obszarem modelu")
                if op.get("active") is not False:   # wyłączona planowana syrena zostaje tylko na liście
                    active[ref] = {**op, "rodzaj_syreny": op.get("rodzaj_syreny") or NEW_KIND}
            elif ref not in self.by_ref:
                raise InventoryUpdateError(f"{ref}: rekord nie istnieje")
            elif op["operation"] == "disable":
                del active[ref]
            else:
                changes = {k: op[k] for k in EDITABLE if op.get(k) is not None}
                if not changes:
                    raise InventoryUpdateError(f"{ref}: update nie zawiera zmian")
                active[ref] = {**self.by_ref[ref], **changes}
                x, y = self.project(float(active[ref]["lon"]), float(active[ref]["lat"]))
                if self.data.surface_grid.index(x, y) is None:
                    raise InventoryUpdateError(f"{ref}: lokalizacja poza obszarem danych")
        return list(active.values())

    @staticmethod
    def scenario_key(operations: list[dict[str, Any]]) -> str:
        fields = ("operation", "nr_ref", *EDITABLE)
        rows = [
            {**op, "rodzaj_syreny": op.get("rodzaj_syreny") or NEW_KIND}
            if op["operation"] == "add" else op for op in in_use(operations)
        ]
        normal = sorted([str(op.get(f)) for f in fields] for op in rows)
        return hashlib.sha256(json.dumps(normal).encode()).hexdigest()[:20]

    def evaluate(self, operations: list[dict[str, Any]]) -> Result:
        key = self.scenario_key(operations)
        cached = self.result(key)
        if cached:
            return cached
        active = self.apply(operations)
        threshold = self.codes[THRESHOLDS[0]]
        best = np.zeros(self.data.grid.shape, dtype=np.uint8)
        voice = np.zeros(self.data.grid.shape, dtype=np.uint8)
        count = np.zeros(self.data.grid.shape, dtype=np.uint16)
        footprints = [(siren["nr_ref"], self.footprint(siren)) for siren in active]
        for siren, (_, fp) in zip(active, footprints, strict=True):
            _merge(best, count, fp.levels, fp.row0, fp.col0, threshold)
            if is_digital(siren):
                rows, cols = fp.levels.shape
                window = voice[fp.row0 : fp.row0 + rows, fp.col0 : fp.col0 + cols]
                np.maximum(window, fp.levels, out=window)
        only = {
            ref: round(_exclusive(
                count, fp.levels, self.data.population, fp.row0, fp.col0, threshold
            ))
            for ref, fp in footprints
        }
        population = self._population_rows({
            **{f"ge{t}": best >= self.codes[t] for t in THRESHOLDS},
            **{f"voice{t}": voice >= self.codes[t] for t in THRESHOLDS},
        })
        base = getattr(self, "baseline", None)
        v10_bdot = None
        if self.data.v10_loss is not None:
            levels = national.refine(self.data.grid, self.v10_levels(key, active))
            v10_bdot = self._population_by_class({t: levels >= t for t in THRESHOLDS})[0]
        summary = {
            "v10_bdot": v10_bdot,
            "key": key,
            "active_sirens": len(active),
            "population": population,
            "baseline": base.summary["population"] if base else population,
            "only_covered_by": only,
        }
        result = Result(key, best, voice, count, summary, active)
        with self._cache_lock:
            self._results[key] = result
            while len(self._results) > SCENARIO_CACHE:
                self._results.popitem(last=False)
        return result

    def result(self, key: str) -> Result | None:
        base = getattr(self, "baseline", None)
        if base and key == base.key:
            return base
        with self._cache_lock:
            if key in self._results:
                self._results.move_to_end(key)
                return self._results[key]
        return None

    # -- hałas tła ---------------------------------------------------------------------

    def required(self, background: Sequence[float] | None = None) -> np.ndarray:
        """Najniższy poziom o 15 dB wyższy od tła, w kodach zasięgu."""
        if self.data.noise is None:
            raise KeyError("noise")
        return noise.required_codes(self.data.noise, background or noise.DEFAULTS)

    def summary(self, result: Result, background: Sequence[float] | None = None) -> dict[str, Any]:
        """Podsumowanie scenariusza z ludnością, która słyszy syrenę ponad hałasem tła."""
        if self.data.noise is None:
            return result.summary
        required = self.required(background)

        def rows(item: Result) -> list[dict[str, Any]]:
            heard = self._population_rows({
                "audible": item.best >= required, "voice_audible": item.voice >= required,
            })
            return [{**a, **b} for a, b in zip(item.summary["population"], heard, strict=True)]
        population = rows(result)
        return {
            **result.summary, "population": population,
            "baseline": population if result is self.baseline else rows(self.baseline),
        }

    def _population_by_class(self, covered: dict[int, np.ndarray]) -> list[dict[str, Any]]:
        return self._population_rows({f"ge{t}": mask for t, mask in covered.items()})

    def _population_rows(self, covered: dict[str, np.ndarray]) -> list[dict[str, Any]]:
        """Ludność w całym obszarze (pierwszy wiersz) i w gminach, dla każdej z podanych masek."""
        gminy = self.data.meta["gminy"]
        zones = self.data.gmina.ravel()
        pop = self.data.population.ravel()
        size = len(gminy) + 1

        def zonal(mask: np.ndarray | None) -> np.ndarray:
            weights = pop if mask is None else pop * mask.ravel()
            return np.bincount(zones, weights=weights, minlength=size)[1:]

        columns = {"total": zonal(None), **{name: zonal(m) for name, m in covered.items()}}
        rows = [
            {**gmina, **{name: round(float(values[i])) for name, values in columns.items()}}
            for i, gmina in enumerate(gminy)
        ]
        powiat = {name: round(float(values.sum())) for name, values in columns.items()}
        return [{"teryt": self.data.meta["teryt"], "nazwa": self.data.meta["nazwa"], **powiat}, *rows]

    # -- metody krajowe i dobór miejsc --------------------------------------------------

    def v10_levels(self, key: str, active: list[dict[str, Any]]) -> np.ndarray:
        """Poziom V10 z karami BDOT10k dla syren scenariusza, na siatce 100 m."""
        if self.data.v10_loss is None:
            raise KeyError("v10bdot")
        with self._cache_lock:
            if self._v10_cache and self._v10_cache[0] == key:
                return self._v10_cache[1]
        step = int(national.V10_CELL_M / self.data.grid.cell)
        points = [(*self.project(float(s["lon"]), float(s["lat"])), float(s["moc_w"]))
                  for s in active]
        levels = national.v10_levels(
            self.data.grid, self.data.v10_loss[::step, ::step] / 10.0, points, THRESHOLDS[0]
        )
        with self._cache_lock:
            self._v10_cache = (key, levels)
        return levels

    def _covered_people(self, x: float, y: float, power: int, index: np.ndarray) -> np.ndarray:
        """Numery zaludnionych komórek w zasięgu nowej syreny (bez pamięci zasięgów)."""
        with self._compute_lock:
            fp = compute_footprint(
                x=x, y=y, height_m=NEW_HEIGHT_M, power_w=power,
                terrain=self.data.terrain, forest=self.data.forest, built=self.data.built,
                terrain_origin=self.data.surface_grid.origin,
                terrain_cell=self.data.surface_grid.cell,
                mask=self.mask, grid_origin=self.data.grid.origin,
                grid_cell=self.data.grid.cell, params=self.params,
            )
        rows, cols = fp.levels.shape
        window = index[fp.row0 : fp.row0 + rows, fp.col0 : fp.col0 + cols]
        found = window[fp.levels >= self.codes[THRESHOLDS[0]]]
        return found[found >= 0]

    def _proposal(self, ref: str, x: float, y: float, power: int, people: float,
                  **extra: Any) -> dict[str, Any] | None:
        lon, lat = self._to_4326.transform(x, y)
        lat, lon = round(lat, 6), round(lon, 6)
        gmina = self.gmina_at(lon, lat)
        if gmina is None:
            return None
        return {
            "nr_ref": ref, "lat": lat, "lon": lon, "moc_w": float(power),
            "wysokosc_nad_terenem_m": NEW_HEIGHT_M, "gmina": gmina["nazwa"],
            "new_population": round(people, 1), **extra,
        }

    def place(self, operations: list[dict[str, Any]], mode: str, power: int,
              count: int, masts: bool = True, lodging: bool = False) -> dict[str, Any]:
        """Propozycje nowych syren: wierne V13 albo dobór dla wszystkich mieszkańców."""
        if self.data.v10_loss is None or self.data.risk is None:
            raise InventoryUpdateError("Brak danych do doboru miejsc; uruchom: soia live models")
        if mode == "v13":
            return self._place_v13(operations, count)
        return self._place_all(operations, profile_for_power(power), count, masts, lodging)

    def _place_v13(self, operations: list[dict[str, Any]], count: int) -> dict[str, Any]:
        levels = self.v10_levels(self.scenario_key(operations), self.apply(operations))
        gaps = national.find_gaps(
            self.data.grid, levels, self.data.risk, self.data.population, self.data.gmina
        )
        sites = [site for site in self.data.sites if site["source"] == "osm"]
        rows = national.v13_candidates(gaps, sites)
        proposals = []
        for row in rows:
            gap, site = row["gap"], row["site"]
            item = self._proposal(
                f"V13-{gap['x']:.0f}-{gap['y']:.0f}", row["x"], row["y"], row["power"],
                gap["population"], place=site["kind"] if site else "punkt w luce, brak budynku",
                score=row["score"], action=row["action"],
            )
            if item and len(proposals) < count:
                proposals.append(item)
        return {
            "mode": "v13", "proposals": proposals, "available": len(rows),
            "uncovered": round(sum(gap["population"] for gap in gaps)),
        }

    def _place_all(self, operations: list[dict[str, Any]], power: int,
                   count: int, masts: bool, lodging: bool) -> dict[str, Any]:
        result = self.evaluate(operations)
        population = np.where(self.mask, self.data.population, 0)
        uncovered = np.where(result.best >= self.codes[THRESHOLDS[0]], 0, population)
        inhabited = population > 0
        sites = self._sites(uncovered, masts, lodging)
        reach = self._reach_of(sites, power, inhabited)
        chosen = placement.choose(reach, uncovered[inhabited], count)
        proposals = []
        for i, gain in chosen:
            site = sites[i]
            item = self._proposal(
                f"DOBOR-{site['id']}", site["x"], site["y"], power, gain, place=site["kind"]
            )
            if item:
                proposals.append(item)
        return {
            "mode": "all", "proposals": proposals, "available": len(sites),
            "uncovered": round(float(uncovered.sum())),
        }

    def _sites(self, uncovered: np.ndarray, masts: bool, lodging: bool) -> list[dict[str, Any]]:
        """Miejsca montażu: budynki publiczne, na życzenie także obiekty noclegowe i maszty."""
        def of(source: str) -> list[dict[str, Any]]:
            return [site for site in self.data.sites if site["source"] == source]
        public = of("bdot10k")
        # Maszty zależą tylko od budynków publicznych, więc obiekty noclegowe niczego nie zabierają.
        extra = placement.mast_sites(self.data.grid, uncovered, public) if masts else []
        return public + (of("zl") if lodging else []) + extra

    def _reach_of(self, sites: list[dict[str, Any]], power: int, inhabited: np.ndarray) -> list[np.ndarray]:
        index = np.full(inhabited.shape, -1, dtype=np.int32)
        index[inhabited] = np.arange(int(inhabited.sum()), dtype=np.int32)
        # Zasięgi miejsc zależą tylko od mocy, więc następne pytanie jest już szybkie.
        with self._placement_lock:
            known = self._reach.setdefault(power, {})
            if len(known) > REACH_CACHE:  # maszty zależą od scenariusza, więc ich przybywa
                known.clear()
            for site in sites:
                if site["id"] not in known:
                    known[site["id"]] = self._covered_people(site["x"], site["y"], power, index)
            return [known[site["id"]] for site in sites]

    def plan(self, operations: list[dict[str, Any]], devices: dict[int, int], scope: str = "",
             masts: bool = True, lodging: bool = False) -> dict[str, Any]:
        """Rozstawia określoną liczbę syren w gminie, powiecie albo całym obszarze.

        Liczą się mieszkańcy wskazanego terenu; miejsca montażu też muszą w nim leżeć.
        """
        if self.data.v10_loss is None or self.data.risk is None:
            raise InventoryUpdateError("Brak danych do doboru miejsc; uruchom: soia live models")
        powers = [profile_for_power(p) for p, n in devices.items() for _ in range(n)]
        if not 1 <= len(powers) <= MAX_DEVICES:
            raise InventoryUpdateError(f"Podaj od 1 do {MAX_DEVICES} syren")
        chosen = [g["teryt"].startswith(scope) for g in self.data.meta["gminy"]]
        if not any(chosen):
            raise InventoryUpdateError("Nie ma takiej gminy ani powiatu w tym obszarze")
        area = np.array([False, *chosen])[self.data.gmina]
        result = self.evaluate(operations)
        population = np.where(self.mask, self.data.population, 0)
        uncovered = np.where(result.best >= self.codes[THRESHOLDS[0]], 0, population)
        inside = np.where(area, uncovered, 0)
        sites = [
            site for site in self._sites(inside, masts, lodging)
            if (cell := self.data.grid.index(site["x"], site["y"])) and area[cell]
        ]
        inhabited = population > 0
        reach = {power: self._reach_of(sites, power, inhabited) for power in sorted(set(powers))}
        spots = placement.assign(reach, inside[inhabited], powers)
        left = np.where(area, 0, uncovered)[inhabited]
        before = float(left.sum())
        proposals = []
        for power, i, gain in spots:
            left[reach[power][i]] = 0
            site = sites[i]
            item = self._proposal(
                f"DOBOR-{site['id']}", site["x"], site["y"], power, gain, place=site["kind"]
            )
            if item:
                proposals.append(item)
        total = float(population[area].sum())
        covered = total - float(inside.sum())
        gained = sum(item["new_population"] for item in proposals)
        return {
            "mode": "plan", "proposals": proposals, "available": len(sites),
            "uncovered": round(float(inside.sum())), "total": round(total),
            "covered": round(covered), "covered_after": round(covered + gained),
            "outside": round(before - float(left.sum())), "unused": len(powers) - len(proposals),
        }

    # -- zapytanie punktowe -----------------------------------------------------------

    def point(self, lon: float, lat: float, operations: list[dict[str, Any]],
              background: Sequence[float] | None = None) -> dict[str, Any]:
        x, y = self.project(lon, lat)
        cell = self.data.grid.index(x, y)
        if cell is None or not self.mask[cell]:
            raise InventoryUpdateError("Punkt leży poza obszarem modelu")
        row, col = cell
        heard = []
        for siren in self.apply(operations):
            fp = self.footprint(siren)
            r, c = row - fp.row0, col - fp.col0
            if 0 <= r < fp.levels.shape[0] and 0 <= c < fp.levels.shape[1] and fp.levels[r, c]:
                sx, sy = self.project(float(siren["lon"]), float(siren["lat"]))
                heard.append({
                    "nr_ref": siren["nr_ref"],
                    "db": float(decode_level(fp.levels[r, c])),
                    "distance_m": round(float(np.hypot(sx - x, sy - y))),
                    "digital": is_digital(siren),
                })
        heard.sort(key=lambda item: -item["db"])
        surroundings = None
        if self.data.noise is not None:
            kind = int(self.data.noise[cell]) - 1
            level = (background or noise.DEFAULTS)[kind]
            surroundings = {
                "name": noise.CLASSES[kind][0], "db": level, "required": level + noise.MARGIN_DB,
            }
        surface = self.data.surface_grid.index(x, y)
        return {
            "gmina": self.gmina_at(lon, lat),
            "elevation_m": round(float(self.data.terrain[surface]), 1),
            "v10_class": int(self.data.v10_class[cell]),
            "noise": surroundings,
            "voice_db": next((item["db"] for item in heard if item["digital"]), None),
            "sirens": heard[:8],
        }

    # -- obrazy -------------------------------------------------------------------------

    def _web_mercator_index(self) -> tuple[list[list[float]], np.ndarray]:
        """Indeks komórki siatki dla każdego piksela obrazu w EPSG:3857."""
        grid = self.data.grid
        forward = Transformer.from_crs(2180, 3857, always_xy=True)
        minx, miny, maxx, maxy = forward.transform_bounds(*grid.bounds)
        lat = Transformer.from_crs(3857, 4326, always_xy=True)
        west, south = lat.transform(minx, miny)
        east, north = lat.transform(maxx, maxy)
        size = grid.cell / np.cos(np.radians((south + north) / 2))
        width, height = int((maxx - minx) / size), int((maxy - miny) / size)
        xs = minx + (np.arange(width) + 0.5) * (maxx - minx) / width
        ys = maxy - (np.arange(height) + 0.5) * (maxy - miny) / height
        px, py = Transformer.from_crs(3857, 2180, always_xy=True).transform(*np.meshgrid(xs, ys))
        cols = np.floor((px - grid.x0) / grid.cell).astype(np.int64)
        rows = np.floor((grid.y0 - py) / grid.cell).astype(np.int64)
        inside = (cols >= 0) & (cols < grid.cols) & (rows >= 0) & (rows < grid.rows)
        # Ostatni indeks wskazuje dodatkową, przezroczystą komórkę.
        index = np.where(inside, rows * grid.cols + cols, grid.rows * grid.cols)
        return [[south, west], [north, east]], index.astype(np.int32)

    def _png(self, classes: np.ndarray, colors: list[tuple[int, int, int, int]]) -> bytes:
        values = np.append(classes.ravel(), 0).astype(np.uint8)[self._pixel_index]
        image = Image.fromarray(values)
        image.putpalette([channel for color in colors for channel in color[:3]])
        buffer = io.BytesIO()
        image.save(
            buffer, format="PNG", compress_level=1,
            transparency=bytes(color[3] for color in colors),
        )
        return buffer.getvalue()

    def audible_classes(self, result: Result, background: Sequence[float] | None = None) -> np.ndarray:
        """1 = poza zasięgiem, 2 = co najmniej 65 dB(A), ale za cicho wobec tła, 3 = słychać."""
        heard = result.best >= self.required(background)
        classes = np.where(result.best >= self.codes[THRESHOLDS[0]], 2, 1).astype(np.uint8)
        classes[heard] = 3
        classes[~self.mask] = 0
        return classes

    def render(self, result: Result, layer: str, background: Sequence[float] | None = None) -> bytes:
        clear = (0, 0, 0, 0)
        outside = (120, 30, 40, 90)
        if layer in ("coverage", "voice", "v10", "v10bdot"):
            classes = np.zeros(self.data.grid.shape, np.uint8)
            classes[self.mask] = 1
            if layer == "v10bdot":
                levels = national.refine(self.data.grid, self.v10_levels(result.key, result.active))
            for i, t in enumerate(THRESHOLDS):
                hit = {
                    "coverage": lambda t=t: result.best >= self.codes[t],
                    "voice": lambda t=t: result.voice >= self.codes[t],
                    "v10": lambda t=t: self.data.v10_class >= t,
                    "v10bdot": lambda t=t: levels >= t,
                }[layer]()
                classes[hit & self.mask] = i + 2
            return self._png(classes, [
                clear, outside, (134, 182, 239, 130), (57, 135, 229, 140), (24, 79, 149, 150),
            ])
        if layer == "audible":
            return self._png(self.audible_classes(result, background), [
                clear, outside, (250, 178, 25, 170), (57, 135, 229, 140),
            ])
        if layer == "diff":
            t = self.codes[THRESHOLDS[0]]
            before, after = self.baseline.best >= t, result.best >= t
            classes = np.zeros(self.data.grid.shape, np.uint8)
            classes[before & after] = 1
            classes[self.mask & ~before & ~after] = 2
            classes[after & ~before] = 3
            classes[before & ~after] = 4
            return self._png(classes, [
                clear, (90, 100, 115, 45), (90, 100, 115, 110), (0, 131, 0, 190), (235, 104, 52, 200),
            ])
        if layer == "redundancy":
            classes = np.where(self.mask, np.minimum(result.count, 4) + 1, 0)
            return self._png(classes, [
                clear, outside, (250, 178, 25, 150), (134, 182, 239, 130),
                (57, 135, 229, 140), (24, 79, 149, 150),
            ])
        raise KeyError(layer)
