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

from . import national
from .engine import THRESHOLDS, Engine, Result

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
CHANGE = {
    1: ("#dadde2", "bez zmian, w zasięgu"), 2: ("#a9afb8", "bez zmian, poza zasięgiem"),
    3: ("#008300", "nowy zasięg"), 4: ("#eb6834", "utracony zasięg"),
}
MARKERS = {
    "active": ("#17202b", "syrena"), "outside": ("#7b8591", "syrena poza obszarem"),
    "edited": ("#e08a00", "syrena zmieniona"), "added": ("#0a7d0a", "syrena dodana"),
    "off": ("#ffffff", "syrena wyłączona"), "proposal": ("#ffffff", "propozycja (numer z tabeli)"),
}
SITE_NAMES = {
    "school": "szkoła", "kindergarten": "przedszkole", "office": "biuro lub urząd",
    "public": "budynek publiczny", "civic": "budynek publiczny", "fire_station": "remiza",
    "city_hall": "ratusz", "government": "urząd", "sports_centre": "obiekt sportowy",
    "transportation": "transport",
}
# Nazwy rodzaju syreny takie jak w panelu; brak wpisu oznacza nazwę z ewidencji.
SIREN_KINDS: dict[str, str] = {"analogowa": "mechaniczna", "cyfrowa": "elektroniczna"}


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


def _share(row: dict[str, Any], threshold: int) -> str:
    total = row["total"]
    return f"{_number(100 * row[f'ge{threshold}'] / total if total else 0, 1)}%"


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
        c.setStrokeColor({"off": colors.HexColor("#c0392b"), "proposal": colors.HexColor("#0a7d0a")}
                         .get(state, colors.white))
        radius = size * 0.32
        if state == "proposal":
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
              masts: bool) -> list[dict[str, Any]]:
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
            f"{', także maszty wolnostojące' if masts else ', tylko budynki publiczne'}.",
            engine.place(operations, "all", power, count, masts)["proposals"],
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


class _Report:
    def __init__(self, engine: Engine, operations: list[dict], name: str, threshold: int,
                 power: int, count: int, masts: bool):
        self.engine, self.operations, self.name, self.t = engine, operations, name, threshold
        self.base, self.now = engine.baseline, engine.evaluate(operations)
        self.changed = bool(operations)
        self.variants = _variants(engine, operations, power, count, masts)
        self.regular, self.bold = _fonts()
        self.atlas = _Atlas(engine, self.regular, self.bold)
        self.has_v10_bdot = engine.data.v10_loss is not None
        self.v10_base = self._v10(self.base)
        self.v10_now = self._v10(self.now)
        self.meta = engine.data.meta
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

    def _markers(self, proposals: list[dict] = (), letter: str = "") -> list[tuple]:
        operations = {op["nr_ref"]: op for op in self.operations}
        engine, markers = self.engine, []
        for siren in sorted(self.engine.data.sirens, key=lambda s: s["in_powiat"]):
            op = operations.get(siren["nr_ref"], {})
            state = {"disable": "off", "update": "edited"}.get(
                op.get("operation"), "active" if siren["in_powiat"] else "outside")
            moved = {**siren, **{k: op[k] for k in ("lat", "lon") if op.get(k) is not None}}
            markers.append((*engine.project(moved["lon"], moved["lat"]), state, ""))
        for op in self.operations:
            if op["operation"] == "add":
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
            Paragraph(f"Warianty rozbudowy, co najmniej {t} dB(A)", self.h2),
            self._variant_table(),
            Paragraph("Każdy wariant to ten scenariusz z włączonymi wszystkimi propozycjami z danej listy. "
                      "Listy mają różną liczbę i moc syren, więc porównuj też zysk na jedną syrenę.", self.small),
        ]
        return out

    def _variant_table(self) -> Table:
        t = self.t
        key = f"ge{t}"
        now = self.now.summary
        rows = [["Ten scenariusz", "–", _share(now["population"][0], t), "–", "–",
                 _share(now["v10_bdot"], t) if self.has_v10_bdot else "–"]]
        for variant in self.variants:
            if variant["result"] is None:
                rows.append([variant["name"], "0", "brak propozycji", "–", "–", "–"])
                continue
            summary, count = variant["result"].summary, len(variant["proposals"])
            gain = summary["population"][0][key] - now["population"][0][key]
            rows.append([
                variant["name"], str(count), _share(summary["population"][0], t), _signed(gain),
                _number(gain / count), _share(summary["v10_bdot"], t) if self.has_v10_bdot else "–",
            ])
        return self._table(["Wariant", "Nowe syreny", "Model terenowy", "Zysk, os.", "Na syrenę, os.",
                            "V10 z BDOT10k"], rows, [4, 1.8, 2.2, 1.7, 2, 2])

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
                escape(SIREN_KINDS.get(kind, kind)), *([escape(siren.get("wlasciciel") or "–")] if owners else []),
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
        story = [*self.summary(), KeepTogether(self.gminy()), *self.changes(), *self.maps(), *self.proposals(),
                 *self.sirens(), *self.method()]
        buffer = io.BytesIO()
        SimpleDocTemplate(
            buffer, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
            title=f"Raport z analizy zasięgu syren: {self.area}", author="SOIA live", lang="pl-PL",
        ).build(story, onFirstPage=self._footer, onLaterPages=self._footer)
        return buffer.getvalue()


def build_report(engine: Engine, operations: list[dict[str, Any]], *, name: str = "", threshold: int = 65,
                 power: int = 900, count: int = 5, masts: bool = True) -> bytes:
    return _Report(engine, operations, name, threshold, power, count, masts).build()
