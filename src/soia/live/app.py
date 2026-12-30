"""API i interfejs WWW modelu interaktywnego."""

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
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from soia.data import write_csv
from soia.inventory import InventoryUpdateError, read_updates

from .dataset import load_dataset
from .engine import Engine
from .report import build_report

STATIC = Path(__file__).with_name("static")
CSV_FIELDS = [
    "operation", "nr_ref", "teryt_gmi", "lat", "lon", "rodzaj_syreny", "moc_w",
    "wysokosc_nad_terenem_m", "reason",
]
MAX_BODY = 512 * 1024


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


class Scenario(BaseModel):
    operations: list[Operation] = Field(default_factory=list, max_length=500)

    def rows(self) -> list[dict]:
        return [op.model_dump() for op in self.operations]


class PointQuery(Scenario):
    lat: float
    lon: float


class PlacementQuery(Scenario):
    mode: Literal["v13", "all"]
    moc_w: Literal[300, 600, 900, 1200] = 900
    count: int = Field(5, ge=1, le=30)
    masts: bool = True


class ReportQuery(Scenario):
    name: str = Field("", max_length=160)
    threshold: Literal[65, 70, 75] = 65
    moc_w: Literal[300, 600, 900, 1200] = 900
    count: int = Field(5, ge=1, le=30)
    masts: bool = True


class SavedScenario(Scenario):
    name: str = Field(min_length=1, max_length=120)


class ScenarioStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS scenarios "
                "(id TEXT PRIMARY KEY, name TEXT, created TEXT, operations TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def save(self, scenario: SavedScenario) -> str:
        identifier = secrets.token_urlsafe(9)
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO scenarios VALUES (?,?,?,?)",
                (identifier, scenario.name, datetime.now(UTC).isoformat(timespec="seconds"),
                 json.dumps(scenario.rows(), ensure_ascii=False)),
            )
        return identifier

    def replace(self, identifier: str, scenario: SavedScenario) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute(
                "UPDATE scenarios SET name=?, created=?, operations=? WHERE id=?",
                (scenario.name, datetime.now(UTC).isoformat(timespec="seconds"),
                 json.dumps(scenario.rows(), ensure_ascii=False), identifier),
            ).rowcount > 0

    def delete(self, identifier: str) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM scenarios WHERE id=?", (identifier,)).rowcount > 0

    def list(self) -> list[dict]:
        """Zapisane analizy od ostatnio zapisanej; `created` to czas ostatniego zapisu."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id,name,created,operations FROM scenarios ORDER BY created DESC, rowid DESC"
            ).fetchall()
        return [
            {"id": row[0], "name": row[1], "created": row[2], "changes": len(json.loads(row[3]))}
            for row in rows
        ]

    def load(self, identifier: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT id,name,created,operations FROM scenarios WHERE id=?", (identifier,)
            ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "name": row[1], "created": row[2], "operations": json.loads(row[3])}


def create_app(data_dir: Path | None = None, state_dir: Path | None = None) -> FastAPI:
    data_dir = data_dir or Path(os.environ.get("SOIA_LIVE_DATA", "data/live/0206-0261"))
    state_dir = state_dir or Path(os.environ.get("SOIA_LIVE_STATE", "outputs/live-state"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = Engine(load_dataset(data_dir))
        app.state.store = ScenarioStore(state_dir / "scenarios.sqlite")
        yield

    app = FastAPI(title="SOIA live", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=2000)

    report_lock = threading.Lock()

    def engine() -> Engine:
        return app.state.engine

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse({"detail": "Zbyt duże żądanie"}, status_code=413)
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            # Po aktualizacji przeglądarka nie może łączyć nowej strony ze starym skryptem.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(InventoryUpdateError)
    async def invalid_update(_: Request, error: InventoryUpdateError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "teryt": engine().data.meta["teryt"]}

    @app.get("/api/config")
    def config() -> dict:
        eng = engine()
        meta = eng.data.meta
        return {
            "teryt": meta["teryt"],
            "nazwa": meta["nazwa"],
            "obszar": meta.get("obszar") or f"powiat {meta['nazwa']}",
            "powiaty": meta.get("powiaty") or [{"teryt": meta["teryt"], "nazwa": meta["nazwa"]}],
            "sources": meta["sources"],
            "created": meta["created"],
            "cell_m": eng.data.grid.cell,
            "terrain": meta["terrain"],
            "bounds": eng.bounds,
            "boundary": eng.data.boundary,
            "sirens": eng.data.sirens,
            "proposals": eng.data.proposals,
            "params": eng.params.as_dict(),
            "v10_population": eng.v10_population,
            "placement": eng.data.v10_loss is not None and eng.data.risk is not None,
        }

    @app.post("/api/scenario")
    def scenario(body: Scenario) -> dict:
        return engine().evaluate(body.rows()).summary

    @app.get("/api/render/{key}/{layer}.png")
    def render(key: str, layer: str) -> Response:
        result = engine().result(key)
        if result is None:
            raise HTTPException(404, "Scenariusz nie jest już w pamięci; przelicz go ponownie")
        try:
            image = engine().render(result, layer)
        except KeyError as error:
            raise HTTPException(404, "Nieznana warstwa") from error
        return Response(image, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/point")
    def point(body: PointQuery) -> dict:
        return engine().point(body.lon, body.lat, body.rows())

    @app.post("/api/placement")
    def place(body: PlacementQuery) -> dict:
        return engine().place(body.rows(), body.mode, body.moc_w, body.count, body.masts)

    @app.post("/api/report")
    def report(body: ReportQuery) -> Response:
        # Raport trzyma w pamięci kilka map naraz, więc powstaje jeden na raz.
        with report_lock:
            pdf = build_report(
                engine(), body.rows(), name=body.name, threshold=body.threshold,
                power=body.moc_w, count=body.count, masts=body.masts,
            )
        return Response(pdf, media_type="application/pdf")

    @app.post("/api/export", response_class=PlainTextResponse)
    def export(body: Scenario) -> Response:
        rows = body.rows()
        engine().apply(rows)
        for row in rows:
            if row["operation"] == "disable":
                for name in ("lat", "lon", "moc_w", "wysokosc_nad_terenem_m", "rodzaj_syreny"):
                    row[name] = None
            if row["operation"] == "add":
                row["teryt_gmi"] = engine().gmina_at(row["lon"], row["lat"])["teryt"]
                row["rodzaj_syreny"] = row["rodzaj_syreny"] or "cyfrowa"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zmiany.csv"
            write_csv(path, rows, CSV_FIELDS)
            text = path.read_text(encoding="utf-8")
        return Response(text, media_type="text/csv; charset=utf-8")

    @app.post("/api/import")
    async def import_csv(request: Request) -> dict:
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
        engine().apply(parsed.rows())
        return parsed.model_dump()

    @app.post("/api/scenarios", status_code=201)
    def save(body: SavedScenario) -> dict:
        engine().apply(body.rows())
        return {"id": app.state.store.save(body)}

    @app.get("/api/scenarios")
    def saved_list() -> dict:
        return {"scenarios": app.state.store.list()}

    @app.put("/api/scenarios/{identifier}")
    def replace(identifier: str, body: SavedScenario) -> dict:
        engine().apply(body.rows())
        if not app.state.store.replace(identifier, body):
            raise HTTPException(404, "Nie ma takiego scenariusza")
        return {"id": identifier}

    @app.delete("/api/scenarios/{identifier}", status_code=204)
    def delete(identifier: str) -> None:
        if not app.state.store.delete(identifier):
            raise HTTPException(404, "Nie ma takiego scenariusza")

    @app.get("/api/scenarios/{identifier}")
    def load(identifier: str) -> dict:
        found = app.state.store.load(identifier)
        if found is None:
            raise HTTPException(404, "Nie ma takiego scenariusza")
        return found

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
