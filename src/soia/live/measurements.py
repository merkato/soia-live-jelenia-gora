"""Pomiary głośności syren w terenie i porównanie ich z modelem.

Porównanie zawsze dotyczy syren z ewidencji, bo tylko one mogły zostać zmierzone; zmiany
ze scenariusza nie mają na nie wpływu. Różnica to pomiar minus model, więc wartość ujemna
oznacza, że model zawyża.
"""

from __future__ import annotations

import csv
import io
import json
import math
import secrets
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from soia.inventory import InventoryUpdateError

from . import noise
from .acoustics import decode_level
from .engine import Engine

ALL_SIRENS = "*"             # próba ogólna: działały wszystkie syreny z ewidencji
MIN_ABOVE_NOISE_DB = 3.0     # przy mniejszej różnicy nie da się oddzielić syreny od tła
MAX_PER_AREA = 2000
FEW = 10                     # poniżej tej liczby średnia niewiele mówi o modelu
BANDS_M = ((0, 500, "do 500 m"), (500, 1000, "500–1000 m"), (1000, math.inf, "ponad 1 km"))
CSV_FIELDS = (
    "point", "siren", "kind", "measured_at", "lat", "lon", "level_db", "background_db", "sti",
    "wind_ms", "wind_dir", "temperature_c", "humidity", "note",
)
RESULT_FIELDS = ("corrected_db", "model_db", "difference_db", "distance_m")


class Measurement(BaseModel):
    """Jeden pomiar: mikrofon na wysokości 1,5 m, poziom równoważny LAeq w czasie emisji."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    point: str = Field("", max_length=80)
    siren: str = Field(min_length=1, max_length=80)
    kind: Literal["sygnał", "głos"] = "sygnał"
    measured_at: datetime
    lat: float = Field(ge=48.5, le=55.2)
    lon: float = Field(ge=13.5, le=24.5)
    level_db: float = Field(ge=20, le=140)
    background_db: float | None = Field(None, ge=10, le=120)
    sti: float | None = Field(None, ge=0, le=1)
    wind_ms: float | None = Field(None, ge=0, le=60)
    wind_dir: float | None = Field(None, ge=0, le=360)
    temperature_c: float | None = Field(None, ge=-40, le=50)
    humidity: float | None = Field(None, ge=0, le=100)
    note: str = Field("", max_length=300)

    @field_validator("measured_at")
    @classmethod
    def local_minutes(cls, value: datetime) -> datetime:
        """Czas miejscowy z dokładnością do minuty, bez strefy."""
        return value.replace(tzinfo=None, second=0, microsecond=0)

    def row(self) -> dict[str, Any]:
        return {**self.model_dump(), "measured_at": self.measured_at.isoformat(timespec="minutes")}


def check(engine: Engine, item: Measurement) -> None:
    if item.siren != ALL_SIRENS and item.siren not in engine.by_ref:
        raise InventoryUpdateError(f"{item.siren}: takiej syreny nie ma w ewidencji")
    if engine.gmina_at(item.lon, item.lat) is None:
        raise InventoryUpdateError("Punkt pomiaru leży poza obszarem modelu")
    if item.background_db is not None and item.background_db > item.level_db:
        raise InventoryUpdateError("Hałas tła nie może być głośniejszy od zmierzonego poziomu z syreną")


class MeasurementStore:
    """Pomiary leżą w tej samej bazie co analizy, więc obejmuje je ta sama kopia zapasowa."""

    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS measurements "
                "(id TEXT PRIMARY KEY, area TEXT NOT NULL, author TEXT NOT NULL, "
                "saved TEXT NOT NULL, data TEXT NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS measurements_area ON measurements(area)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def list(self, area: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id,author,data FROM measurements WHERE area=?", (area,)
            ).fetchall()
        items = [{**json.loads(data), "id": key, "author": author} for key, author, data in rows]
        return sorted(items, key=lambda i: (i["measured_at"], i["point"], i["id"]))

    def add(self, area: str, author: str, items: Iterable[Measurement]) -> list[str]:
        """Dodaje pomiary, których jeszcze nie ma; ponowny import tego samego pliku nic nie powiela."""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        added = []
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            known = {row[0] for row in db.execute(
                "SELECT data FROM measurements WHERE area=?", (area,))}
            for item in items:
                data = json.dumps(item.row(), ensure_ascii=False, sort_keys=True)
                if data in known:
                    continue
                if len(known) >= MAX_PER_AREA:
                    raise InventoryUpdateError(f"Obszar może mieć najwyżej {MAX_PER_AREA} pomiarów")
                known.add(data)
                added.append(secrets.token_urlsafe(9))
                db.execute("INSERT INTO measurements(id,area,author,saved,data) VALUES (?,?,?,?,?)",
                           (added[-1], area, author, now, data))
        return added

    def replace(self, area: str, identifier: str, item: Measurement) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute(
                "UPDATE measurements SET data=?, saved=? WHERE id=? AND area=?",
                (json.dumps(item.row(), ensure_ascii=False, sort_keys=True),
                 datetime.now(UTC).isoformat(timespec="seconds"), identifier, area),
            ).rowcount > 0

    def delete(self, area: str, identifier: str) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM measurements WHERE id=? AND area=?",
                              (identifier, area)).rowcount > 0


# -- porównanie ------------------------------------------------------------------------


def without_noise(level: float, background: float | None) -> float | None:
    """Poziom samej syreny; None, gdy jest zbyt blisko tła. Bez pomiaru tła zostaje odczyt."""
    if background is None:
        return level
    if level - background < MIN_ABOVE_NOISE_DB:
        return None
    return 10 * math.log10(10 ** (level / 10) - 10 ** (background / 10))


def compare(engine: Engine, item: dict[str, Any]) -> dict[str, Any]:
    """Pomiar z poziomem z modelu; `status` mówi, dlaczego różnicy nie ma."""
    x, y = engine.project(item["lon"], item["lat"])
    cell = engine.data.grid.index(x, y)
    inside = cell is not None and bool(engine.mask[cell])
    siren = engine.by_ref.get(item["siren"])
    corrected = without_noise(item["level_db"], item["background_db"])
    code, distance = 0, None
    if siren is not None:
        sx, sy = engine.project(float(siren["lon"]), float(siren["lat"]))
        distance = round(math.hypot(sx - x, sy - y))
        if inside:
            fp = engine.footprint(siren)
            row, col = cell[0] - fp.row0, cell[1] - fp.col0
            if 0 <= row < fp.levels.shape[0] and 0 <= col < fp.levels.shape[1]:
                code = int(fp.levels[row, col])
    elif item["siren"] == ALL_SIRENS and inside:
        code = int(engine.baseline.best[cell])
    model = float(decode_level(np.uint8(code))) if code else None
    if not inside:
        status = "outside"
    elif siren is None and item["siren"] != ALL_SIRENS:
        status = "no_siren"
    elif corrected is None:
        status = "near_background"
    else:
        status = "ok" if model is not None else "below_model"
    surroundings = None
    if inside and engine.data.noise is not None:
        surroundings = noise.CLASSES[int(engine.data.noise[cell]) - 1][0]
    gmina = engine.gmina_at(item["lon"], item["lat"])
    background = item["background_db"]
    return {
        **item,
        "gmina": gmina["nazwa"] if gmina else "",
        "distance_m": distance,
        "surroundings": surroundings,
        "corrected_db": None if corrected is None else round(corrected, 1),
        "model_db": model,
        "difference_db": round(corrected - model, 1) if status == "ok" else None,
        "margin_db": None if background is None else round(item["level_db"] - background, 1),
        "status": status,
    }


def _statistics(differences: list[float]) -> dict[str, Any]:
    values = np.array(differences, dtype=float)
    return {
        "count": len(values),
        "mean": round(float(values.mean()), 1),
        "spread": round(float(values.std(ddof=1)), 1) if len(values) > 1 else None,
        "within5": int((np.abs(values) <= 5).sum()),
    }


def summarise(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Średnia różnica i rozrzut, osobno dla sygnału i głosu, a dla sygnału także w grupach."""
    def group(name: str, test: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
        found = [i["difference_db"] for i in used if test(i)]
        return [{"name": name, **_statistics(found)}] if found else []

    result: dict[str, Any] = {"few": FEW}
    for key, kind in (("signal", "sygnał"), ("voice", "głos")):
        own = [i for i in items if i["kind"] == kind]
        used = [i for i in own if i["status"] == "ok"]
        result[key] = {
            "total": len(own),
            "skipped": len(own) - len(used),
            "all": _statistics([i["difference_db"] for i in used]) if used else None,
        }
    used = [i for i in items if i["kind"] == "sygnał" and i["status"] == "ok"]
    result["distance"] = [row for low, high, name in BANDS_M for row in group(
        name, lambda i, low=low, high=high: i["distance_m"] is not None and low <= i["distance_m"] < high)]
    result["distance"] += group("wszystkie syreny naraz", lambda i: i["siren"] == ALL_SIRENS)
    result["surroundings"] = [
        row for name, _ in noise.CLASSES for row in group(name, lambda i, name=name: i["surroundings"] == name)
    ]
    return result


# -- CSV ---------------------------------------------------------------------------------


def write_table(items: list[dict[str, Any]]) -> str:
    """CSV dla polskiego Excela: średnik, przecinek dziesiętny i znacznik UTF-8."""
    def cell(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (int, float)):
            return str(value).replace(".", ",")
        # Tekst zaczynający się jak formuła arkusz mógłby wykonać.
        return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r", "'") else value
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow([*CSV_FIELDS, *RESULT_FIELDS])
    writer.writerows([cell(item[name]) for name in (*CSV_FIELDS, *RESULT_FIELDS)] for item in items)
    return "\ufeff" + out.getvalue()


def read_table(content: bytes) -> list[Measurement]:
    """Czyta CSV z przecinkiem albo średnikiem; kolumny wynikowe są pomijane."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1250", errors="replace")
    header = text.split("\n", 1)[0]
    delimiter = ";" if header.count(";") >= header.count(",") else ","
    numbers = {"lat", "lon", "level_db", "background_db", "sti", "wind_ms", "wind_dir",
               "temperature_c", "humidity"}
    items = []
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        missing = {"siren", "measured_at", "lat", "lon", "level_db"} - set(reader.fieldnames or ())
        if missing:
            raise InventoryUpdateError(f"W pliku brakuje kolumn: {', '.join(sorted(missing))}")
        for row in reader:
            values = {k: v.strip() for k, v in row.items() if k in CSV_FIELDS and v and v.strip()}
            if not values:
                continue
            for name, value in values.items():
                if name in numbers:
                    values[name] = value.replace(",", ".")
                elif value.startswith("'"):
                    values[name] = value[1:]
            try:
                items.append(Measurement.model_validate(values))
            except ValueError as error:
                fields = {str(e["loc"][0]) for e in error.errors() if e["loc"]}  # type: ignore[attr-defined]
                raise InventoryUpdateError(
                    f"Wiersz {reader.line_num}: niepoprawne pola {', '.join(sorted(fields))}"
                ) from error
            if len(items) > MAX_PER_AREA:
                raise InventoryUpdateError(f"Plik może mieć najwyżej {MAX_PER_AREA} pomiarów")
    except csv.Error as error:
        raise InventoryUpdateError(f"Niepoprawny CSV: {error}") from error
    if not items:
        raise InventoryUpdateError("Plik nie zawiera pomiarów")
    return items
