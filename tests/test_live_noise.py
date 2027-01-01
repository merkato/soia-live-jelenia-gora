"""Hałas tła + 15 dB i zasięg głosu z syren cyfrowych."""

import sqlite3

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

import geopandas as gpd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely.geometry import LineString, box  # noqa: E402

from soia.live import noise  # noqa: E402
from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, load_dataset, save_dataset  # noqa: E402

TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)
X0, Y0 = 480000.0, 220000.0
API = "/api/areas/9999"
QUIET, LOUD = [40.0] * 6, [80.0] * 6


def place(dx, dy):
    lon, lat = TO_WGS.transform(X0 + dx, Y0 - dy)
    return {"lat": lat, "lon": lon}


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = tmp_path_factory.mktemp("noise")
    grid, surface = Grid(X0, Y0, 50.0, 160, 160), Grid(X0 - 2000, Y0 + 2000, 20.0, 600, 600)
    gmina = np.ones(grid.shape, np.uint8)
    gmina[:4] = 0
    kinds = np.full(grid.shape, noise.OPEN, np.uint8)
    kinds[:, 80:] = noise.MAIN
    sirens = [
        {"nr_ref": ref, "moc_w": 600.0, "wysokosc_nad_terenem_m": 10.0, "rodzaj_syreny": kind,
         "gmina": "A", "in_powiat": True, **place(*xy)}
        for ref, kind, xy in (("C", "cyfrowa", (2000, 4000)), ("A", "analogowa", (6000, 4000)))
    ]
    save_dataset(Dataset(
        meta={"teryt": "9999", "nazwa": "testowy", "sources": [], "terrain": "płaski",
              "created": "2026-01-01", "gminy": [{"teryt": "9999011", "nazwa": "A"}]},
        grid=grid, surface_grid=surface,
        terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=gmina, population=np.where(gmina, 0.5, 0).astype(np.float32),
        v10_class=np.zeros(grid.shape, np.uint8), noise=np.where(gmina, kinds, 0).astype(np.uint8),
        sirens=sirens, proposals=[], boundary={"type": "FeatureCollection", "features": []},
    ), root / "data")
    return root


@pytest.fixture(scope="module")
def client(root):
    with TestClient(create_app(root / "data", root / "state")) as test_client:
        yield test_client


def total(client, operations=(), background=None):
    body = {"operations": list(operations), "background": background}
    return client.post(f"{API}/scenario", json=body).json()


def test_classify_prefers_roads_and_respects_reach():
    grid = Grid(X0, Y0, 25.0, 40, 40)
    frames = {
        "OT_PTZB_A": gpd.GeoDataFrame(
            {"rodzaj": ["jednorodzinna", "wielorodzinna"]},
            geometry=[box(X0, Y0 - 1000, X0 + 500, Y0), box(X0 + 250, Y0 - 250, X0 + 500, Y0)]),
        "OT_PTNZ_A": gpd.GeoDataFrame({"rodzaj": ["x"]}, geometry=[box(X0 + 900, Y0 - 100, X0 + 1000, Y0)]),
        "OT_SKJZ_L": gpd.GeoDataFrame(
            {"klasaDrogi": ["droga lokalna", "droga główna", "droga zbiorcza"]},
            geometry=[LineString([(X0, Y0 - y), (X0 + 1000, Y0 - y)]) for y in (300, 500, 800)]),
    }
    kinds = noise.classify(grid, frames)
    assert kinds[0, 0] == noise.HOUSES and kinds[0, 15] == noise.CENTRE
    assert kinds[0, 30] == noise.OPEN and kinds[0, 38] == noise.INDUSTRY
    assert kinds[12, 0] == noise.HOUSES  # droga lokalna nie zmienia tła
    main, collector = (kinds[:, 30] == kind for kind in (noise.MAIN, noise.COLLECTOR))
    assert main.sum() == 8 and collector.sum() == 4  # 100 m i 50 m po obu stronach
    frames["OT_PTZB_A"].loc[0, "rodzaj"] = "nowa"
    with pytest.raises(ValueError, match="nowa"):
        noise.classify(grid, frames)


def test_audible_follows_background(client):
    default = total(client)["population"][0]
    quiet, loud = (total(client, background=b)["population"][0] for b in (QUIET, LOUD))
    assert quiet["audible"] > default["audible"] > loud["audible"] > 0
    assert quiet["ge65"] == default["ge65"] == loud["ge65"]
    fifty = total(client, background=[50.0] * 6)["population"][0]
    assert fifty["audible"] == fifty["ge65"] and fifty["voice_audible"] == fifty["voice65"]


def test_voice_counts_only_digital_sirens(client):
    base = total(client)["population"][0]
    assert 0 < base["voice65"] < base["ge65"] and base["voice_audible"] < base["audible"]
    silent = total(client, [{"operation": "disable", "nr_ref": "C"}])
    assert silent["population"][0]["voice65"] == 0
    assert silent["baseline"][0]["voice65"] == base["voice65"]
    # Zmiana samego rodzaju syreny nie może trafić na zapamiętany wynik.
    swapped = total(client, [{"operation": "update", "nr_ref": "A", "rodzaj_syreny": "cyfrowa"}])
    assert swapped["key"] != total(client)["key"]
    assert swapped["population"][0]["voice65"] == swapped["population"][0]["ge65"]


def test_layers_point_and_limits(client):
    key = total(client)["key"]
    images = {client.get(f"{API}/render/{key}/{path}").content for path in
              ("audible.png", "audible.png?tlo=" + ",".join(["80"] * 6), "voice.png", "coverage.png")}
    assert len(images) == 4 and all(image.startswith(b"\x89PNG") for image in images)
    for bad in ("1,2", "abc", ",".join(["39"] * 6), ",".join(["nan"] * 6)):
        assert client.get(f"{API}/render/{key}/audible.png?tlo={bad}").status_code == 422
    for bad in ([50.0] * 5, [81.0] * 6):
        assert client.post(f"{API}/scenario", json={"background": bad}).status_code == 422
    near = client.post(f"{API}/point", json=place(6000, 4100)).json()
    assert near["noise"] == {"name": noise.CLASSES[5][0], "db": 65.0, "required": 80.0}
    assert near["voice_db"] is None or near["voice_db"] < near["sirens"][0]["db"]
    custom = client.post(f"{API}/point", json={**place(6000, 4100), "background": LOUD}).json()
    assert custom["noise"]["required"] == 95.0


def test_saved_analysis_keeps_background(client, root):
    body = {"name": "Tło", "operations": [], "background": LOUD}
    identifier = client.post(f"{API}/scenarios", json=body).json()["id"]
    assert client.get(f"{API}/scenarios/{identifier}").json()["background"] == LOUD
    client.put(f"{API}/scenarios/{identifier}", json={**body, "background": None})
    assert client.get(f"{API}/scenarios/{identifier}").json()["background"] is None


def test_old_state_and_old_dataset(root, tmp_path):
    data = load_dataset(root / "data")
    data.noise = None
    save_dataset(data, tmp_path / "data")
    (tmp_path / "state").mkdir()
    with sqlite3.connect(tmp_path / "state/scenarios.sqlite") as db:
        db.execute("CREATE TABLE scenarios (id TEXT PRIMARY KEY, name TEXT, created TEXT, "
                   "operations TEXT, area TEXT, author TEXT)")
        db.execute("INSERT INTO scenarios VALUES ('stara','S','2026-01-01','[]','9999','')")
    db.close()
    with TestClient(create_app(tmp_path / "data", tmp_path / "state")) as old:
        assert old.get(f"{API}/scenarios/stara").json()["background"] is None
        assert old.get(f"{API}/config").json()["noise"] is None
        summary = total(old)
        assert "audible" not in summary["population"][0] and "voice65" in summary["population"][0]
        assert old.get(f"{API}/render/{summary['key']}/audible.png").status_code == 404
        assert old.post(f"{API}/point", json=place(2000, 4100)).json()["noise"] is None
        assert old.post(f"{API}/report", json={}).content.startswith(b"%PDF")


def test_report_with_background(client):
    for background in (None, LOUD):
        response = client.post(f"{API}/report", json={"background": background})
        assert response.status_code == 200 and response.content.startswith(b"%PDF")
