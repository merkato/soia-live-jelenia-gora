"""Uwagi KM PSP: wyłączanie planowanych syren, plan dla X syren, obiekty ZL i poprawki ewidencji."""

import csv
import itertools
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

import geopandas as gpd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely.geometry import box  # noqa: E402

from soia.inventory import read_updates  # noqa: E402
from soia.live import placement, prepare  # noqa: E402
from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, load_dataset, save_dataset  # noqa: E402

TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)
X0, Y0 = 480000.0, 220000.0
API = "/api/areas/9999"


def place(dx, dy):
    lon, lat = TO_WGS.transform(X0 + dx, Y0 - dy)
    return {"lat": round(lat, 6), "lon": round(lon, 6)}


def planned(ref="N", dx=6000, dy=6000, **extra):
    return {"operation": "add", "nr_ref": ref, "moc_w": 600, "wysokosc_nad_terenem_m": 12, **place(dx, dy), **extra}


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    """Dwie gminy po 6 km; ludzie w czterech skupiskach, jedno obok hotelu."""
    root = tmp_path_factory.mktemp("plan")
    grid, surface = Grid(X0, Y0, 50.0, 240, 240), Grid(X0 - 2000, Y0 + 2000, 20.0, 800, 800)
    gmina = np.ones(grid.shape, np.uint8)
    gmina[:, 120:] = 2
    population = np.zeros(grid.shape, np.float32)
    for row, col, people in ((20, 20, 10), (200, 40, 20), (30, 200, 40), (210, 210, 30)):
        population[row:row + 4, col:col + 4] = people
    def site(name, row, col, source, kind):
        return {"id": name, "x": X0 + col * 50 + 100, "y": Y0 - row * 50 - 100, "kind": kind, "source": source}
    save_dataset(Dataset(
        meta={"teryt": "9999", "nazwa": "testowy", "sources": ["Syreny: x"], "terrain": "płaski",
              "created": "2026-01-01", "gminy": [{"teryt": "9999011", "nazwa": "A"}, {"teryt": "9999022", "nazwa": "B"}]},
        grid=grid, surface_grid=surface, terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=gmina, population=population, v10_class=np.zeros(grid.shape, np.uint8),
        v10_loss=np.zeros(grid.shape, np.uint8), risk=np.zeros(grid.shape, np.uint8),
        sites=[site("B1", 20, 20, "bdot10k", "straż pożarna"), site("B2", 200, 40, "bdot10k", "szkoła podstawowa"),
               site("B3", 30, 200, "bdot10k", "straż pożarna"), site("Z1", 210, 210, "zl", "hotel")],
        sirens=[], proposals=[], boundary={"type": "FeatureCollection", "features": []},
    ), root)
    return root


@pytest.fixture
def client(data, tmp_path):
    with TestClient(create_app(data, tmp_path)) as test_client:
        yield test_client


def plan(client, devices, **extra):
    body = {"mode": "plan", "devices": [{"moc_w": p, "count": n} for p, n in devices.items()], "masts": False, **extra}
    return client.post(f"{API}/placement", json=body)


# -- wyłączanie planowanych syren ---------------------------------------------------------


def test_planned_siren_can_be_switched_off(client):
    def run(*operations):
        return client.post(f"{API}/scenario", json={"operations": operations}).json()
    empty, on, off = run(), run(planned(dx=1100, dy=1100)), run(planned(dx=1100, dy=1100, active=False))
    assert on["population"][0]["ge65"] > empty["population"][0]["ge65"]
    assert off["key"] == empty["key"] and off["active_sirens"] == empty["active_sirens"]
    # Wyłączona syrena nadal musi być poprawna, bo można ją włączyć.
    bad = {"operations": [{**planned(active=False), "lat": 52.0}]}
    assert client.post(f"{API}/scenarios", json={**bad, "name": "x"}).status_code == 422


def test_switched_off_siren_is_saved_but_not_exported(client):
    operations = [planned("ON"), planned("OFF", dx=7000, active=False)]
    key = client.post(f"{API}/scenarios", json={"name": "x", "operations": operations}).json()["id"]
    saved = client.get(f"{API}/scenarios/{key}").json()["operations"]
    assert [(op["nr_ref"], op["active"]) for op in saved] == [("ON", True), ("OFF", False)]
    text = client.post(f"{API}/export", json={"operations": operations}).text
    assert "ON," in text and "OFF" not in text
    report = client.post(f"{API}/report", json={"operations": operations, "lodging": True})
    assert report.status_code == 200
    from io import BytesIO

    from pypdf import PdfReader
    content = " ".join(" ".join(p.extract_text() for p in PdfReader(BytesIO(report.content)).pages).split())
    assert "wyłączone na próbę: 1" in content and "obiekty noclegowe" in content


# -- plan dla określonej liczby syren ----------------------------------------------------------


def test_plan_serves_only_chosen_gmina(client):
    found = plan(client, {600: 1}, scope="9999011").json()
    assert [p["nr_ref"] for p in found["proposals"]] == ["DOBOR-B2"]
    assert (found["total"], found["covered"], found["covered_after"], found["unused"]) == (480, 0, 320, 0)
    whole = plan(client, {600: 2}).json()
    assert {p["nr_ref"] for p in whole["proposals"]} == {"DOBOR-B3", "DOBOR-B2"}
    # Obietnica zgadza się z przeliczonym scenariuszem.
    operations = [{"operation": "add", **{k: p[k] for k in ("nr_ref", "lat", "lon", "moc_w", "wysokosc_nad_terenem_m")}}
                  for p in whole["proposals"]]
    after = client.post(f"{API}/scenario", json={"operations": operations}).json()
    assert after["population"][0]["ge65"] == whole["covered_after"] == 960
    # Pozostałe skupisko jest daleko od budynku publicznego i nikt go bez hotelu nie obejmie.
    more = plan(client, {600: 3}, operations=operations).json()
    assert more["unused"] == 2 and [p["nr_ref"] for p in more["proposals"]] == ["DOBOR-B1"]


def test_lodging_sites_only_on_request(client):
    assert client.get(f"{API}/config").json()["lodging"]
    without, with_hotels = plan(client, {300: 4}).json(), plan(client, {300: 4}, lodging=True).json()
    assert without["unused"] == 1 and with_hotels["unused"] == 0
    assert "hotel" in {p["place"] for p in with_hotels["proposals"]}
    query = {"mode": "all", "moc_w": 300, "count": 9, "masts": False}
    kinds = [{p["place"] for p in client.post(f"{API}/placement", json={**query, "lodging": on}).json()["proposals"]}
             for on in (False, True)]
    assert "hotel" not in kinds[0] and "hotel" in kinds[1]


def test_plan_rejects_bad_input(client):
    for devices, extra in (({}, {}), ({600: 0}, {}), ({600: 20, 900: 20}, {}), ({600: 31}, {}), ({450: 1}, {}),
                           ({600: 1}, {"scope": "0261011"}), ({600: 1}, {"scope": "x"})):
        assert plan(client, devices, **extra).status_code == 422, (devices, extra)


def test_assignment_beats_greedy_and_reaches_optimum():
    # Zachłannie wygrywa środek (6 osób), ale dwie skrajne syreny obejmują wszystkich.
    people = np.array([2.0, 3, 3, 2])
    reach = {600: [np.array([1, 2]), np.array([0, 1]), np.array([2, 3])]}
    assert sum(g for *_, g in placement.assign(reach, people, [600, 600])) == 10
    rng = np.random.default_rng(1)
    optimal = 0
    for _ in range(30):
        people = rng.uniform(1, 5, 60)
        small = [np.flatnonzero(rng.random(60) < 0.12) for _ in range(9)]
        reach = {300: small, 900: [np.union1d(c, np.flatnonzero(rng.random(60) < 0.1)) for c in small]}
        found = placement.assign(reach, people, [300, 900, 300])
        greedy = placement.choose(small, people, 3)
        assert len({i for _, i, _ in found}) == len(found)
        value = sum(g for *_, g in found)
        assert value >= sum(g for _, g in greedy) - 1e-6
        best = max(people[np.union1d(np.union1d(small[a], small[b]), reach[900][c])].sum()
                   for a, b, c in itertools.permutations(range(9), 3))
        assert value <= best + 1e-6 and value > 0.97 * best
        optimal += value > best - 1e-6
    assert optimal >= 24
    assert placement.assign({600: []}, people, [600]) == []


# -- obiekty zamieszkania zbiorowego ---------------------------------------------------------------


def test_lodging_sites_from_bdot():
    def square(x, size):
        return box(X0 + x, Y0, X0 + x + size, Y0 + size)
    buildings = gpd.GeoDataFrame({"funkcjaSzczegolowaBudynku": [
        "straż pożarna", "hotel", "hotel", "pensjonat", "pensjonat", "dom letniskowy", ["restauracja", "zajazd"]]},
        geometry=[square(0, 20), square(150, 20), square(1000, 20), square(1100, 30), square(2000, 8),
                  square(3000, 30), square(4000, 20)], crs=2180)
    public = prepare._public_sites(buildings)
    sites = prepare._lodging_sites(buildings, public)
    # Za blisko remizy, za blisko hotelu, za mały i domek letniskowy odpadają.
    assert [s["kind"] for s in public] == ["straż pożarna"]
    assert [(s["kind"], round(s["x"] - X0)) for s in sites] == [("hotel", 1010), ("zajazd", 4010)]
    assert {s["source"] for s in sites} == {"zl"}


# -- trwałe poprawki ewidencji -------------------------------------------------------------------------


def test_corrections_apply_to_release_and_ready_dataset(data, tmp_path, monkeypatch):
    base = {"gmina": "A", "wlasciciel": "OSP", "gsm_flag": "0", "rodzaj_syreny": "analogowa",
            "moc_w": "900", "wysokosc_nad_terenem_m": "10"}
    rows = [{"nr_ref": f"S-{n}", **base, **{k: str(v) for k, v in place(1000 * n, 1000).items()}} for n in (1, 2, 3)]
    release, corrections = tmp_path / "release", tmp_path / "poprawki"
    (release / "tables").mkdir(parents=True)
    corrections.mkdir()
    table = release / "tables/inventory-v9.csv"
    with table.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    original = table.read_bytes()
    spot = place(4000, 1000)
    (corrections / "a.csv").write_text(
        "operation,nr_ref,teryt_gmi,gmina,lat,lon,rodzaj_syreny,moc_w,wysokosc_nad_terenem_m,wlasciciel,gsm_flag,reason\n"
        "update,S-1,,,,,cyfrowa,300,,KW PSP,1,modernizacja\ndisable,S-2,,,,,,,,,,zdemontowana\n"
        f"add,NOWA,9999011,A,{spot['lat']},{spot['lon']},cyfrowa,600,12,OSP,0,nowa\n", encoding="utf-8")
    area = gpd.GeoDataFrame({"teryt_gmi": ["9999011"]}, geometry=[box(X0, Y0 - 12000, X0 + 12000, Y0)], crs=2180)
    monkeypatch.setattr(prepare, "load_area", lambda layers, codes: area)
    monkeypatch.setattr(prepare.pyogrio, "read_dataframe", lambda *a, **k: area)
    root = tmp_path / "zestaw"
    save_dataset(load_dataset(data), root)
    result = prepare.replace_sirens(root, release, corrections)
    assert result["dodane"] == ["NOWA", "S-1", "S-3"]
    found = load_dataset(root)
    sirens = {s["nr_ref"]: s for s in found.sirens}
    assert (sirens["S-1"]["rodzaj_syreny"], sirens["S-1"]["moc_w"], sirens["S-1"]["gsm"]) == ("cyfrowa", 300, True)
    assert sirens["S-1"]["poprawka"] == "modernizacja" and "poprawka" not in sirens["S-3"]
    assert sirens["NOWA"]["in_powiat"] and found.meta["sources"][1].startswith("Poprawki ewidencji:")
    again = prepare.replace_sirens(root, release, corrections)
    assert again["dodane"] == again["zmienione"] == again["usuniete"] == []
    assert len(load_dataset(root).meta["sources"]) == 2 and table.read_bytes() == original


def test_published_corrections_are_consistent():
    files = sorted((Path(__file__).parents[1] / "data/corrections/live").glob("*.csv"))
    assert files
    refs = [row["nr_ref"] for path in files for row in read_updates(path)]
    assert len(refs) == len(set(refs))
    for row in (row for path in files for row in read_updates(path)):
        assert row["reason"] and row["operation"] in {"add", "update", "disable"}
        if row["moc_w"]:
            assert float(row["moc_w"]) in {300, 600, 900, 1200}
