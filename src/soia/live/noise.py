"""Zakładany hałas tła według rodzaju terenu i kryterium „tło + 15 dB”.

Poziomy domyślne to założenia planistyczne, a nie pomiar. Punkty odniesienia: dopuszczalne
poziomy hałasu w dzień (Dz.U. 2014 poz. 112: 50 i 55 dB od źródeł innych niż drogi, 61 i 65 dB
od dróg) oraz typowe poziomy z dokumentu EPA 550/9-74-004 (poza miastem 35–50 dB, spokojne
przedmieścia około 50 dB, zwykłe przedmieścia około 55 dB).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
from rasterio import features
from rasterio.transform import from_origin

from .acoustics import encode_level
from .dataset import Grid

MARGIN_DB = 15.0  # PN-EN ISO 7731, za wytycznymi CNBOP-PIB z 2026 r.
# Dolna granica: tło + 15 dB nie może zejść poniżej 52 dB, bo ciszej model już nie liczy.
MIN_DB, MAX_DB = 40.0, 80.0
# Numer rodzaju to pozycja na liście, licząc od 1; 0 oznacza teren poza obszarem.
CLASSES: tuple[tuple[str, float], ...] = (
    ("Pola, łąki, lasy i wody", 45.0),
    ("Zabudowa jednorodzinna i rozproszona", 50.0),
    ("Zabudowa wielorodzinna i usługi", 55.0),
    ("Przemysł, składy i tereny techniczne", 60.0),
    ("Do 50 m od drogi zbiorczej", 60.0),
    ("Do 100 m od drogi głównej lub szybszej", 65.0),
)
DEFAULTS = tuple(level for _, level in CLASSES)
OPEN, HOUSES, CENTRE, INDUSTRY, COLLECTOR, MAIN = range(1, 7)
BUILT_KINDS = {
    "jednorodzinna": HOUSES, "pozostała zabudowa": HOUSES, "wielorodzinna": CENTRE,
    "handlowo-usługowa": CENTRE, "przemysłowo-składowa": INDUSTRY,
}
INDUSTRY_LAYERS = ("OT_PTNZ_A", "OT_PTWZ_A", "OT_PTSO_A")
ROAD_KINDS = {
    "droga zbiorcza": COLLECTOR, "droga główna": MAIN, "droga główna ruchu przyśpieszonego": MAIN,
    "droga ekspresowa": MAIN, "autostrada": MAIN,
}
ROAD_REACH_M = {COLLECTOR: 50.0, MAIN: 100.0}
LAYERS = {
    "OT_PTZB_A": ["rodzaj"], **{name: ["rodzaj"] for name in INDUSTRY_LAYERS},
    "OT_SKJZ_L": ["klasaDrogi"],
}


def classify(grid: Grid, frames: dict[str, Any]) -> np.ndarray:
    """Rodzaj tła w każdej komórce; drogi mają pierwszeństwo przed zabudową, główne przed zbiorczymi."""
    shapes: list[tuple[Any, int]] = []
    built = frames["OT_PTZB_A"]
    unknown = set(built["rodzaj"]) - set(BUILT_KINDS)
    if unknown:
        raise ValueError(f"BDOT10k OT_PTZB_A: nieznany rodzaj {', '.join(map(str, unknown))}")
    shapes += zip(built.geometry, built["rodzaj"].map(BUILT_KINDS), strict=True)
    for name in INDUSTRY_LAYERS:
        if name in frames:
            shapes += [(geometry, INDUSTRY) for geometry in frames[name].geometry]
    roads = frames["OT_SKJZ_L"]
    kinds = roads["klasaDrogi"].map(ROAD_KINDS)
    for kind, reach in ROAD_REACH_M.items():
        shapes += [(geometry, kind) for geometry in roads.geometry[kinds == kind].buffer(reach)]
    shapes.sort(key=lambda item: item[1])  # późniejszy kształt zasłania wcześniejszy
    classes = features.rasterize(
        shapes, out_shape=grid.shape, fill=OPEN, dtype="uint8",
        transform=from_origin(grid.x0, grid.y0, grid.cell, grid.cell),
    ) if shapes else np.full(grid.shape, OPEN, np.uint8)
    return classes


def required_codes(classes: np.ndarray, background: Sequence[float]) -> np.ndarray:
    """Najniższy słyszalny poziom w każdej komórce, w kodach zasięgu; poza obszarem nieosiągalny."""
    codes = [255, *(max(1, encode_level(level + MARGIN_DB)) for level in background)]
    return np.array(codes, dtype=np.uint8)[classes]
