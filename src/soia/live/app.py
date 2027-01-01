"""API i interfejs WWW modelu interaktywnego: jeden zestaw danych, jeden użytkownik, bez logowania.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import tempfile
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from soia.data import write_csv
from soia.inventory import InventoryUpdateError, read_updates

from .areas import Areas, area_label
from .engine import MAX_DEVICES, NEW_KIND, Engine, in_use
from .measurements import (
    Measurement,
    MeasurementStore,
    check,
    compare,
    read_table,
    summarise,
    write_table,
)
from .noise import CLASSES as NOISE_CLASSES
from .noise import MAX_DB, MIN_DB
from .report import NEW_SIREN_PLN, build_report

STATIC = Path(__file__).with_name("static")
CSV_FIELDS = [
    "operation", "nr_ref", "teryt_gmi", "lat", "lon", "rodzaj_syreny", "moc_w",
    "wysokosc_nad_terenem_m", "reason",
]
MAX_BODY = 512 * 1024
PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # OpenStreetMap wymaga adresu strony, więc nie można go wyłączyć całkiem.
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'; img-src 'self' data: blob: "
        "https://tile.openstreetmap.org https://mapy.geoportal.gov.pl"
    ),
}


class Operation(BaseModel):
    """Wiersz nakładki; zakresy jak w inventory-updates.schema.json."""

    model_config = ConfigDict(extra="ignore")

    operation: Literal["add", "update", "disable"]
    nr_ref: str = Field(min_length=1, max_length=80)
    lat: float | None = Field(None, ge=48.5, le=55.2)
    lon: float | None = Field(None, ge=13.5, le=24.5)
    moc_w: float | None = Field(None, ge=300, le=5500)
    wysokosc_nad_terenem_m: float | None = Field(None, ge=3, le=30)
    rodzaj_syreny: str | None = Field(None, max_length=60)
    reason: str = Field("", max_length=300)
    active: bool = True   # False: planowana syrena wyłączona na próbę


NoiseLevel = Annotated[float, Field(ge=MIN_DB, le=MAX_DB)]


class Scenario(BaseModel):
    operations: list[Operation] = Field(default_factory=list, max_length=500)
    # Własne poziomy hałasu tła w dB(A), po jednym na rodzaj terenu; None = domyślne.
    background: list[NoiseLevel] | None = Field(
        None, min_length=len(NOISE_CLASSES), max_length=len(NOISE_CLASSES)
    )

    def rows(self) -> list[dict]:
        return [op.model_dump() for op in self.operations]


class PointQuery(Scenario):
    lat: float
    lon: float


class Device(BaseModel):
    moc_w: Literal[300, 600, 900, 1200]
    count: int = Field(ge=0, le=MAX_DEVICES)


class PlacementQuery(Scenario):
    mode: Literal["v13", "all", "plan"]
    moc_w: Literal[300, 600, 900, 1200] = 900
    count: int = Field(5, ge=1, le=30)
    masts: bool = True
    lodging: bool = False
    # Tylko tryb „plan”: posiadane syreny i teren (kod powiatu lub gminy, pusty = cały obszar).
    devices: list[Device] = Field(default_factory=list, max_length=4)
    scope: str = Field("", pattern=r"^(\d{4}|\d{7})?$")


class ReportQuery(Scenario):
    name: str = Field("", max_length=160)
    threshold: Literal[65, 70, 75] = 65
    moc_w: Literal[300, 600, 900, 1200] = 900
    count: int = Field(5, ge=1, le=30)
    masts: bool = True
    lodging: bool = False


class SavedScenario(Scenario):
    name: str = Field(min_length=1, max_length=120)


class ScenarioStore:
    """Zapisane analizy; każda należy do jednego obszaru; kolumna autora zostaje pusta."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS scenarios "
                "(id TEXT PRIMARY KEY, name TEXT, created TEXT, operations TEXT, "
                "area TEXT, author TEXT, background TEXT)"
            )
            known = {row[1] for row in db.execute("PRAGMA table_info(scenarios)")}
            for column in ("area", "author", "background"):
                if column not in known:
                    db.execute(f"ALTER TABLE scenarios ADD COLUMN {column} TEXT")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def adopt(self, area: str) -> None:
        """Zapisy sprzed podziału na obszary należą do jedynego obszaru, jaki wtedy był."""
        with closing(self._connect()) as db, db:
            db.execute("UPDATE scenarios SET area=? WHERE area IS NULL", (area,))

    def save(self, area: str, author: str, scenario: SavedScenario) -> str:
        identifier = secrets.token_urlsafe(9)
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO scenarios(id,name,created,operations,area,author,background) "
                "VALUES (?,?,?,?,?,?,?)",
                (identifier, scenario.name, datetime.now(UTC).isoformat(timespec="seconds"),
                 json.dumps(scenario.rows(), ensure_ascii=False), area, author,
                 json.dumps(scenario.background)),
            )
        return identifier

    def replace(self, area: str, identifier: str, scenario: SavedScenario) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute(
                "UPDATE scenarios SET name=?, created=?, operations=?, background=? WHERE id=? AND area=?",
                (scenario.name, datetime.now(UTC).isoformat(timespec="seconds"),
                 json.dumps(scenario.rows(), ensure_ascii=False),
                 json.dumps(scenario.background), identifier, area),
            ).rowcount > 0

    def delete(self, area: str, identifier: str) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute(
                "DELETE FROM scenarios WHERE id=? AND area=?", (identifier, area)
            ).rowcount > 0

    def list(self, area: str) -> list[dict]:
        """Zapisane analizy od ostatnio zapisanej; `created` to czas ostatniego zapisu."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id,name,created,operations,author FROM scenarios WHERE area=? "
                "ORDER BY created DESC, rowid DESC", (area,)
            ).fetchall()
        return [
            {"id": row[0], "name": row[1], "created": row[2], "changes": len(json.loads(row[3])),
             "author": row[4] or ""}
            for row in rows
        ]

    def load(self, area: str, identifier: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT id,name,created,operations,author,background FROM scenarios "
                "WHERE id=? AND area=?",
                (identifier, area),
            ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "name": row[1], "created": row[2],
                "operations": json.loads(row[3]), "author": row[4] or "",
                "background": json.loads(row[5] or "null")}


def area_engine(area: str, request: Request) -> Engine:
    engine = request.app.state.areas.get(area)
    if engine is None:
        raise HTTPException(404, "Nie ma takiego obszaru")
    return engine


AreaEngine = Annotated[Engine, Depends(area_engine)]


def create_app(data_dir: Path | None = None, state_dir: Path | None = None) -> FastAPI:
    data_dir = data_dir or Path(os.environ.get("SOIA_LIVE_DATA", "data/live/0206-0261"))
    state_dir = state_dir or Path(os.environ.get("SOIA_LIVE_STATE", "outputs/live-state"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not (data_dir / "meta.json").exists():
            raise FileNotFoundError(
                f"Brak danych powiatu w {data_dir}. Uruchom najpierw: soia live prepare"
            )
        app.state.areas = Areas(data_dir)
        app.state.store = ScenarioStore(state_dir / "scenarios.sqlite")
        app.state.measurements = MeasurementStore(state_dir / "scenarios.sqlite")
        [code] = app.state.areas.codes()
        app.state.areas.get(code)
        app.state.store.adopt(code)
        yield

    app = FastAPI(title="SOIA live", lifespan=lifespan, redoc_url=None, docs_url="/api/docs")
    app.add_middleware(GZipMiddleware, minimum_size=2000)

    report_lock = threading.Lock()

    # Reguła dostępu obejmuje całą grupę, więc nowa ścieżka nie może jej pominąć.
    api = APIRouter(prefix="/api/areas/{area}", dependencies=[Depends(area_engine)])

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if "transfer-encoding" in request.headers:
                return JSONResponse({"detail": "Żądanie musi podać długość"}, status_code=411)
            # Przeglądarka podaje źródło strony; obca strona nie może działać w cudzej sesji.
            origin = request.headers.get("origin")
            if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Niedozwolone źródło żądania"}, status_code=403)
        length = request.headers.get("content-length") or "0"
        if not length.isdecimal() or int(length) > MAX_BODY:
            return JSONResponse({"detail": "Zbyt duże żądanie"}, status_code=413)
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            # Po aktualizacji przeglądarka nie może łączyć nowej strony ze starym skryptem.
            response.headers["Cache-Control"] = "no-cache"
        elif request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(InventoryUpdateError)
    async def invalid_update(_: Request, error: InventoryUpdateError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "teryt": app.state.areas.codes()[0]}

    @app.get("/api/session")
    def session() -> dict:
        areas = app.state.areas
        return {"areas": [areas.describe(code) for code in areas.codes()]}

    # -- obszar ---------------------------------------------------------------------------
    @api.get("/config")
    def config(engine: AreaEngine) -> dict:
        meta = engine.data.meta
        return {
            "teryt": meta["teryt"],
            "nazwa": meta["nazwa"],
            "obszar": area_label(meta),
            "siren_kinds": meta.get("siren_kinds") or {},
            "powiaty": meta.get("powiaty") or [{"teryt": meta["teryt"], "nazwa": meta["nazwa"]}],
            "sources": meta["sources"],
            "created": meta["created"],
            "cell_m": engine.data.grid.cell,
            "terrain": meta["terrain"],
            "bounds": engine.bounds,
            "boundary": engine.data.boundary,
            "sirens": engine.data.sirens,
            "proposals": engine.data.proposals,
            "params": engine.params.as_dict(),
            "v10_population": engine.v10_population,
            "noise": None if engine.data.noise is None else {
                "min": MIN_DB, "max": MAX_DB,
                "classes": [{"name": name, "db": level} for name, level in NOISE_CLASSES],
            },
            "placement": engine.data.v10_loss is not None and engine.data.risk is not None,
            "lodging": any(site["source"] == "zl" for site in engine.data.sites),
            "siren_price": NEW_SIREN_PLN, "max_devices": MAX_DEVICES,
        }

    @api.post("/scenario")
    def scenario(engine: AreaEngine, body: Scenario) -> dict:
        return engine.summary(engine.evaluate(body.rows()), body.background)

    @api.get("/render/{key}/{layer}.png")
    def render(engine: AreaEngine, key: str, layer: str, tlo: str = "") -> Response:
        result = engine.result(key)
        if result is None:
            raise HTTPException(404, "Scenariusz nie jest już w pamięci; przelicz go ponownie")
        try:
            background = Scenario(background=tlo.split(",") if tlo else None).background
        except ValueError as error:
            raise HTTPException(422, "Niepoprawne poziomy hałasu tła") from error
        try:
            image = engine.render(result, layer, background)
        except KeyError as error:
            raise HTTPException(404, "Nieznana warstwa") from error
        return Response(image, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @api.post("/point")
    def point(engine: AreaEngine, body: PointQuery) -> dict:
        return engine.point(body.lon, body.lat, body.rows(), body.background)

    @api.post("/placement")
    def place(engine: AreaEngine, body: PlacementQuery) -> dict:
        if body.mode == "plan":
            devices: dict[int, int] = {}
            for item in body.devices:
                devices[item.moc_w] = devices.get(item.moc_w, 0) + item.count
            return engine.plan(body.rows(), devices, body.scope, body.masts, body.lodging)
        return engine.place(body.rows(), body.mode, body.moc_w, body.count, body.masts, body.lodging)

    def compared(area: str, engine: Engine) -> list[dict]:
        return [compare(engine, item) for item in app.state.measurements.list(area)]

    @api.post("/report")
    def report(area: str, engine: AreaEngine, body: ReportQuery) -> Response:
        # Raport trzyma w pamięci kilka map naraz, więc powstaje jeden na raz.
        with report_lock:
            pdf = build_report(
                engine, body.rows(), name=body.name, threshold=body.threshold,
                power=body.moc_w, count=body.count, masts=body.masts, lodging=body.lodging,
                background=body.background, measurements=compared(area, engine),
            )
        return Response(pdf, media_type="application/pdf")

    @api.post("/export", response_class=PlainTextResponse)
    def export(engine: AreaEngine, body: Scenario) -> Response:
        # Format krajowy nie zna syren wyłączonych na próbę, więc plik ich nie zawiera.
        rows = in_use(body.rows())
        engine.apply(rows)
        for row in rows:
            if row["operation"] == "disable":
                for name in ("lat", "lon", "moc_w", "wysokosc_nad_terenem_m", "rodzaj_syreny"):
                    row[name] = None
            if row["operation"] == "add":
                row["teryt_gmi"] = engine.gmina_at(row["lon"], row["lat"])["teryt"]
                row["rodzaj_syreny"] = row["rodzaj_syreny"] or NEW_KIND
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zmiany.csv"
            write_csv(path, rows, CSV_FIELDS)
            text = path.read_text(encoding="utf-8")
        return Response(text, media_type="text/csv; charset=utf-8")

    @api.post("/import")
    async def import_csv(engine: AreaEngine, request: Request) -> dict:
        content = await request.body()
        if len(content) > MAX_BODY:
            raise HTTPException(413, "Zbyt duży plik")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zmiany.csv"
            path.write_bytes(content)
            try:
                rows = read_updates(path)
            except (UnicodeDecodeError, ValueError) as error:
                raise InventoryUpdateError(f"Niepoprawny CSV: {error}") from error
        cleaned = [
            {k: v.replace(",", ".") if k in {"lat", "lon", "moc_w", "wysokosc_nad_terenem_m"} else v
             for k, v in row.items() if k and v}
            for row in rows
        ]
        try:
            parsed = Scenario.model_validate({"operations": cleaned})
        except ValueError as error:
            raise InventoryUpdateError(f"Niepoprawny CSV: {error}") from error
        engine.apply(parsed.rows())
        return {"operations": parsed.rows()}

    def saved(area: str, identifier: str) -> dict:
        found = app.state.store.load(area, identifier)
        if found is None:
            raise HTTPException(404, "Nie ma takiego scenariusza")
        return found

    @api.post("/scenarios", status_code=201)
    def save(area: str, engine: AreaEngine, body: SavedScenario) -> dict:
        engine.apply(body.rows())
        return {"id": app.state.store.save(area, "", body)}

    @api.get("/scenarios")
    def saved_list(area: str) -> dict:
        return {"scenarios": app.state.store.list(area)}

    @api.put("/scenarios/{identifier}")
    def replace(area: str, engine: AreaEngine, identifier: str, body: SavedScenario) -> dict:
        engine.apply(body.rows())
        if not app.state.store.replace(area, identifier, body):
            raise HTTPException(404, "Nie ma takiego scenariusza")
        return {"id": identifier}

    @api.delete("/scenarios/{identifier}", status_code=204)
    def delete(area: str, identifier: str) -> None:
        if not app.state.store.delete(area, identifier):
            raise HTTPException(404, "Nie ma takiego scenariusza")

    @api.get("/scenarios/{identifier}")
    def load(area: str, identifier: str) -> dict:
        found = saved(area, identifier)
        return {key: found[key] for key in ("id", "name", "created", "operations", "background")}

    # -- pomiary ------------------------------------------------------------------------

    @api.get("/measurements")
    def measurements(area: str, engine: AreaEngine) -> dict:
        items = compared(area, engine)
        return {"items": items, "summary": summarise(items)}

    @api.post("/measurements", status_code=201)
    def add_measurement(area: str, engine: AreaEngine, body: Measurement) -> dict:
        check(engine, body)
        added = app.state.measurements.add(area, "", [body])
        if not added:
            raise HTTPException(409, "Taki pomiar jest już zapisany")
        return {"id": added[0]}

    @api.put("/measurements/{identifier}")
    def replace_measurement(area: str, engine: AreaEngine, identifier: str, body: Measurement) -> dict:
        check(engine, body)
        if not app.state.measurements.replace(area, identifier, body):
            raise HTTPException(404, "Nie ma takiego pomiaru")
        return {"id": identifier}

    @api.delete("/measurements/{identifier}", status_code=204)
    def delete_measurement(area: str, identifier: str) -> None:
        if not app.state.measurements.delete(area, identifier):
            raise HTTPException(404, "Nie ma takiego pomiaru")

    @api.get("/measurements.csv")
    def export_measurements(area: str, engine: AreaEngine) -> Response:
        return Response(write_table(compared(area, engine)), media_type="text/csv; charset=utf-8")

    @api.post("/measurements/import")
    async def import_measurements(area: str, engine: AreaEngine, request: Request) -> dict:
        items = read_table(await request.body())
        for number, item in enumerate(items, 1):
            try:
                check(engine, item)
            except InventoryUpdateError as error:
                raise InventoryUpdateError(f"Pomiar {number}: {error}") from error
        added = app.state.measurements.add(area, "", items)
        return {"added": len(added), "skipped": len(items) - len(added)}

    app.include_router(api)

    # -- strony ----------------------------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers=PAGE_HEADERS)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
