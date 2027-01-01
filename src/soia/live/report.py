"""Raport PDF z bieżącej analizy: wyniki, porównanie modeli, propozycje miejsc i mapy.

Mapy powstają z danych aplikacji (cieniowany teren i granice), bez podkładów z sieci,
więc raport działa także na serwerze bez dostępu do usług GUGiK i OpenStreetMap.
"""

from __future__ import annotations

import io
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from shapely.geometry import shape

from . import national, noise, placement
from .engine import THRESHOLDS, Engine, Result, in_use, is_digital
from .measurements import ALL_SIRENS, FEW, summarise

FONTS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
)
INK, MUTED, LINE = colors.HexColor("#17202b"), colors.HexColor("#5b6673"), colors.HexColor("#d5dae0")
HEAD, UP, DOWN = colors.HexColor("#eef2f7"), "#0a6b0a", "#b3400f"
COVERAGE = {
    1: ("#c9a5ab", "poniżej 65 dB(A)"), 2: ("#8fb8ee", "65–70 dB(A)"),
    3: ("#3987e5", "70–75 dB(A)"), 4: ("#184f95", "75 dB(A) i więcej"),
}
AUDIBLE = {
    1: ("#c9a5ab", "poza zasięgiem"), 2: ("#fab219", "≥ 65 dB(A), ale za cicho wobec tła"),
    3: ("#3987e5", "słychać: tło + 15 dB lub więcej"),
}
CHANGE = {
    1: ("#dadde2", "bez zmian, w zasięgu"), 2: ("#a9afb8", "bez zmian, poza zasięgiem"),
    3: ("#008300", "nowy zasięg"), 4: ("#eb6834", "utracony zasięg"),
}
MARKERS = {
    "active": ("#17202b", "syrena"), "outside": ("#7b8591", "syrena poza obszarem"),
    "edited": ("#e08a00", "syrena zmieniona"), "added": ("#0a7d0a", "syrena dodana"),
    "off": ("#ffffff", "syrena wyłączona"), "proposal": ("#ffffff", "propozycja (numer z tabeli)"),
    "measured": ("#fff3c4", "punkt pomiaru (numer z tabeli)"),
}
# Stawki z „Analizy kierunkowej SOiA” KG PSP i MSWiA, wersja 2 z 10 maja 2026 r.
NEW_SIREN_PLN, GSM_PLN, GSM_MAX_PLN = 40_000, 5_000, 10_000
STAGES = (0.5, 0.8, 0.95, 1.0)     # etapy krzywej koszt i efekt, część możliwego efektu
# Kolory list na wykresie kosztów; pary rozróżnialne także przy zaburzeniach widzenia barw.
LIST_COLORS = {"D": "#257de0", "N": "#f47230", "V": "#00b894"}
NO_BUILDING = ("maszt wolnostojący", "punkt w luce, brak budynku")
SITE_NAMES = {
    "school": "szkoła", "kindergarten": "przedszkole", "office": "biuro lub urząd",
    "public": "budynek publiczny", "civic": "budynek publiczny", "fire_station": "remiza",
    "city_hall": "ratusz", "government": "urząd", "sports_centre": "obiekt sportowy",
    "transportation": "transport",
}


def _fonts() -> tuple[str, str]:
    for regular, bold in FONTS:
        if Path(regular).exists() and Path(bold).exists():
            pdfmetrics.registerFont(TTFont("Raport", regular))
            pdfmetrics.registerFont(TTFont("Raport-Bold", bold))
            pdfmetrics.registerFontFamily("Raport", normal="Raport", bold="Raport-Bold",
                                          italic="Raport", boldItalic="Raport-Bold")
            return "Raport", "Raport-Bold"
    return "Helvetica", "Helvetica-Bold"


def _number(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}".replace(",", "\u00a0").replace(".", ",")


def _signed(value: float) -> str:
    if not round(value):
        return "0"
    color, sign = (UP, "+") if value > 0 else (DOWN, "−")
    return f'<font color="{color}">{sign}{_number(abs(value))}</font>'


def _money(value: float) -> str:
    return f"{_number(value)}\u00a0zł"


def _part(row: dict[str, Any], field: str) -> str:
    total = row["total"]
    return f"{_number(100 * row[field] / total if total else 0, 1)}%"


def _share(row: dict[str, Any], threshold: int) -> str:
    return _part(row, f"ge{threshold}")


class _Map(Flowable):
    """Obraz klas na cieniowanym terenie, a na nim wektorowe granice, nazwy i syreny."""

    def __init__(self, atlas: _Atlas, classes: np.ndarray, palette: dict, title: str,
                 markers: list[tuple[float, float, str, str]], max_width: float, max_height: float):
        super().__init__()
        self.atlas, self.palette, self.title, self.markers = atlas, palette, title, markers
        rows, cols = atlas.window_shape
        self.legend_height = 26
        scale = min(max_width / cols, (max_height - self.legend_height - 16) / rows)
        self.w, self.h = cols * scale, rows * scale
        self.width, self.height = max_width, self.h + self.legend_height + 16
        # Około 230 dpi wystarcza do druku, a plik pozostaje mały.
        self.image = atlas.picture(classes, palette, int(self.w / 72 * 230))

    def wrap(self, *_: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        c, atlas = self.canv, self.atlas
        c.setFillColor(INK)
        c.setFont(atlas.bold, 9.5)
        c.drawString(0, self.height - 9, self.title)
        c.saveState()
        c.translate((self.width - self.w) / 2, self.legend_height)
        c.drawImage(ImageReader(self.image), 0, 0, self.w, self.h)
        clip = c.beginPath()
        clip.rect(0, 0, self.w, self.h)
        c.clipPath(clip, stroke=0, fill=0)
        for level, ring in atlas.rings:
            path = c.beginPath()
            for i, (x, y) in enumerate(ring):
                (path.lineTo if i else path.moveTo)(*self._at(x, y))
            c.setStrokeColor(INK)
            c.setLineWidth(1.3 if level == "powiat" else 0.5)
            c.drawPath(path, stroke=1, fill=0)
        size = 7.5 if self.w > 380 else 5.5
        for name, x, y in atlas.labels:
            self._halo(*self._at(x, y), name, size)
        # Zmienione syreny na wierzchu: nie może ich zasłonić ani nazwa, ani sąsiednia syrena.
        for x, y, state, label in sorted(self.markers, key=lambda m: m[2] not in ("active", "outside")):
            self._marker(*self._at(x, y), state, label, size)
        self._scale_bar()
        c.restoreState()
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.rect((self.width - self.w) / 2, self.legend_height, self.w, self.h)
        self._legend()

    def _at(self, x: float, y: float) -> tuple[float, float]:
        left, bottom, right, top = self.atlas.extent
        return (x - left) / (right - left) * self.w, (y - bottom) / (top - bottom) * self.h

    def _halo(self, x: float, y: float, text: str, size: float) -> None:
        c = self.canv
        left = x - pdfmetrics.stringWidth(text, self.atlas.bold, size) / 2
        c.saveState()  # tryb obrysu nie może przejść na następne napisy
        item = c.beginText(left, y)
        item.setFont(self.atlas.bold, size)
        item.setTextRenderMode(1)
        item.textOut(text)
        c.setLineWidth(2)
        c.setLineJoin(1)
        c.setStrokeColor(colors.white)
        c.drawText(item)
        c.restoreState()
        c.setFillColor(INK)
        c.setFont(self.atlas.bold, size)
        c.drawString(left, y, text)

    def _marker(self, x: float, y: float, state: str, label: str, size: float) -> None:
        c = self.canv
        c.setFillColor(colors.HexColor(MARKERS[state][0]))
        c.setLineWidth(0.7)
        c.setStrokeColor({"off": colors.HexColor("#c0392b"), "proposal": colors.HexColor("#0a7d0a"),
                          "measured": colors.HexColor("#8a5a00")}
                         .get(state, colors.white))
        radius = size * 0.32
        if state in ("proposal", "measured"):
            font = max(6.0, size * 0.85)
            half = max(3.5, pdfmetrics.stringWidth(label, self.atlas.bold, font) / 2 + 1.5)
            c.rect(x - half, y - font * 0.6, 2 * half, font * 1.2, fill=1)
            if label:
                c.setFillColor(INK)
                c.setFont(self.atlas.bold, font)
                c.drawCentredString(x, y - font * 0.36, label)
        else:
            c.circle(x, y, radius if state != "outside" else radius * 0.75, fill=1)

    def _scale_bar(self) -> None:
        c = self.canv
        left, _, right, _ = self.atlas.extent
        km = 10 if right - left > 30000 else 5 if right - left > 12000 else 1
        length = km * 1000 / (right - left) * self.w
        c.setStrokeColor(INK)
        c.setLineWidth(1.5)
        c.line(8, 8, 8 + length, 8)
        self._halo(8 + length / 2, 11, f"{km} km", 6)

    def _legend(self) -> None:
        c, font = self.canv, self.atlas.regular
        used = [state for state in MARKERS if any(m[2] == state for m in self.markers)]
        for y, items in (
            (self.legend_height - 11, [("box", *item) for item in self.palette.values()]),
            (self.legend_height - 22, [(state, *MARKERS[state]) for state in used]),
        ):
            x = 0.0
            for kind, color, text in items:
                if kind == "box":
                    c.setFillColor(colors.HexColor(color))
                    c.rect(x, y - 1, 9, 7, stroke=0, fill=1)
                else:
                    self._marker(x + 4, y + 2, kind, "", 7)
                c.setFillColor(INK)
                c.setFont(font, 6.5)
                c.drawString(x + 12, y, text)
                x += 12 + pdfmetrics.stringWidth(text, font, 6.5) + 9


class _Atlas:
    """Wspólne elementy wszystkich map: wycinek, cieniowanie, granice i nazwy gmin."""

    def __init__(self, engine: Engine, regular: str, bold: str):
        self.regular, self.bold = regular, bold
        data, grid = engine.data, engine.data.grid
        rows, cols = np.nonzero(engine.mask.any(1))[0], np.nonzero(engine.mask.any(0))[0]
        pad = max(4, round(1000 / grid.cell))
        r0, r1 = max(0, rows[0] - pad), min(grid.rows, rows[-1] + 1 + pad)
        c0, c1 = max(0, cols[0] - pad), min(grid.cols, cols[-1] + 1 + pad)
        self.window = np.s_[r0:r1, c0:c1]
        self.window_shape = (int(r1 - r0), int(c1 - c0))
        self.extent = (grid.x0 + c0 * grid.cell, grid.y0 - r1 * grid.cell,
                       grid.x0 + c1 * grid.cell, grid.y0 - r0 * grid.cell)
        self.shade = self._hillshade(engine, r0, r1, c0, c1)
        self.rings, self.labels = [], []
        for feature in data.boundary["features"]:
            level, geometry = feature["properties"].get("level"), shape(feature["geometry"])
            for part in getattr(geometry, "geoms", [geometry]):
                for ring in (part.exterior, *part.interiors):
                    self.rings.append((level, list(zip(*engine._to_2180.transform(*ring.xy)))))
            if level == "gmina":
                point = geometry.representative_point()
                self.labels.append((feature["properties"]["nazwa"], *engine.project(point.x, point.y)))
        self.rings.sort(key=lambda item: item[0] == "powiat")

    @staticmethod
    def _hillshade(engine: Engine, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
        grid, surface = engine.data.grid, engine.data.surface_grid
        xs = grid.x0 + (np.arange(c0, c1) + 0.5) * grid.cell
        ys = grid.y0 - (np.arange(r0, r1) + 0.5) * grid.cell
        cols = np.clip(((xs - surface.x0) / surface.cell).astype(int), 0, surface.cols - 1)
        rows = np.clip(((surface.y0 - ys) / surface.cell).astype(int), 0, surface.rows - 1)
        south, east = np.gradient(engine.data.terrain[np.ix_(rows, cols)] * 1.5, grid.cell)
        # Światło z północnego zachodu, 45 stopni nad horyzontem.
        light = 1 + 0.7071 * (south + east)
        return np.clip(0.7071 * light / np.sqrt(1 + south**2 + east**2), 0, 1).astype(np.float32)

    def picture(self, classes: np.ndarray, palette: dict, width: int) -> io.BytesIO:
        window = classes[self.window]
        lookup = np.zeros((max(palette) + 1, 3), np.float32)
        for code, (color, _) in palette.items():
            lookup[code] = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
        light = (self.shade / 0.7071)[..., None]
        inside = lookup[window] * np.clip(0.45 + 0.55 * light, 0, 1.12)
        outside = 255 - (255 - 235 * np.clip(light, 0, 1.08)) * 0.45
        rgb = np.where((window > 0)[..., None], inside, outside)
        image = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
        if width < image.width:
            image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=88, subsampling=0)
        buffer.seek(0)
        return buffer


def _coverage_classes(engine: Engine, covered: dict[int, np.ndarray]) -> np.ndarray:
    classes = engine.mask.astype(np.uint8)
    for i, t in enumerate(THRESHOLDS):
        classes[covered[t] & engine.mask] = i + 2
    return classes


def _change_classes(engine: Engine, before: np.ndarray, after: np.ndarray) -> np.ndarray:
    classes = np.zeros(engine.data.grid.shape, np.uint8)
    classes[before & after] = 1
    classes[~before & ~after] = 2
    classes[after & ~before] = 3
    classes[before & ~after] = 4
    classes[~engine.mask] = 0
    return classes


def _as_additions(engine: Engine, operations: list[dict], proposals: list[dict]) -> list[dict]:
    """Propozycje jako operacje dodania; pomija już włączone i leżące poza obszarem."""
    taken = {op["nr_ref"] for op in operations} | set(engine.by_ref)
    return [
        {"operation": "add", "rodzaj_syreny": "cyfrowa", "reason": "propozycja",
         **{k: item[k] for k in ("nr_ref", "lat", "lon", "moc_w", "wysokosc_nad_terenem_m")}}
        for item in proposals
        if item["nr_ref"] not in taken and engine.gmina_at(item["lon"], item["lat"])
    ]


def _variants(engine: Engine, operations: list[dict], power: int, count: int,
              masts: bool, lodging: bool = False) -> list[dict[str, Any]]:
    """Trzy zestawy propozycji, każdy policzony tak, jakby włączono go w całości."""
    found = [("Analiza krajowa V13", "N", "Kandydaci z wydania krajowego 2026.05: strefy powodziowe, "
              "zasięg według opublikowanego V10.", engine.data.proposals)]
    if engine.data.v10_loss is not None and engine.data.risk is not None:
        found.append((
            "Metoda V13 na BDOT10k", "V", "Ta sama metoda policzona dla tego scenariusza: strefy "
            "powodziowe, V10 z karami BDOT10k, moc z tabeli krajowej.",
            engine.place(operations, "v13", power, count, masts)["proposals"],
        ))
        found.append((
            "Dobór dla wszystkich", "D", "Miejsca, które w modelu terenowym obejmą najwięcej osób "
            f"spoza zasięgu 65 dB(A); moc {_number(power)} W"
            f"; budynki publiczne{', obiekty noclegowe (ZL V)' if lodging else ''}"
            f"{', maszty wolnostojące' if masts else ''}.",
            engine.place(operations, "all", power, count, masts, lodging)["proposals"],
        ))
    variants = []
    for name, letter, note, proposals in found:
        additions = _as_additions(engine, operations, proposals)
        refs = {op["nr_ref"] for op in additions}
        variants.append({
            "name": name, "letter": letter, "note": note,
            "proposals": [item for item in proposals if item["nr_ref"] in refs],
            "result": engine.evaluate([*operations, *additions]) if additions else None,
        })
    return variants


def _stages(gains: list[float], shares: tuple[float, ...] = STAGES) -> list[tuple[float, int]]:
    """Ile pierwszych pozycji daje kolejne części całego efektu; etapy bez nowych pozycji odpadają."""
    total = np.cumsum(gains)
    stages: list[tuple[float, int]] = []
    for part in shares if len(total) and total[-1] > 0 else ():
        n = int(np.searchsorted(total, part * total[-1] * (1 - 1e-9))) + 1
        if stages and stages[-1][1] == n:
            stages.pop()
        stages.append((part, n))
    return stages


def _tick(limit: float, count: int) -> float:
    """Okrągły odstęp osi: 1, 2 albo 5 razy potęga dziesięciu."""
    base = 10 ** np.floor(np.log10(limit / count))
    return float(next(base * k for k in (1, 2, 5, 10) if base * k * count >= limit * (1 - 1e-9)))


class _Curve(Flowable):
    """Efekt narastająco wobec kosztu narastająco, od najbardziej opłacalnej pozycji."""

    LEFT, BOTTOM = 44, 30

    def __init__(self, report: _Report, curve: dict[str, Any], height: float):
        super().__init__()
        self.report, self.curve = report, curve
        self.width, self.height = report.width, height
        # Jedna krzywa nie potrzebuje legendy.
        self.top = 32 if curve["others"] else 18

    def wrap(self, *_: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        c, curve, regular = self.canv, self.curve, self.report.regular
        price, others = curve["price"], [o for o in curve["others"] if sum(o["gains"]) > 0]

        def line_of(gains: list[float]) -> list[float]:
            # Ostatni procent efektu to długi płaski ogon, który tylko ścisnąłby początek krzywej.
            return [0.0, *np.cumsum(gains)][:_stages(gains, (0.99,))[0][1] + 1]
        total = line_of(curve["gains"])
        shown, lines = len(total) - 1, [line_of(o["gains"]) for o in others]
        x_max = max(len(values) - 1 for values in (total, *lines)) * price * 1.02
        y_max = max(values[-1] for values in (total, *lines)) * 1.07
        w, h = self.width - self.LEFT - 8, self.height - self.BOTTOM - self.top

        def at(cost: float, people: float) -> tuple[float, float]:
            return self.LEFT + cost / x_max * w, self.BOTTOM + max(people, 0) / y_max * h
        c.setFont(regular, 7)
        c.setLineWidth(0.4)
        step = _tick(y_max, 5)
        for i in range(int(y_max / step) + 1):
            _, y = at(0, i * step)
            c.setStrokeColor(LINE)
            c.line(self.LEFT, y, self.LEFT + w, y)
            c.setFillColor(MUTED)
            c.drawRightString(self.LEFT - 5, y - 2.5, _number(i * step))
        step = _tick(x_max / 1000, 8)
        for i in range(int(x_max / 1000 / step) + 1):
            x, _ = at(i * step * 1000, 0)
            c.line(x, self.BOTTOM, x, self.BOTTOM - 3)
            c.drawCentredString(x, self.BOTTOM - 11, _number(i * step))
        c.drawRightString(self.LEFT + w, 6, "koszt narastająco, tys. zł")
        c.drawString(0, self.height - self.top + 9, curve["axis"])

        main = LIST_COLORS["D"]
        for values, color in ((total, main), *((v, LIST_COLORS[o["letter"]]) for v, o in zip(lines, others))):
            path = c.beginPath()
            path.moveTo(*at(0, 0))
            for n, value in enumerate(values[1:], 1):
                path.lineTo(*at(n * price, value))
            c.setStrokeColor(colors.HexColor(color))
            c.setLineWidth(2)
            c.setLineJoin(1)
            c.drawPath(path, stroke=1, fill=0)

        for part, n in _stages(curve["gains"]):
            if n > shown:
                continue
            x, y = at(n * price, total[n])
            self._mark(x, y, "", main)
            c.setFillColor(INK)
            c.setFont(regular, 7.5)
            text = f"{part:.0%} efektu: {_number(n)} szt., {_money(n * price)}"
            # Pod krzywą, po prawej stronie punktu, jest wolne miejsce; przy brzegu nad nią, po lewej.
            wide = pdfmetrics.stringWidth(text, regular, 7.5)
            tx, ty = (x + 6, y - 12) if x + 6 + wide <= self.width else (x - wide, y + 7)
            c.setFillColor(colors.white)
            c.rect(tx - 1, ty - 2, wide + 2, 9, stroke=0, fill=1)
            c.setFillColor(INK)
            c.drawString(tx, ty, text)
        for values, other in zip(lines, others):
            self._mark(*at((len(values) - 1) * price, values[-1]), other["letter"], LIST_COLORS[other["letter"]])

        x, y = 0.0, self.height - 8
        for letter, label in (("", curve["name"]), *((o["letter"], o["name"]) for o in others)) if others else ():
            self._mark(x + 5, y + 2.5, letter, LIST_COLORS[letter or "D"])
            c.setFillColor(INK)
            c.setFont(regular, 7.5)
            c.drawString(x + 14, y, label)
            x += 30 + pdfmetrics.stringWidth(label, regular, 7.5)

    def _mark(self, x: float, y: float, letter: str, color: str) -> None:
        """Koło na krzywej głównej albo litera w kole na końcu krzywej porównywanej listy."""
        c = self.canv
        c.setLineWidth(1.6 if letter else 1)
        c.setStrokeColor(colors.HexColor(color) if letter else colors.white)
        c.setFillColor(colors.white if letter else colors.HexColor(color))
        c.circle(x, y, 5.5 if letter else 4, stroke=1, fill=1)
        if letter:
            c.setFillColor(INK)
            c.setFont(self.report.bold, 6.5)
            c.drawCentredString(x, y - 2.3, letter)


class _Scatter(Flowable):
    """Pomiar wobec modelu; punkty na przekątnej oznaczają pełną zgodność."""

    def __init__(self, report: _Report, items: list[dict[str, Any]], size: float):
        super().__init__()
        self.report, self.items, self.size = report, items, size
        self.width, self.height = report.width, size + 34

    def wrap(self, *_: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        c, font, size = self.canv, self.report.regular, self.size
        left, bottom = 34, 26
        values = [v for i in self.items for v in (i["model_db"], i["corrected_db"])]
        low, high = 5 * np.floor(min(values) / 5 - 0.4), 5 * np.ceil(max(values) / 5 + 0.4)
        step = 5 if high - low <= 45 else 10

        def at(model: float, measured: float) -> tuple[float, float]:
            return (left + (model - low) / (high - low) * size, bottom + (measured - low) / (high - low) * size)
        c.setFont(font, 7)
        c.setLineWidth(0.4)
        for value in np.arange(low, high + 1, step):
            x, y = at(value, value)
            c.setStrokeColor(LINE)
            c.line(left, y, left + size, y)
            c.line(x, bottom, x, bottom + size)
            c.setFillColor(MUTED)
            c.drawRightString(left - 4, y - 2.5, _number(value))
            c.drawCentredString(x, bottom - 10, _number(value))
        c.setStrokeColor(INK)
        c.setLineWidth(1)
        c.line(*at(low, low), *at(high, high))
        c.setDash(3, 3)
        c.setLineWidth(0.6)
        for shift in (-5, 5):
            c.line(*at(low + max(0, -shift), low + max(0, shift)), *at(high - max(0, shift), high + min(0, shift)))
        c.setDash()
        c.setFillColor(MUTED)
        c.drawString(left, bottom - 21, "model, dB(A)")
        c.drawString(0, bottom + size + 4, "pomiar bez hałasu tła, dB(A)")
        for item in self.items:
            x, y = at(item["model_db"], item["corrected_db"])
            c.setStrokeColor(colors.white if item["kind"] == "sygnał" else INK)
            c.setFillColor(colors.HexColor(COVERAGE[3][0]) if item["kind"] == "sygnał" else colors.white)
            c.setLineWidth(1)
            c.circle(x, y, 3.6, stroke=1, fill=1)
        c.setFont(font, 7.5)
        c.setFillColor(INK)
        notes = ["Linia ciągła: pomiar równy modelowi.", "Linie przerywane: różnica 5 dB.",
                 "Punkty pod linią: model zawyża.", "Punkty nad linią: model zaniża."]
        if any(i["kind"] == "głos" for i in self.items):
            notes.append("Koła wypełnione: sygnał, puste: głos.")
        for n, note in enumerate(notes):
            c.drawString(left + size + 18, bottom + size - 10 - 13 * n, note)


def _places(items: list[dict]) -> dict[tuple[float, float], dict]:
    """Miejsca montażu: kilka propozycji w tym samym punkcie to jedna syrena, o największej mocy."""
    places: dict[tuple[float, float], dict] = {}
    for item in items:
        key = (item["lon"], item["lat"])
        if key not in places or item["moc_w"] > places[key]["moc_w"]:
            places[key] = item
    return places


class _Report:
    def __init__(self, engine: Engine, operations: list[dict], name: str, threshold: int,
                 power: int, count: int, masts: bool, background: list[float] | None = None,
                 measurements: list[dict[str, Any]] | None = None, lodging: bool = False):
        self.parked = len(operations) - len(in_use(operations))
        operations = in_use(operations)
        self.measurements = measurements or []
        self.engine, self.operations, self.name, self.t = engine, operations, name, threshold
        self.base, self.now = engine.baseline, engine.evaluate(operations)
        self.changed = bool(operations)
        self.background = background or list(noise.DEFAULTS)
        self.has_noise = engine.data.noise is not None
        heard = engine.summary(self.now, self.background)
        self.heard, self.heard_base = heard["population"], heard["baseline"]
        self.power, self.masts, self.lodging = power, masts, lodging
        self.variants = _variants(engine, operations, power, count, masts, lodging)
        self.regular, self.bold = _fonts()
        self.atlas = _Atlas(engine, self.regular, self.bold)
        self.has_v10_bdot = engine.data.v10_loss is not None
        self.v10_base = self._v10(self.base)
        self.v10_now = self._v10(self.now)
        self.meta = engine.data.meta
        # Własne nazwy rodzajów syren z danych obszaru; bez nich zostają nazwy z ewidencji.
        self.kinds: dict[str, str] = self.meta.get("siren_kinds") or {}
        self.area = self.meta.get("obszar") or f"powiat {self.meta['nazwa']}"
        try:
            self.when = datetime.now(ZoneInfo("Europe/Warsaw"))
        except KeyError:
            self.when = datetime.now().astimezone()

        def style(name: str, **options: Any) -> ParagraphStyle:
            return ParagraphStyle(name, **{"fontName": self.regular, "fontSize": 9, "leading": 12.5,
                                           "textColor": INK, **options})
        self.text = style("text", spaceAfter=5)
        self.small = style("small", fontSize=7.5, leading=10, textColor=MUTED, spaceBefore=3, spaceAfter=5)
        self.title = style("title", fontName=self.bold, fontSize=18, leading=23)
        self.h1 = style("h1", fontName=self.bold, fontSize=13, leading=17, spaceBefore=9, spaceAfter=4,
                        keepWithNext=1)
        self.h2 = style("h2", fontName=self.bold, fontSize=10, leading=13, spaceBefore=6, spaceAfter=3,
                        keepWithNext=1)
        self.cell = style("cell", fontSize=7.8, leading=10)
        self.right = style("right", fontSize=7.8, leading=10, alignment=2)
        self.width, self.page_height = A4[0] - 30 * mm, A4[1] - 34 * mm

    # -- dane ---------------------------------------------------------------------------

    def _v10(self, result: Result) -> tuple[dict[int, np.ndarray], list[dict]] | None:
        if not self.has_v10_bdot:
            return None
        engine = self.engine
        levels = national.refine(engine.data.grid, engine.v10_levels(result.key, result.active))
        covered = {t: levels >= t for t in THRESHOLDS}
        return covered, engine._population_by_class(covered)

    def _markers(self, proposals: list[dict] = (), letter: str = "",
                 only: set[str] | None = None) -> list[tuple]:
        """`only` ogranicza mapę do syren o podanych numerach."""
        operations = {op["nr_ref"]: op for op in self.operations}
        engine, markers = self.engine, []
        for siren in sorted(self.engine.data.sirens, key=lambda s: s["in_powiat"]):
            if only is not None and siren["nr_ref"] not in only:
                continue
            op = operations.get(siren["nr_ref"], {})
            state = {"disable": "off", "update": "edited"}.get(
                op.get("operation"), "active" if siren["in_powiat"] else "outside")
            moved = {**siren, **{k: op[k] for k in ("lat", "lon") if op.get(k) is not None}}
            markers.append((*engine.project(moved["lon"], moved["lat"]), state, ""))
        for op in self.operations:
            if op["operation"] == "add" and (only is None or op["nr_ref"] in only):
                markers.append((*engine.project(op["lon"], op["lat"]), "added", ""))
        places: dict[tuple[float, float], list[int]] = {}
        for i, item in enumerate(proposals, 1):  # kilka luk może wskazać ten sam budynek
            places.setdefault((item["lon"], item["lat"]), []).append(i)
        for (lon, lat), numbers in places.items():
            label = letter + ",".join(map(str, numbers))
            markers.append((*engine.project(lon, lat), "proposal", label))
        left, bottom, right, top = self.atlas.extent
        return [m for m in markers if left <= m[0] <= right and bottom <= m[1] <= top]

    # -- elementy strony ------------------------------------------------------------------

    def _table(self, header: list[str], rows: list[list[str]], widths: list[float],
               left: int = 1, strong: tuple[int, ...] = ()) -> Table:
        """`left` to liczba pierwszych kolumn wyrównanych do lewej; komórki to gotowy tekst."""
        def line(values: list[str], bold: bool) -> list[Paragraph]:
            return [Paragraph(f"<b>{v}</b>" if bold else v, self.cell if i < left else self.right)
                    for i, v in enumerate(values)]
        body = [line(header, True), *(line(row, i in strong) for i, row in enumerate(rows))]
        table = Table(body, colWidths=[w * self.width / sum(widths) for w in widths],
                      repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HEAD), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        return table

    def _map(self, classes: np.ndarray, palette: dict, title: str, markers: list, part: float) -> _Map:
        return _Map(self.atlas, classes, palette, title, markers, self.width, self.page_height * part)

    def _terrain(self, result: Result, threshold: int | None = None) -> Any:
        covered = {t: result.best >= self.engine.codes[t] for t in THRESHOLDS}
        return covered if threshold is None else covered[threshold]

    # -- rozdziały ------------------------------------------------------------------------

    def summary(self) -> list:
        t, now, base = self.t, self.now.summary["population"][0], self.base.summary["population"][0]
        national_row = self.engine.v10_population[0]
        out = [
            Paragraph("Raport z analizy zasięgu syren", self.title),
            Paragraph(escape(self.area), self.h1),
            Paragraph(
                f"Analiza: <b>{escape(self.name) if self.name else 'bez nazwy'}</b><br/>"
                f"Utworzono: {self.when:%d.%m.%Y, %H:%M}. Dane: {escape(self.meta['created'])}, "
                f"TERYT {escape(', '.join(p['teryt'] for p in self.meta.get('powiaty') or [self.meta]))}, "
                f"teren: {escape(self.meta['terrain'])}.", self.text),
            Paragraph("Najważniejszy wynik", self.h1),
            Paragraph(
                f"W zasięgu co najmniej {t} dB(A) jest <b>{_share(now, t)}</b> mieszkańców: "
                f"{_number(now[f'ge{t}'])} z {_number(now['total'])}. Poza zasięgiem pozostaje "
                f"{_number(now['total'] - now[f'ge{t}'])} osób. "
                + (f"Zmiana wobec ewidencji: {_signed(now[f'ge{t}'] - base[f'ge{t}'])} osób."
                   if self.changed else "Scenariusz nie zmienia stanu z ewidencji."), self.text),
            Paragraph(f"Porównanie modeli, co najmniej {t} dB(A)", self.h2),
        ]
        rows = [["Model terenowy (autorski)", _share(base, t), _share(now, t),
                 _signed(now[f"ge{t}"] - base[f"ge{t}"])]]
        if self.has_v10_bdot:
            before, after = self.v10_base[1][0], self.v10_now[1][0]
            rows.append(["V10 z karami BDOT10k", _share(before, t), _share(after, t),
                         _signed(after[f"ge{t}"] - before[f"ge{t}"])])
        rows.append(["V10 krajowy, opublikowany", _share(national_row, t), "nie dotyczy", "–"])
        out += [
            self._table(["Model", "Stan z ewidencji", "Ten scenariusz", "Zmiana, os."], rows, [5, 2, 2, 2]),
            Paragraph("Model terenowy śledzi drogę dźwięku nad rzeźbą, przez las i zabudowę. V10 liczy pole "
                      "swobodne i odejmuje karę zależną tylko od miejsca odbiorcy. Wyników obu modeli nie "
                      "należy łączyć w jednym zestawieniu.", self.small),
            Paragraph("Progi głośności, model terenowy", self.h2),
            self._table(["Próg", "Stan z ewidencji", "Ten scenariusz", "Zmiana, os."], [
                [f"≥ {x} dB(A)", _share(base, x), _share(now, x), _signed(now[f"ge{x}"] - base[f"ge{x}"])]
                for x in THRESHOLDS], [5, 2, 2, 2]),
            Paragraph("Słyszalność ponad tłem i komunikaty głosowe", self.h2),
            self._table(["Kryterium", "Stan z ewidencji", "Ten scenariusz", "Zmiana, os."], [
                [label, _part(self.heard_base[0], field), _part(self.heard[0], field),
                 _signed(self.heard[0][field] - self.heard_base[0][field])]
                for field, label in self._criteria()], [5, 2, 2, 2]),
            Paragraph("Dotyczy osób na zewnątrz budynków. Założenia są w rozdziale „Hałas tła i komunikaty "
                      "głosowe”.", self.small),
            Paragraph(f"Warianty rozbudowy, co najmniej {t} dB(A)", self.h2),
            self._variant_table(),
            Paragraph("Każdy wariant to ten scenariusz z włączonymi wszystkimi propozycjami z danej listy. "
                      "Listy mają różną liczbę i moc syren, więc porównuj też zysk na jedną syrenę. Propozycje w tym "
                      "samym punkcie są wyceniane jako jedna syrena. Założenia do kosztów są w rozdziale "
                      "„Szacunkowe koszty”.", self.small),
        ]
        return out

    def _criteria(self) -> list[tuple[str, str]]:
        fields = [("audible", "Sygnał głośniejszy od tła o co najmniej 15 dB"),
                  ("voice65", "Głos z syren cyfrowych, co najmniej 65 dB(A)"),
                  ("voice_audible", "Głos głośniejszy od tła o co najmniej 15 dB")]
        return [item for item in fields if self.has_noise or item[0] == "voice65"]

    def _variant_table(self) -> Table:
        t = self.t
        key = f"ge{t}"
        now = self.now.summary
        rows = [["Ten scenariusz", "–", _share(now["population"][0], t), "–", "–", "–",
                 _share(now["v10_bdot"], t) if self.has_v10_bdot else "–"]]
        for variant in self.variants:
            if variant["result"] is None:
                rows.append([variant["name"], "0", "brak propozycji", "–", "–", "–", "–"])
                continue
            summary, count = variant["result"].summary, len(variant["proposals"])
            gain = summary["population"][0][key] - now["population"][0][key]
            rows.append([
                variant["name"], str(count), _share(summary["population"][0], t), _signed(gain),
                _number(gain / count), _money(NEW_SIREN_PLN * len(_places(variant["proposals"]))),
                _share(summary["v10_bdot"], t) if self.has_v10_bdot else "–",
            ])
        return self._table(["Wariant", "Nowe syreny", "Model terenowy", "Zysk, os.", "Na syrenę, os.",
                            "Koszt nowych syren", "V10 z BDOT10k"], rows, [3.7, 1.3, 1.6, 1.4, 1.5, 2, 1.7])

    def gminy(self) -> list:
        t, key = self.t, f"ge{self.t}"
        rows = []
        groups = self.engine.v10_population
        for i, row in enumerate(self.now.summary["population"]):
            before = self.base.summary["population"][i]
            rows.append([
                escape(row["nazwa"] if i else f"Razem: {row['nazwa']}"), _number(row["total"]),
                _share(before, t), _share(row, t), _signed(row[key] - before[key]),
                _number(row["total"] - row[key]), _share(groups[i], t),
                _share(self.v10_now[1][i], t) if self.has_v10_bdot else "–",
            ])
        return [
            Paragraph(f"Gminy, co najmniej {t} dB(A)", self.h1),
            self._table(["Gmina", "Mieszkańcy", "Ewidencja", "Scenariusz", "Zmiana, os.", "Poza zasięgiem",
                         "V10 krajowy", "V10 z BDOT10k"], rows, [3.4, 1.8, 1.7, 1.8, 1.6, 1.8, 1.6, 1.7],
                        strong=(0,)),
            Paragraph("Kolumny „Ewidencja”, „Scenariusz”, „Zmiana” i „Poza zasięgiem” dotyczą modelu "
                      "terenowego. V10 krajowy to opublikowany stan bez zmian ze scenariusza.", self.small),
        ]

    def changes(self) -> list:
        out = [Paragraph("Zmiany w scenariuszu", self.h1)]
        if self.parked:
            out.append(Paragraph(f"Planowane syreny wyłączone na próbę: {self.parked}. Raport ich nie uwzględnia.",
                                 self.text))
        if not self.changed:
            return [*out, Paragraph("Brak zmian: raport opisuje stan z ewidencji.", self.text)]
        names = {"add": "dodana", "disable": "wyłączona", "update": "zmieniona"}
        rows = []
        for op in self.operations:
            before = self.engine.by_ref.get(op["nr_ref"], {})
            item = {**before, **{k: v for k, v in op.items() if v is not None}}
            gmina = before.get("gmina") or (self.engine.gmina_at(item["lon"], item["lat"]) or {}).get("nazwa", "")

            def value(field: str, unit: str, item: dict = item, before: dict = before,
                      op: dict = op) -> str:
                text = f"{_number(item[field], 1).removesuffix(',0')} {unit}"
                if op["operation"] == "update" and item[field] != before[field]:
                    return f"{_number(before[field], 1).removesuffix(',0')} → {text}"
                return text
            moved = op["operation"] == "update" and any(
                op.get(k) is not None and op[k] != before[k] for k in ("lat", "lon"))
            rows.append([
                escape(op["nr_ref"]), names[op["operation"]] + (", przesunięta" if moved else ""),
                escape(gmina), value("moc_w", "W"), value("wysokosc_nad_terenem_m", "m"),
                f"{item['lat']:.5f}, {item['lon']:.5f}",
            ])
        return [*out, self._table(["Syrena", "Zmiana", "Gmina", "Moc", "Wysokość", "Szer., dł. geogr."],
                                  rows, [3.2, 2.3, 2.3, 2.5, 1.9, 2.9], left=6)]

    def maps(self) -> list:
        engine, t = self.engine, self.t
        markers = self._markers()
        out = [
            Spacer(1, 8),
            Paragraph("Mapa pokrycia", self.h1),
            self._map(_coverage_classes(engine, self._terrain(self.now)), COVERAGE,
                      "Model terenowy (autorski), ten scenariusz", markers, 0.93),
            PageBreak(),
            Paragraph("Mapa zmian", self.h1),
        ]
        if self.changed:
            now, base = (r.summary["population"][0][f"ge{t}"] for r in (self.now, self.base))
            out += [
                Paragraph(f"Zmiana wobec stanu z ewidencji: {_signed(now - base)} osób w zasięgu co najmniej "
                          f"{t} dB(A).", self.text),
                self._map(_change_classes(engine, self._terrain(self.base, t), self._terrain(self.now, t)),
                          CHANGE, f"Model terenowy, próg {t} dB(A)", markers, 0.88),
            ]
        else:
            out.append(Paragraph("Scenariusz nie zawiera zmian, więc nie ma czego porównać z ewidencją. "
                                 "Mapy w rozdziale „Propozycje lokalizacji” pokazują, co zmieniłoby włączenie "
                                 "poszczególnych propozycji.", self.text))
        out += [PageBreak() if self.changed else Spacer(1, 6), Paragraph("Pokrycie według V10", self.h1)]
        national_class = engine.data.v10_class
        part = 0.46 if self.changed else 0.43
        out.append(self._map(_coverage_classes(engine, {x: national_class >= x for x in THRESHOLDS}), COVERAGE,
                             "V10 krajowy, opublikowany (stan z ewidencji)",
                             [m for m in markers if m[2] in ("active", "outside")], part))
        if self.has_v10_bdot:
            out += [Spacer(1, 6), self._map(_coverage_classes(engine, self.v10_now[0]), COVERAGE,
                                            "V10 z karami BDOT10k, ten scenariusz", markers, part)]
        return out

    def hearing(self) -> list:
        """Hałas tła + 15 dB i zasięg głosu z syren cyfrowych."""
        engine, now, base = self.engine, self.heard, self.heard_base
        digital = {s["nr_ref"] for s in self.now.active if is_digital(s)}
        voice = {t: self.now.voice >= engine.codes[t] for t in THRESHOLDS}
        out = [PageBreak(), Paragraph("Hałas tła i komunikaty głosowe", self.h1)]
        if self.has_noise:
            people = [float(engine.data.population[engine.data.noise == i].sum())
                      for i in range(1, len(noise.CLASSES) + 1)]
            out += [
                Paragraph("Wytyczne CNBOP-PIB z 2026 r. (za PN-EN ISO 7731) wymagają, by sygnał był głośniejszy od "
                          "średniego hałasu tła o co najmniej 15 dB(A). W cichym terenie wystarcza więc mniej niż "
                          "65 dB(A), a przy ruchliwej drodze potrzeba więcej.", self.text),
                self._table(["Teren", "Przyjęte tło", "Potrzebny sygnał", "Mieszkańcy"], [
                    [name, f"{_number(level, 1).removesuffix(',0')} dB(A)"
                     + ("" if level == default else f" (domyślnie {_number(default)})"),
                     f"{_number(level + noise.MARGIN_DB, 1).removesuffix(',0')} dB(A)", _number(count)]
                    for (name, default), level, count in zip(noise.CLASSES, self.background, people, strict=True)
                ], [4.6, 2.6, 2, 1.6]),
                Paragraph("Poziomy tła to założenie planistyczne dla typowego dnia, a nie pomiar. Teren i klasy dróg "
                          "pochodzą z BDOT10k; kolej, wiatr i pojedyncze źródła hałasu nie są uwzględnione.", self.small),
            ]
        fields = self._criteria()
        short = {"audible": "Ponad tłem", "voice65": "Głos ≥ 65 dB(A)", "voice_audible": "Głos ponad tłem"}
        rows = [[escape(row["nazwa"] if i else f"Razem: {row['nazwa']}"), _number(row["total"]),
                 *(cell for field, _ in fields
                   for cell in (_part(row, field), _signed(row[field] - base[i][field])))]
                for i, row in enumerate(now)]
        out += [
            Paragraph("Gminy", self.h2),
            self._table(["Gmina", "Mieszkańcy",
                         *(cell for field, _ in fields for cell in (short[field], "Zmiana, os."))],
                        rows, [2.9, 2, *[1.6, 1.4] * len(fields)], strong=(0,)),
            Paragraph("„Zmiana” to różnica między tym scenariuszem a stanem z ewidencji.", self.small),
            Paragraph(f"Komunikat głosowy nadają tylko syreny cyfrowe, w obliczeniach {len(digital)} z "
                      f"{len(self.now.active)} działających (razem z syrenami do 10 km poza obszarem). Wynik "
                      "mówi, gdzie głos jest wystarczająco głośny, a nie gdzie jest zrozumiały: zrozumiałość "
                      "zależy też od pogłosu, echa i nakładania się kilku syren i wymaga pomiaru wskaźnika STI. "
                      "Wyniki dotyczą osób na zewnątrz budynków.", self.text),
            PageBreak(),
        ]
        if self.has_noise:
            out += [self._map(engine.audible_classes(self.now, self.background), AUDIBLE,
                              "Sygnał syren wobec hałasu tła, ten scenariusz",
                              self._markers(), 0.47), Spacer(1, 6)]
        out.append(self._map(_coverage_classes(engine, voice), COVERAGE,
                             "Głos: tylko syreny cyfrowe, ten scenariusz",
                             self._markers(only=digital), 0.47))
        return out

    def measured(self) -> list:
        """Pomiary w terenie wobec modelu; rozdział jest tylko wtedy, gdy są pomiary."""
        items = self.measurements
        if not items:
            return []
        stats = summarise(items)
        out = [
            PageBreak(), Paragraph("Pomiary i porównanie z modelem", self.h1),
            Paragraph("Różnica to pomiar minus model: wartość ujemna oznacza, że model zawyża. Porównanie "
                      "dotyczy syren z ewidencji, bez zmian ze scenariusza. Gdy zmierzono hałas tła, jest on "
                      "odjęty od wyniku; pomiary mniej niż 3 dB powyżej tła nie są porównywane.", self.text),
        ]
        rows = []
        for label, own in (("Sygnał alarmowy", stats["signal"]), ("Komunikat głosowy", stats["voice"])):
            if own["total"]:
                every = own["all"]
                rows.append([label, _number(own["total"]), _number(every["count"]) if every else "0",
                             self._decibels(every["mean"]) if every else "–",
                             f"±{_number(every['spread'], 1)} dB" if every and every["spread"] is not None else "–",
                             f"{every['within5']} z {every['count']}" if every else "–"])
        out.append(self._table(["Rodzaj", "Pomiary", "Porównane", "Średnia różnica", "Rozrzut",
                                "Różnica do 5 dB"], rows, [3, 1.4, 1.5, 2, 1.6, 2]))
        few = [name for name, own in (("sygnału", stats["signal"]), ("głosu", stats["voice"]))
               if own["total"] and (own["all"] or {"count": 0})["count"] < FEW]
        if few:
            out.append(Paragraph(f"Dla {' i '.join(few)} jest mniej niż {FEW} porównanych pomiarów, a to za mało, "
                                 "by oceniać model.", self.small))
        used = [i for i in items if i["status"] == "ok"]
        if used:
            out.append(KeepTogether([Spacer(1, 8), _Scatter(self, used, 190)]))
        groups = [[escape(g["name"]), _number(g["count"]), self._decibels(g["mean"]),
                   "–" if g["spread"] is None else f"±{_number(g['spread'], 1)} dB"]
                  for g in (*stats["distance"], *stats["surroundings"])]
        if groups:
            out += [Paragraph("Sygnał według odległości od syreny i rodzaju terenu", self.h2),
                    self._table(["Grupa", "Pomiary", "Średnia różnica", "Rozrzut"], groups, [4.6, 1.4, 2, 1.6])]
        reasons = {"near_background": "za blisko tła", "below_model": "poza zasięgiem modelu",
                   "no_siren": "brak syreny w ewidencji", "outside": "poza obszarem"}

        def level(value: float | None) -> str:
            return "–" if value is None else _number(value, 1)
        rows = [[
            f"P{n}", escape(item["point"] or item["gmina"] or "–"),
            "wszystkie" if item["siren"] == ALL_SIRENS else escape(item["siren"]), escape(item["kind"]),
            item["measured_at"].replace("T", " "),
            "–" if item["distance_m"] is None else _number(item["distance_m"]), level(item["level_db"]),
            level(item["background_db"]), level(item["model_db"]),
            self._decibels(item["difference_db"]) if item["status"] == "ok" else reasons[item["status"]],
        ] for n, item in enumerate(items, 1)]
        out += [
            Paragraph("Punkty pomiarowe", self.h2),
            self._table(["Nr", "Punkt", "Syrena", "Rodzaj", "Czas", "Odl. [m]", "Pomiar", "Tło", "Model",
                         "Różnica"], rows, [0.8, 1.6, 3.05, 1.25, 2.4, 1, 1.35, 0.95, 1.15, 1.5], left=5),
            Paragraph("Poziomy w dB(A). „Pomiar” to odczyt razem z hałasem tła.", self.small),
        ]
        spots = []
        for n, item in enumerate(items, 1):
            if item["status"] != "outside":
                spots.append((*self.engine.project(item["lon"], item["lat"]), "measured", str(n)))
        sirens = [m for m in self._markers() if m[2] in ("active", "outside")]
        base = {t: self.base.best >= self.engine.codes[t] for t in THRESHOLDS}
        out.append(KeepTogether([Spacer(1, 6), self._map(
            _coverage_classes(self.engine, base), COVERAGE, "Punkty pomiarowe na tle modelu, stan z ewidencji",
            [*sirens, *spots], 0.6)]))
        return out

    @staticmethod
    def _decibels(value: float) -> str:
        sign = "+" if value > 0 else "−" if value < 0 else ""
        return f"{sign}{_number(abs(value), 1)} dB"

    def proposals(self) -> list:
        engine, t = self.engine, self.t
        out = [PageBreak(), Paragraph("Propozycje lokalizacji", self.h1),
               Paragraph("Listy pomijają propozycje już włączone do scenariusza. Mapy pokazują zmianę wobec "
                         "tego scenariusza po włączeniu całej listy, policzoną modelem terenowym.", self.text)]
        for i, variant in enumerate(self.variants):
            block = [Paragraph(escape(variant["name"]), self.h2), Paragraph(escape(variant["note"]), self.small)]
            if variant["result"] is None:
                out += [*block, Paragraph("Brak propozycji do pokazania.", self.text)]
                continue
            gains = variant["letter"] == "D"
            rows = [[
                f"{variant['letter']}{n}", escape(item["gmina"]),
                escape(SITE_NAMES.get(item.get("place"), item.get("place") or "–")),
                f"{_number(item['moc_w'])} W", _number(item["new_population"]),
                f"{item['lat']:.5f}, {item['lon']:.5f}",
            ] for n, item in enumerate(variant["proposals"], 1)]
            table = self._table(["Nr", "Gmina", "Miejsce", "Moc", "Nowe osoby" if gains else "Ludność luki",
                                 "Szer., dł. geogr."], rows, [0.8, 2.6, 3.4, 1.2, 1.6, 2.8], left=4)
            picture = self._map(
                _change_classes(engine, self._terrain(self.now, t), self._terrain(variant["result"], t)), CHANGE,
                f"{variant['name']}: zmiana zasięgu, próg {t} dB(A)",
                self._markers(variant["proposals"], variant["letter"]),
                max(0.4, 0.78 - 0.023 * len(rows)))
            if i:
                out.append(PageBreak())
            out += [*block, table, Spacer(1, 8), KeepTogether(picture)]
        out.append(Paragraph("„Ludność luki” to osoby mieszkające w luce, a nie policzony zasięg nowej syreny. "
                             "„Nowe osoby” to mieszkańcy spoza zasięgu 65 dB(A), których obejmie dane miejsce po "
                             "uwzględnieniu wcześniejszych na liście. Dobór nie zna własności, zasilania ani stanu "
                             "dachu. Wysokość montażu propozycji przyjęto jako 12 m.", self.small))
        return out

    # -- syreny, montaż i koszty -------------------------------------------------------------

    def _gmina(self, item: dict) -> str | None:
        """Gmina według położenia; None poza obszarem."""
        found = self.engine.gmina_at(item["lon"], item["lat"])
        return found["nazwa"] if found else None

    def _on_building(self, item: dict) -> bool:
        cell = self.engine.data.surface_grid.index(*self.engine.project(item["lon"], item["lat"]))
        return bool(cell and self.engine.data.built[cell])

    def mounting(self) -> list:
        sirens = [{**self.engine.by_ref.get(s["nr_ref"], {}), **{k: v for k, v in s.items() if v is not None}}
                  for s in self.now.active]
        sirens = [{**s, "_gmina": gmina} for s in sirens if (gmina := self._gmina(s))]
        kinds = sorted({s.get("rodzaj_syreny") or "" for s in sirens})
        names = [escape(self.kinds.get(kind, kind) or "brak danych") for kind in kinds]
        powers = sorted({s["moc_w"] for s in sirens})

        def row(label: str, items: list[dict]) -> list[str]:
            heights = [s["wysokosc_nad_terenem_m"] for s in items]
            built = sum(self._on_building(s) for s in items)
            text = "–"
            if heights:
                text = " / ".join(_number(v, 1).removesuffix(",0")
                                  for v in (min(heights), float(np.median(heights)), max(heights)))
            return [label, _number(len(items)),
                    *(_number(sum((s.get("rodzaj_syreny") or "") == kind for s in items)) for kind in kinds),
                    text, _number(built), _number(len(items) - built)]
        gminy = [g["nazwa"] for g in self.meta["gminy"]]
        return [
            PageBreak(), Paragraph("Liczba syren i sposób montażu", self.h1),
            Paragraph(f"Syreny działające w tym scenariuszu, w granicach obszaru: <b>{len(sirens)}</b>.", self.text),
            self._table(["Gmina", "Syreny", *names, "Wysokość [m]: min. / mediana / maks.", "Na budynku",
                         "Poza budynkiem"],
                        [row("Razem", sirens),
                         *(row(escape(g), [s for s in sirens if s["_gmina"] == g]) for g in gminy)],
                        [2.8, 1.2, *[1.9] * len(kinds), 2.9, 1.5, 1.7], strong=(0,)),
            Paragraph("Ewidencja podaje wysokość montażu, ale nie jego sposób. „Na budynku” to oszacowanie: "
                      "współrzędne syreny wypadają w obrysie budynku z BDOT10k (kratka 10 m). „Poza budynkiem” "
                      "oznacza maszt, słup albo niedokładne współrzędne i wymaga sprawdzenia na miejscu.", self.small),
            Paragraph("Moc syren", self.h2),
            self._table(["Rodzaj", *(f"{_number(p)} W" for p in powers), "Razem"], [
                [name, *(_number(sum(s["moc_w"] == p and (s.get("rodzaj_syreny") or "") == kind for s in sirens))
                         for p in powers), _number(sum((s.get("rodzaj_syreny") or "") == kind for s in sirens))]
                for kind, name in zip(kinds, names)], [3, *[1.4] * len(powers), 1.4]),
        ]

    def _costs(self) -> dict[str, Any]:
        """Pozycje kosztowe scenariusza jako listy syren, żeby dało się je zliczyć także w gminach."""
        base = self.engine.by_ref
        added = list(_places([op for op in self.operations if op["operation"] == "add"]).values())
        stronger = [{**base[op["nr_ref"]], **{k: v for k, v in op.items() if v is not None}}
                    for op in self.operations if op["operation"] == "update"
                    and (op.get("moc_w") or 0) > base[op["nr_ref"]]["moc_w"]]
        replaced = {s["nr_ref"] for s in stronger}
        known = any("gsm" in s for s in self.engine.data.sirens)
        silent = [s for s in self.now.active if s["nr_ref"] in base and s["nr_ref"] not in replaced
                  and base[s["nr_ref"]].get("gsm") is False and self._gmina(s)]
        return {"added": added, "stronger": stronger, "gsm": silent, "gsm_known": known,
                "total": NEW_SIREN_PLN * (len(added) + len(stronger)) + GSM_PLN * len(silent)}

    def costs(self) -> list:
        t, key = self.t, f"ge{self.t}"
        cost = self._costs()
        added, stronger, silent = cost["added"], cost["stronger"], cost["gsm"]
        rows = [
            ["Nowe syreny dodane w scenariuszu", _number(len(added)), _money(NEW_SIREN_PLN),
             _money(NEW_SIREN_PLN * len(added))],
            ["Wymiana na syrenę większej mocy (założenie: jak nowa)", _number(len(stronger)),
             _money(NEW_SIREN_PLN), _money(NEW_SIREN_PLN * len(stronger))],
            ["Integracja działających syren bez GSM", _number(len(silent)) if cost["gsm_known"] else "brak danych",
             _money(GSM_PLN), _money(GSM_PLN * len(silent))],
            ["Razem", "", "", _money(cost["total"])],
        ]
        out = [
            PageBreak(), Paragraph("Szacunkowe koszty", self.h1),
            Paragraph("Stawki pochodzą z „Analizy kierunkowej SOiA” KG PSP i MSWiA (wersja 2 z 10 maja 2026 r.): "
                      f"{_money(NEW_SIREN_PLN)} za nową dużą syrenę, bez względu na moc, i {_money(GSM_PLN)} za "
                      "integrację istniejącej syreny bez GSM.", self.text),
            Paragraph("Ten scenariusz", self.h2),
            self._table(["Pozycja", "Liczba", "Stawka", "Koszt"], rows, [5.6, 1.5, 1.7, 2], strong=(3,)),
        ]
        if silent:
            out.append(Paragraph(
                f"KG PSP podaje dla modernizacji przedział 5–10 tys. zł. Przy górnej stawce integracja kosztowałaby "
                f"{_money(GSM_MAX_PLN * len(silent))}, a całość "
                f"{_money(cost['total'] + (GSM_MAX_PLN - GSM_PLN) * len(silent))}.", self.small))

        rows, per_gmina = [], []
        now = self.now.summary["population"][0][key]
        for variant in self.variants:
            places = _places(variant["proposals"])
            price = NEW_SIREN_PLN * len(places)
            per_gmina.append(Counter(self._gmina(item) for item in places.values()))
            if variant["result"] is None:
                rows.append([variant["name"], "0", "–", "–", _money(0), _money(cost["total"]), "–"])
                continue
            gain = variant["result"].summary["population"][0][key] - now
            loose = sum(item.get("place") in NO_BUILDING for item in places.values())
            named = all(item.get("place") for item in places.values())
            rows.append([
                variant["name"], _number(len(places)), _number(len(places) - loose) if named else "–",
                _number(loose) if named else "–", _money(price), _money(cost["total"] + price),
                _money(price / gain) if gain > 0 else "–",
            ])
        out += [
            Paragraph("Warianty rozbudowy", self.h2),
            self._table(["Dodatkowo", "Miejsca", "Na budynku", "Maszt lub brak budynku", "Koszt nowych syren",
                         "Razem ze scenariuszem", "Koszt na nową osobę"], rows, [3.2, 1.3, 1.5, 1.8, 2, 2.1, 1.8]),
            Paragraph(f"„Miejsca” liczą propozycje w tym samym punkcie jako jedną syrenę. „Nowa osoba” to mieszkaniec, "
                      f"który w modelu terenowym zyskuje zasięg co najmniej {t} dB(A).{self._kg_note()}", self.small),
            Paragraph("Koszty według gmin", self.h2),
        ]
        scenario = Counter(self._gmina(s) for s in (*added, *stronger))
        gsm = Counter(self._gmina(s) for s in silent)

        def line(label: str, new: int, quiet: int, extra: list[int]) -> list[str]:
            return [label, _money(NEW_SIREN_PLN * new), _money(GSM_PLN * quiet),
                    _money(NEW_SIREN_PLN * new + GSM_PLN * quiet), *(_money(NEW_SIREN_PLN * n) for n in extra)]
        gminy = [g["nazwa"] for g in self.meta["gminy"]]
        table = [line("Razem", len(added) + len(stronger), len(silent), [sum(c.values()) for c in per_gmina]),
                 *(line(escape(g), scenario[g], gsm[g], [c[g] for c in per_gmina]) for g in gminy)]
        outside = scenario[None]
        if outside:
            table.append(line("Poza obszarem", outside, 0, [0] * len(per_gmina)))
        short = {"N": "Dodatkowo: V13 krajowa", "V": "Dodatkowo: V13 na BDOT10k", "D": "Dodatkowo: dobór"}
        out += [
            self._table(["Gmina", "Nowe i wymieniane", "Integracja GSM", "Razem scenariusz",
                         *(short[v["letter"]] for v in self.variants)], table,
                        [2.8, 1.9, 1.8, 1.9, *[2] * len(self.variants)], strong=(0,)),
            Paragraph("To szacunek do rozmowy o zakresie, a nie kosztorys. KG PSP zastrzega, że stawki wymagają "
                      "uściślenia w studium wykonalności. Dokument nie określa, czy zawierają VAT, montaż i maszt, ani "
                      "nie podaje kosztu demontażu i przeniesienia syreny, więc te pozycje nie są policzone. Nie ma tu "
                      "też kosztów APN, LoRa/TETRA i utrzymania.", self.small),
        ]
        return out

    # -- koszt i efekt ------------------------------------------------------------------------

    def _new_curves(self) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Koszt i efekt trzech pełnych list, z efektem według modelu terenowego i według V10."""
        engine = self.engine
        data = engine.data
        if data.v10_loss is None or data.risk is None:
            return None
        everything = len(data.gmina.ravel())
        found = engine.place(
            self.operations, "all", self.power, everything, self.masts, self.lodging)["proposals"]
        v13 = engine.place(self.operations, "v13", self.power, everything, self.masts)["proposals"]

        def places(proposals: list[dict]) -> list[dict]:
            allowed = {op["nr_ref"] for op in _as_additions(engine, self.operations, proposals)}
            return list(_places([item for item in proposals if item["nr_ref"] in allowed]).values())
        lists = {"D": found, "N": places(data.proposals), "V": places(v13)}
        names = {"N": "Analiza krajowa V13", "V": "Metoda V13 na BDOT10k"}
        population = np.where(engine.mask, data.population, 0).astype(np.float64)
        inhabited = population > 0
        index = np.full(population.shape, -1, np.int32)
        index[inhabited] = np.arange(int(inhabited.sum()), dtype=np.int32)

        def terrain(item: dict) -> np.ndarray:
            x, y = engine.project(item["lon"], item["lat"])
            return engine._covered_people(x, y, item["moc_w"], index)
        # V10 ma jeden poziom na komórkę 100 m, więc wystarczy ludność zsumowana w tych komórkach.
        coarse = national._blocks(data.grid, population).sum(axis=(1, 3))
        step = int(national.V10_CELL_M / data.grid.cell)
        loss = data.v10_loss[::step, ::step] / 10.0

        def v10(item: dict) -> np.ndarray:
            source = (*engine.project(item["lon"], item["lat"]), item["moc_w"])
            levels = national.v10_levels(data.grid, loss, [source], THRESHOLDS[0])
            return np.flatnonzero((levels >= THRESHOLDS[0]) & (coarse > 0))

        def curve(reach: Any, left: np.ndarray, start: float, axis: str, known: dict[str, list]) -> dict[str, Any]:
            gains = {letter: known[letter] if letter in known else
                     [gain for _, gain in placement.choose([reach(i) for i in items], left, len(items))]
                     for letter, items in lists.items()}
            return {"name": "Dobór dla wszystkich", "price": NEW_SIREN_PLN, "axis": axis, "start": start,
                    "gains": gains["D"], "sizes": {k: len(v) for k, v in lists.items()},
                    "others": [{"letter": k, "name": names[k], "gains": gains[k]} for k in names]}
        uncovered = np.where(self.now.best >= engine.codes[THRESHOLDS[0]], 0, population)[inhabited]
        outside = np.where(engine.v10_levels(self.now.key, self.now.active) >= THRESHOLDS[0], 0, coarse).ravel()
        return (
            curve(terrain, uncovered, self.now.summary["population"][0]["ge65"],
                  "nowi mieszkańcy w zasięgu 65 dB(A) według modelu terenowego",
                  {"D": [item["new_population"] for item in found]}),
            curve(v10, outside, self.now.summary["v10_bdot"]["ge65"],
                  "nowi mieszkańcy w zasięgu 65 dB(A) według V10 z BDOT10k", {}),
        )

    def _list_table(self, terrain: dict[str, Any], v10: dict[str, Any]) -> Table:
        """Całe listy obok siebie i dobór ograniczony do tej samej liczby syren."""
        def series(curve: dict[str, Any]) -> dict[str, tuple[str, list[float]]]:
            return {"D": (curve["name"], curve["gains"]),
                    **{o["letter"]: (o["name"], o["gains"]) for o in curve["others"]}}
        ours, theirs, rows = series(terrain), series(v10), []
        for letter in ("N", "V", "D"):
            size = terrain["sizes"][letter]
            if not size:
                continue
            gain, other = sum(ours[letter][1]), sum(theirs[letter][1])
            rows.append([
                ours[letter][0], _number(size), _money(size * NEW_SIREN_PLN), _number(gain), _number(other),
                _money(size * NEW_SIREN_PLN / gain) if gain else "–",
                _money(size * NEW_SIREN_PLN / other) if other else "–",
                "–" if letter == "D" else _number(sum(ours["D"][1][:size])),
            ])
        return self._table(["Cała lista", "Miejsca", "Koszt", "Nowe osoby, model terenowy", "Nowe osoby, V10",
                            "Koszt na osobę, terenowy", "Koszt na osobę, V10",
                            "Dobór przy tej liczbie syren, terenowy"],
                           rows, [2.6, 1.2, 1.9, 1.7, 1.5, 1.7, 1.6, 2])

    def _gsm_curve(self) -> dict[str, Any] | None:
        """Doposażanie działających syren w GSM, od obejmującej najwięcej osób bez takiej syreny."""
        engine, cost = self.engine, self._costs()
        if not cost["gsm"]:
            return None
        population = np.where(engine.mask, engine.data.population, 0).astype(np.float64)
        index = np.arange(population.size).reshape(population.shape)

        def cells(siren: dict) -> np.ndarray:
            fp = engine.footprint(siren)
            rows, cols = fp.levels.shape
            window = index[fp.row0 : fp.row0 + rows, fp.col0 : fp.col0 + cols]
            return window[fp.levels >= engine.codes[THRESHOLDS[0]]]
        # Nowe i wymienione syreny mają już GSM, tak jak w zestawieniu kosztów.
        replaced = {s["nr_ref"] for s in cost["stronger"]}
        left = population.ravel().copy()
        for siren in self.now.active:
            known = engine.by_ref.get(siren["nr_ref"], {})
            if known.get("gsm") is not False or siren["nr_ref"] in replaced:
                left[cells(siren)] = 0
        chosen = placement.choose([cells(s) for s in cost["gsm"]], left, len(cost["gsm"]))
        return {
            "name": "Integracja syren bez GSM", "price": GSM_PLN, "others": [],
            "axis": "dodatkowi mieszkańcy w zasięgu syreny z GSM", "gains": [gain for _, gain in chosen],
            "start": float(population.sum() - left.sum()), "available": len(cost["gsm"]),
        }

    def _stage_table(self, curve: dict[str, Any], unit: str, reach: str) -> Table:
        people = self.now.summary["population"][0]["total"]
        total, rows, before = [0.0, *np.cumsum(curve["gains"])], [], 0
        for part, n in _stages(curve["gains"]):
            step = total[n] - total[before]
            rows.append([
                f"{part:.0%}", _number(n), _money(n * curve["price"]), _number(total[n]),
                f"{_number(100 * (curve['start'] + total[n]) / people, 1)}%",
                "–" if step <= 0 else _money(each) if (each := (n - before) * curve["price"] / step) >= 10
                else f"{_number(each, 1)}\u00a0zł",
            ])
            before = n
        return self._table(["Część możliwego efektu", unit, "Koszt narastająco", "Mieszkańcy narastająco", reach,
                            "Koszt na osobę w tym etapie"], rows, [2, 1.5, 2, 2, 2.2, 2.2])

    def pareto(self) -> list:
        both, gsm = self._new_curves(), self._gsm_curve()
        new = both[0] if both else None
        curves = [curve for curve in (new, gsm) if curve and sum(curve["gains"]) > 0]
        if not curves:
            return []
        out = [
            PageBreak(), Paragraph("Koszt i efekt: krzywa Pareto", self.h1),
            Paragraph("Pozycje są ułożone od tej, która obejmuje najwięcej nowych osób. Im bardziej płaska krzywa, "
                      "tym mniej osób przybywa za te same pieniądze.", self.text),
        ]
        if new in curves:
            n = _stages(new["gains"], (0.8,))[0][1]
            out += [
                Paragraph("Nowe syreny", self.h2),
                Paragraph(f"80% możliwego efektu daje pierwsze <b>{n}</b> z {len(new['gains'])} miejsc, za "
                          f"<b>{_money(n * NEW_SIREN_PLN)}</b>.", self.text),
                _Curve(self, new, 185), self._stage_table(new, "Nowe syreny", "Zasięg w obszarze"),
                Paragraph(f"Efekt i etapy dotyczą doboru dla wszystkich: syreny {_number(self.power)} W po "
                          f"{_money(NEW_SIREN_PLN)}. Lista kończy się, gdy następne miejsce nie obejmie już ani jednej "
                          "nowej osoby. Litery stoją tam, gdzie lista V13 osiąga 99% swojego efektu w tym samym modelu "
                          "terenowym, z mocami z tabeli krajowej.", self.small),
            ]
            v10 = both[1]
            if sum(v10["gains"]) > 0:
                out.append(KeepTogether([
                    Paragraph("Te same miejsca według modelu V10", self.h2), _Curve(self, v10, 170),
                    Paragraph("Metoda V13 szuka luk właśnie według V10, dlatego jej wskazania trzeba ocenić także tym "
                              "modelem. Miejsca są te same co wyżej, ale ułożone od najlepszego według V10. Dobór dla "
                              "wszystkich wybiera miejsca modelem terenowym, więc tutaj nie jest najlepszy możliwy.",
                              self.small),
                ]))
            out.append(KeepTogether([
                Paragraph("Porównanie list", self.h2), self._list_table(*both),
                Paragraph("V13 szuka miejsc tylko w strefach powodziowych, więc obejmuje mniej osób za tę samą kwotę. To "
                          "inny cel, a nie błąd metody. „Dobór przy tej liczbie syren” to efekt tylu pierwszych miejsc "
                          "z doboru, ile ma dana lista. Tu V13 na BDOT10k ma wszystkie wskazania, a w rozdziale "
                          "„Propozycje lokalizacji” tyle, ile wybrano w panelu.", self.small),
            ]))
        if gsm in curves:
            n, count = _stages(gsm["gains"], (0.8,))[0][1], len(gsm["gains"])
            rest = gsm["available"] - count
            note = (f" Pozostałe syreny bez GSM ({rest}) nie obejmują nikogo więcej, ale dają rezerwę na wypadek awarii."
                    if rest else "")
            out += [
                Paragraph("Osprzęt: integracja istniejących syren", self.h2),
                Paragraph(f"80% możliwego efektu daje pierwsze <b>{n}</b> z {gsm['available']} syren bez GSM, za "
                          f"<b>{_money(n * GSM_PLN)}</b>.", self.text),
                _Curve(self, gsm, 145), self._stage_table(gsm, "Syreny", "W zasięgu syreny z GSM"),
                Paragraph(f"Stawka KG PSP {_money(GSM_PLN)} obejmuje moduł, uruchomienie i integrację. Osprzęt nie "
                          "zwiększa zasięgu dźwięku. Efektem jest tu liczba mieszkańców, których syrenę można uruchomić "
                          f"przez GSM.{note}", self.small),
            ]
        out.append(Paragraph("Na wykresach pominięto ostatni 1% efektu.", self.small))
        return out

    def _kg_note(self) -> str:
        """KG PSP wycenia tylko kandydatów z decyzją „nowa syrena”; resztę kieruje do sprawdzenia."""
        notes = []
        for variant in self.variants:
            items = [item for item in variant["proposals"] if item.get("action")]
            if items:
                buy = sum(item["action"] == "nowa_syrena" for item in items)
                notes.append(f"{variant['name']}: {buy} z {len(items)}")
        if not notes:
            return ""
        return (" Tutaj wyceniono wszystkie miejsca. Metoda KG PSP zaleca od razu zakup tylko części z nich ("
                + escape("; ".join(notes)) + "), a pozostałe najpierw do sprawdzenia w terenie, bez kosztu zakupu.")

    def sirens(self) -> list:
        operations = {op["nr_ref"]: op["operation"] for op in self.operations}
        only, active = self.now.summary["only_covered_by"], {s["nr_ref"]: s for s in self.now.active}
        gminy = {g["nazwa"] for g in self.meta["gminy"]}
        items = [s for s in self.engine.data.sirens if s["in_powiat"]]
        items += [{**op, "gmina": self.engine.gmina_at(op["lon"], op["lat"])["nazwa"]}
                  for op in self.operations if op["operation"] == "add"]
        owners = any(s.get("wlasciciel") for s in items)
        names = {"add": "dodana", "disable": "wyłączona", "update": "zmieniona"}
        rows = []
        for siren in sorted(items, key=lambda s: (s["gmina"], s["nr_ref"])):
            ref = siren["nr_ref"]
            now = {**siren, **active.get(ref, {}), "gmina": siren["gmina"]}
            kind = now.get("rodzaj_syreny") or ""
            rows.append([
                escape(now["gmina"] + ("" if now["gmina"] in gminy else " (do sprawdzenia)")), escape(ref),
                escape(self.kinds.get(kind, kind)), *([escape(siren.get("wlasciciel") or "–")] if owners else []),
                names.get(operations.get(ref), "z ewidencji"), _number(now["moc_w"]),
                _number(now["wysokosc_nad_terenem_m"], 1).removesuffix(",0"),
                _number(only[ref]) if ref in only else "–",
            ])
        near = [s["nr_ref"] for s in self.engine.data.sirens if not s["in_powiat"]]
        off = sum(operations.get(ref) == "disable" for ref in near)
        kinds = Counter(row[2] for row in rows)
        silent = sum(operations.get(s["nr_ref"]) == "disable" for s in items)
        return [
            PageBreak(), Paragraph("Syreny w obszarze", self.h1),
            Paragraph(f"Liczba syren: {len(rows)} ({escape(', '.join(f'{k or 'brak rodzaju'}: {n}' for k, n in kinds.most_common()))}"
                      f"{f'; wyłączone w scenariuszu: {silent}' if silent else ''}). "
                      f"Wynik uwzględnia też syreny do 10 km poza obszarem: {len(near) - off}"
                      f"{f', wyłączone: {off}' if off else ''}.", self.text),
            self._table(["Gmina", "Numer", "Rodzaj", *(["Właściciel"] if owners else []), "Stan", "Moc [W]",
                         "Wys. [m]", "Tylko ona"],
                        rows, [2.4, 3.1, 1.9, *([2.5] if owners else []), 1.7, 1.3, 1.4, 1.5],
                        left=5 if owners else 4),
            Paragraph("„Tylko ona” to osoby, które w modelu terenowym słyszą co najmniej 65 dB(A) tylko z tej syreny.",
                      self.small),
        ]

    def method(self) -> list:
        sources = "".join(f"<br/>• {escape(text)}" for text in self.meta["sources"])
        return [KeepTogether([
            Paragraph("Ograniczenia i źródła", self.h1),
            Paragraph("To model planistyczny, a nie pomiar. Nie jest skalibrowany pomiarami w terenie, nie uwzględnia "
                      "wiatru, inwersji, odbić ani kierunkowości syren. Powyżej 1 km od syreny wynik jest "
                      "ekstrapolacją. Każda lokalizacja wymaga sprawdzenia na miejscu.", self.text),
            Paragraph(f"Źródła:{sources}", self.small),
        ])]

    def _footer(self, canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setFont(self.regular, 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(15 * mm, 9 * mm, f"{self.area}, {self.when:%d.%m.%Y}. Model planistyczny, nie pomiar.")
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Strona {document.page}")
        canvas.restoreState()

    def build(self) -> bytes:
        story = [*self.summary(), KeepTogether(self.gminy()), *self.changes(), *self.maps(), *self.hearing(),
                 *self.measured(),
                 *self.proposals(), *self.mounting(), *self.costs(), *self.pareto(), *self.sirens(), *self.method()]
        buffer = io.BytesIO()
        SimpleDocTemplate(
            buffer, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
            title=f"Raport z analizy zasięgu syren: {self.area}", author="SOIA live", lang="pl-PL",
        ).build(story, onFirstPage=self._footer, onLaterPages=self._footer)
        return buffer.getvalue()


def build_report(engine: Engine, operations: list[dict[str, Any]], *, name: str = "", threshold: int = 65,
                 power: int = 900, count: int = 5, masts: bool = True,
                 background: list[float] | None = None,
                 measurements: list[dict[str, Any]] | None = None, lodging: bool = False) -> bytes:
    return _Report(engine, operations, name, threshold, power, count, masts, background,
                   measurements, lodging).build()
