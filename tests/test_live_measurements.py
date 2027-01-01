"""Pomiary w terenie: zapis, uprawnienia, porównanie z modelem i CSV."""

import math

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from pyproj import Transformer  # noqa: E402

from soia.inventory import InventoryUpdateError  # noqa: E402
from soia.live import measurements as m  # noqa: E402
from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, save_dataset  # noqa: E402

TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)
X0, Y0 = 480000.0, 220000.0
API = "/api/areas/9999"


def place(dx, dy):
    lon, lat = TO_WGS.transform(X0 + dx, Y0 - dy)
    return {"lat": lat, "lon": lon}


def item(dx=2500, dy=4000, **changes):
    return {"siren": "S-0", "measured_at": "2027-01-15T12:00", "level_db": 80.0,
            **place(dx, dy), **changes}


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    root = tmp_path_factory.mktemp("pomiary")
    grid, surface = Grid(X0, Y0, 50.0, 160, 160), Grid(X0 - 2000, Y0 + 2000, 20.0, 600, 600)
    gmina = np.ones(grid.shape, np.uint8)
    gmina[:4] = 0
    save_dataset(Dataset(
        meta={"teryt": "9999", "nazwa": "testowy", "sources": [], "terrain": "płaski",
              "created": "2026-01-01", "gminy": [{"teryt": "9999011", "nazwa": "A"}]},
        grid=grid, surface_grid=surface, terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=gmina, population=np.where(gmina, 0.5, 0).astype(np.float32),
        v10_class=np.zeros(grid.shape, np.uint8), noise=np.where(gmina, 2, 0).astype(np.uint8),
        sirens=[{"nr_ref": f"S-{i}", "moc_w": 300.0, "wysokosc_nad_terenem_m": 10.0,
                 "rodzaj_syreny": "cyfrowa", "gmina": "A", "in_powiat": True, **place(2000 + 5000 * i, 4000)}
                for i in range(2)],
        proposals=[], boundary={"type": "FeatureCollection", "features": []},
    ), root)
    return root


@pytest.fixture
def client(data, tmp_path):
    with TestClient(create_app(data, tmp_path)) as test_client:
        yield test_client


def listed(client):
    return client.get(f"{API}/measurements").json()


def test_background_is_removed_as_energy():
    assert m.without_noise(70, None) == 70
    assert m.without_noise(63.0103, 60) == pytest.approx(60, abs=0.001)
    assert m.without_noise(80, 50) == pytest.approx(80, abs=0.01)
    assert m.without_noise(62.9, 60) is None


def test_difference_uses_measured_siren_only(client):
    model = {s["nr_ref"]: s["db"] for s in client.post(f"{API}/point", json=place(2500, 4000)).json()["sirens"]}
    for changes in ({}, {"siren": "*", "level_db": 81.0}, {"kind": "głos", "background_db": 78.0},
                    {"siren": "S-1", "level_db": 60.0}):
        assert client.post(f"{API}/measurements", json=item(**changes)).status_code == 201
    body = listed(client)
    by = {(i["siren"], i["kind"]): i for i in body["items"]}
    assert by["S-0", "sygnał"]["difference_db"] == pytest.approx(80 - model["S-0"], abs=0.06)
    assert by["S-0", "sygnał"]["distance_m"] == pytest.approx(500, abs=3)
    assert by["*", "sygnał"]["model_db"] == max(model.values()) and by["*", "sygnał"]["distance_m"] is None
    assert by["S-0", "głos"]["status"] == "near_background" and by["S-0", "głos"]["margin_db"] == 2
    far = by["S-1", "sygnał"]
    assert far["status"] == "below_model" and far["difference_db"] is None
    signal = body["summary"]["signal"]
    assert (signal["total"], signal["skipped"], signal["all"]["count"]) == (3, 1, 2)
    assert body["summary"]["voice"] == {"total": 1, "skipped": 1, "all": None}


def test_statistics():
    row = {"kind": "sygnał", "status": "ok", "siren": "S", "surroundings": None}
    stats = m.summarise([{**row, "difference_db": d, "distance_m": r}
                         for d, r in ((-6.0, 100), (-2.0, 500), (2.0, 5000))])
    assert stats["signal"]["all"] == {"count": 3, "mean": -2.0, "spread": 4.0, "within5": 2}
    assert [(g["name"], g["count"], g["mean"]) for g in stats["distance"]] == [
        ("do 500 m", 1, -6.0), ("500–1000 m", 1, -2.0), ("ponad 1 km", 1, 2.0)]


def test_bad_measurements_are_rejected(client):
    for changes in ({"siren": "brak"}, {"lat": 49.0}, {"background_db": 90}, {"level_db": 200},
                    {"measured_at": "wczoraj"}, {"sti": 2}, {"kind": "x"}):
        assert client.post(f"{API}/measurements", json=item(**changes)).status_code == 422, changes
    assert listed(client)["items"] == []


def test_edit_delete_and_restart(data, tmp_path):
    with TestClient(create_app(data, tmp_path)) as client:
        key = client.post(f"{API}/measurements", json=item()).json()["id"]
        assert client.post(f"{API}/measurements", json=item()).status_code == 409
        assert client.put(f"{API}/measurements/{key}", json=item(level_db=75, note="x")).status_code == 200
    with TestClient(create_app(data, tmp_path)) as client:
        [saved] = listed(client)["items"]
        assert (saved["id"], saved["level_db"], saved["note"]) == (key, 75, "x")
        assert client.delete(f"{API}/measurements/{key}").status_code == 204
        assert client.delete(f"{API}/measurements/{key}").status_code == 404
        assert listed(client)["items"] == []


def test_csv_round_trip(client, data, tmp_path):
    client.post(f"{API}/measurements", json=item(note="=1+1", background_db=50.5, point="Szkoła; plac"))
    client.post(f"{API}/measurements", json=item(siren="*", kind="głos", sti=0.55))
    content = client.get(f"{API}/measurements.csv").content
    assert content.startswith(b"\xef\xbb\xbf") and b"'=1+1" in content and b"50,5" in content
    assert client.post(f"{API}/measurements/import", content=content).json() == {"added": 0, "skipped": 2}
    with TestClient(create_app(data, tmp_path / "drugi")) as other:
        assert other.post(f"{API}/measurements/import", content=content).json()["added"] == 2
        keep = ("siren", "kind", "note", "point", "background_db", "sti", "difference_db")
        assert [[i[k] for k in keep] for i in listed(other)["items"]] == [
            [i[k] for k in keep] for i in listed(client)["items"]]
    spot = place(2500, 4000)
    plain = f"siren,measured_at,lat,lon,level_db\nS-0,2027-02-01 10:30,{spot['lat']},{spot['lon']},70\n"
    assert client.post(f"{API}/measurements/import", content=plain.encode()).json()["added"] == 1
    for bad in (b"", b"a;b\n1;2\n", plain.replace("S-0", "X").encode(), plain.replace(",70", ",abc").encode()):
        assert client.post(f"{API}/measurements/import", content=bad).status_code == 422
    assert len(listed(client)["items"]) == 3  # błędny plik nie dodaje niczego


def test_limit(tmp_path, monkeypatch):
    from soia.live.app import ScenarioStore
    ScenarioStore(tmp_path / "s.sqlite")
    store = m.MeasurementStore(tmp_path / "s.sqlite")
    monkeypatch.setattr(m, "MAX_PER_AREA", 2)
    items = [m.Measurement(**item(level_db=70 + n)) for n in range(3)]
    with pytest.raises(InventoryUpdateError):
        store.add("9999", "", items)
    assert store.list("9999") == [] and len(store.add("9999", "", items[:2])) == 2
    assert store.list("0000") == []


def test_report_with_measurements(client):
    for n in range(4):
        client.post(f"{API}/measurements", json=item(dx=2300 + 300 * n, level_db=90 - 5 * n))
    client.post(f"{API}/measurements", json=item(kind="głos", background_db=79, siren="*"))
    response = client.post(f"{API}/report", json={})
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert not math.isnan(listed(client)["summary"]["signal"]["all"]["mean"])
