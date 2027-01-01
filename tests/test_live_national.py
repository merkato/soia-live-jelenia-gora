"""Metody V10, V12 i V13 w modelu powiatowym: zgodność z oryginalnymi skryptami."""

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

import geopandas as gpd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely.geometry import box  # noqa: E402

from soia.live import national, placement, sources  # noqa: E402
from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, load_dataset, save_dataset  # noqa: E402
from soia.live.prepare import _public_sites, _v10_loss  # noqa: E402

SCRIPTS = Path(__file__).parents[1] / "scripts"
X0, Y0 = 480000.0, 220000.0
TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)


def script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_v10_levels_match_original_script():
    v10 = script("build_siren_osm_attenuated_ranges_v10")
    grid = Grid(X0, Y0, 25.0, 400, 480)
    target = national.national_grid(grid)
    rng = np.random.default_rng(3)
    points = [
        (X0 + x, Y0 - y, power) for x, y, power in zip(
            rng.uniform(-3000, 15000, 12), rng.uniform(-3000, 13000, 12),
            [300, 450, 451, 600, 750, 900, 1050, 1200, 2400, 300, 600, 900], strict=True,
        )
    ]
    rows = []
    for i, (_, _, power) in enumerate(points, 1):
        spl = v10.profile_for_power(power)[1]["spl"]
        rows.append({"spl30": spl, "site_uid": i, "r65_m": v10.radius_for_threshold(spl, 65)})
    sites = gpd.GeoDataFrame(
        rows, geometry=gpd.points_from_xy([p[0] for p in points], [p[1] for p in points]), crs=2180
    )
    from rasterio.transform import from_origin

    expected, _ = v10.compute_best_free_field(
        sites, from_origin(target.x0, target.y0, 100, 100), target.shape, 100.0, 65
    )
    loss = rng.choice([0.0, 6.0, 11.5], target.shape)
    actual = national.v10_levels(grid, loss, points) + loss
    # Oryginał liczy odległość w float32, więc może się różnić tylko na krawędzi 65 dB.
    ours, theirs = np.isfinite(actual), np.isfinite(expected)
    edge = np.where(ours, actual, expected)[ours != theirs]
    assert np.abs(edge - 65).max(initial=0) < 1e-3 and edge.size < 5
    both = ours & theirs
    assert both.sum() > 5000
    np.testing.assert_allclose(actual[both], expected[both], atol=0.01)
    assert national.BUILDING_LOSS_DB == v10.BUILDING_PENALTY_DB_DEFAULT


def test_scores_and_power_match_original_scripts():
    v12, v13 = script("build_decision_model_v12"), script("build_soia_report_v13")
    for people in (0, 0.5, 30, 99.9, 100, 299, 300, 999, 1000, 5000):
        for area in (1, 4.9, 5, 24, 25, 99, 100):
            assert national.recommended_power(people, area) == v13.recommended_power_class(
                people, area
            )
            for risk in (0, 1, 2):
                args = (people, risk, 0.31, people / area, national.POP_REF)
                assert national.priority_score(*args) == v12.priority_score(*args)


def test_gaps_only_in_flood_zone_and_nearest_site():
    grid = Grid(X0, Y0, 25.0, 80, 80)
    risk = np.zeros(grid.shape, np.uint8)
    risk[0:8, 0:8] = 2
    risk[40:44, 40:44] = 1
    population = np.zeros(grid.shape, np.float32)
    population[0:8, 0:8] = 2
    population[40, 40] = 0.5       # poniżej jednej osoby
    population[60:, 60:] = 50      # poza strefą powodziową
    gmina = np.ones(grid.shape, np.uint8)
    levels = np.full((20, 20), 60.0)
    levels[0, 0] = 70.0
    gaps = national.find_gaps(grid, levels, risk, population, gmina)
    assert len(gaps) == 1
    gap = gaps[0]
    assert gap["population"] == 48 * 2 and gap["area_ha"] == 3 and gap["risk"] == 2
    assert not gap["new_siren_likely"]
    share = 96.5 / 128.5       # udział gminy obejmuje też pominiętą, zbyt małą lukę
    assert gap["score"] == national.priority_score(96, 2, share, 32)
    near = {"x": gap["x"] + 1999, "y": gap["y"], "kind": "school"}
    [row] = national.v13_candidates(gaps, [near])
    assert row["site"] is near and row["score"] == min(100, round(gap["score"] + 5, 2))
    [row] = national.v13_candidates(gaps, [{**near, "x": gap["x"] + 2001}])
    assert row["site"] is None and row["x"] == gap["x"]


def test_choose_equals_plain_greedy():
    rng = np.random.default_rng(5)
    people = rng.uniform(0, 10, 300)
    reach = [np.flatnonzero(rng.random(300) < p) for p in rng.uniform(0.01, 0.4, 40)]
    left, expected = people.copy(), []
    for _ in range(8):
        gains = [left[cells].sum() for cells in reach]
        best = int(np.argmax(gains))
        expected.append((best, gains[best]))
        left[reach[best]] = 0
    actual = placement.choose(reach, people, 8)
    assert [i for i, _ in actual] == [i for i, _ in expected]
    np.testing.assert_allclose([g for _, g in actual], [g for _, g in expected])
    assert placement.choose([], people, 3) == []
    assert len(placement.choose(reach[:2], people, 5)) == 2


def test_masts_only_far_from_public_buildings():
    grid = Grid(X0, Y0, 25.0, 200, 200)
    uncovered = np.zeros(grid.shape)
    uncovered[5, 5] = 40
    uncovered[150, 150] = 40
    uncovered[100, 5] = 20
    site = {"x": X0 + 500, "y": Y0 - 500}
    [mast] = placement.mast_sites(grid, uncovered, [site])
    assert mast["id"] == "M150-150" and mast["x"] == X0 + 150.5 * 25


def test_v10_loss_and_sites_from_bdot():
    grid = Grid(X0, Y0, 25.0, 12, 12)
    dataset = type("D", (), {"grid": grid})()
    square = lambda x, y, w, h: box(X0 + x, Y0 - y - h, X0 + x + w, Y0 - y)  # noqa: E731
    frames = {
        "OT_PTLZ_A": gpd.GeoDataFrame(
            {"rodzaj": ["las"]}, geometry=[square(0, 0, 160, 100)], crs=2180
        ),
        "OT_PTPL_A": gpd.GeoDataFrame(geometry=[square(160, 0, 140, 100)], crs=2180),
        "OT_BUBD_A": gpd.GeoDataFrame(
            {
                "kategoriaIstnienia": ["eksploatowany", "w budowie", "eksploatowany"],
                "funkcjaSzczegolowaBudynku": [
                    "garaż", "szkoła podstawowa", ["bank", "straż pożarna"],
                ],
            },
            geometry=[square(10, 110, 5, 5), square(110, 210, 5, 5), square(210, 210, 5, 5)],
            crs=2180,
        ),
    }
    loss = _v10_loss(dataset, frames)[::4, ::4] / 10
    assert loss.tolist() == [[10, 10, 1], [10, 0, 0], [0, 0, 10]]
    [site] = _public_sites(sources.standing(frames["OT_BUBD_A"]))
    assert site["kind"] == "straż pożarna"
    frames["OT_PTLZ_A"]["rodzaj"] = "nowy rodzaj"
    with pytest.raises(sources.SourceError, match="nieznany rodzaj"):
        _v10_loss(dataset, frames)


def dataset(**extra):
    grid = Grid(X0, Y0, 50.0, 160, 160)
    surface = Grid(X0 - 2000, Y0 + 2000, 20.0, 600, 600)
    lon, lat = TO_WGS.transform(X0 + 1000, Y0 - 1000)
    population = np.zeros(grid.shape, np.float32)
    population[100:104, 100:104] = 20
    risk = np.zeros(grid.shape, np.uint8)
    risk[100:104, 100:104] = 2
    return Dataset(
        meta={"teryt": "9999", "nazwa": "t", "sources": [], "terrain": "płaski", "created": "2026-01-01",
              "gminy": [{"teryt": "9999011", "nazwa": "A"}]},
        grid=grid, surface_grid=surface, terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=np.ones(grid.shape, np.uint8), population=population,
        v10_class=np.zeros(grid.shape, np.uint8), proposals=[],
        sirens=[{"nr_ref": "S-1", "moc_w": 300.0, "wysokosc_nad_terenem_m": 10.0, "gmina": "A",
                 "rodzaj_syreny": "cyfrowa", "in_powiat": True, "lat": lat, "lon": lon}],
        boundary={"type": "FeatureCollection", "features": []},
        **({"v10_loss": np.zeros(grid.shape, np.uint8), "risk": risk, "sites": [
            {"id": "O1", "x": X0 + 5400, "y": Y0 - 5100, "kind": "school", "source": "osm"},
            {"id": "B1", "x": X0 + 5300, "y": Y0 - 5100, "kind": "przedszkole", "source": "bdot10k"},
        ]} if extra.get("models", True) else {}),
    )


def test_placement_api_adds_what_it_promises(tmp_path):
    save_dataset(dataset(), tmp_path / "data")
    with TestClient(create_app(tmp_path / "data", tmp_path / "state")) as client:
        assert client.get("/api/areas/9999/config").json()["placement"]
        before = client.post("/api/areas/9999/scenario", json={}).json()
        query = {"mode": "all", "moc_w": 600, "count": 3}
        found = client.post("/api/areas/9999/placement", json=query).json()
        [item] = found["proposals"]
        assert found["uncovered"] == 320 and item["new_population"] == 320
        assert item["nr_ref"] == "DOBOR-B1" and item["place"] == "przedszkole"
        fields = ("nr_ref", "lat", "lon", "moc_w", "wysokosc_nad_terenem_m")
        operation = {"operation": "add", **{name: item[name] for name in fields}}
        after = client.post("/api/areas/9999/scenario", json={"operations": [operation]}).json()
        gain = after["population"][0]["ge65"] - before["population"][0]["ge65"]
        assert gain == 320 and after["v10_bdot"]["ge65"] == 320
        # Po włączeniu propozycji nie ma już czego poprawiać.
        again = client.post("/api/areas/9999/placement", json={**query, "operations": [operation]}).json()
        assert again["proposals"] == []

        [item] = client.post("/api/areas/9999/placement", json={"mode": "v13"}).json()["proposals"]
        assert item["place"] == "school" and item["new_population"] == 320
        image = client.get(f"/api/areas/9999/render/{after['key']}/v10bdot.png")
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"
        assert client.post("/api/areas/9999/placement", json={"mode": "all", "count": 31}).status_code == 422


def test_cost_curves_match_whole_lists_in_both_models(tmp_path):
    from soia.live import report

    save_dataset(dataset(), tmp_path / "data")
    with TestClient(create_app(tmp_path / "data", tmp_path / "state")) as client:
        client.get("/api/areas/9999/config")
        engine = client.app.state.areas.get("9999")
        made = report._Report(engine, [], "", 65, 600, 5, True)
        terrain, v10 = made._new_curves()
        assert terrain["sizes"] == v10["sizes"] and terrain["sizes"]["D"] == terrain["sizes"]["V"] == 1
        found = engine.place([], "v13", 600, 30, True)["proposals"]
        whole = engine.evaluate(report._as_additions(engine, [], found)).summary
        before = made.now.summary
        for curve, now, after in ((terrain, before["population"][0], whole["population"][0]),
                                  (v10, before["v10_bdot"], whole["v10_bdot"])):
            [listed] = [o for o in curve["others"] if o["letter"] == "V"]
            assert sum(listed["gains"]) == pytest.approx(after["ge65"] - now["ge65"], abs=1) and listed["gains"]
        made._list_table(terrain, v10)


def test_dataset_without_models_still_works(tmp_path):
    save_dataset(dataset(models=False), tmp_path / "data")
    (tmp_path / "data/sites.json").unlink()   # zestaw sprzed tej wersji
    loaded = load_dataset(tmp_path / "data")
    assert loaded.v10_loss is None and loaded.risk is None and loaded.sites == []
    with TestClient(create_app(tmp_path / "data", tmp_path / "state")) as client:
        assert not client.get("/api/areas/9999/config").json()["placement"]
        summary = client.post("/api/areas/9999/scenario", json={}).json()
        assert summary["v10_bdot"] is None
        reply = client.post("/api/areas/9999/placement", json={"mode": "v13"})
        assert reply.status_code == 422 and "soia live models" in reply.json()["detail"]
        assert client.get(f"/api/areas/9999/render/{summary['key']}/v10bdot.png").status_code == 404


def test_national_grid_requires_aligned_origin():
    with pytest.raises(ValueError, match="V10"):
        national.national_grid(Grid(X0 + 25, Y0, 25.0, 8, 8))
    assert national.national_grid(Grid(X0, Y0, 25.0, 9, 8)).shape == (3, 2)
    assert math.isclose(national.POP_REF, 122.81, abs_tol=0.01)
