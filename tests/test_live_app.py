import csv
import io

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from pyproj import Transformer  # noqa: E402

from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, load_dataset, save_dataset  # noqa: E402

TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)
X0, Y0 = 480000.0, 220000.0
API = "/api/areas/9999"


def place(dx: float, dy: float) -> dict[str, float]:
    lon, lat = TO_WGS.transform(X0 + dx, Y0 - dy)
    return {"lat": lat, "lon": lon}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    root = tmp_path_factory.mktemp("live")
    grid = Grid(X0, Y0, 50.0, 160, 160)
    surface = Grid(X0 - 2000, Y0 + 2000, 20.0, 600, 600)
    gmina = np.ones(grid.shape, np.uint8)
    gmina[:, 80:] = 2
    gmina[:4] = 0
    population = np.full(grid.shape, 0.5, np.float32)
    population[gmina == 0] = 0
    sirens = [
        {"nr_ref": f"S-{i}", "moc_w": 300.0, "wysokosc_nad_terenem_m": 10.0,
         "rodzaj_syreny": "cyfrowa", "gmina": "A", "in_powiat": True, **place(*xy)}
        for i, xy in enumerate([(2000, 4000), (2400, 4000)])
    ]
    save_dataset(Dataset(
        meta={"teryt": "9999", "nazwa": "testowy", "sources": [], "terrain": "płaski", "created": "2026-01-01",
              "gminy": [{"teryt": "9999011", "nazwa": "A"}, {"teryt": "9999022", "nazwa": "B"}]},
        grid=grid, surface_grid=surface,
        terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=gmina, population=population, v10_class=np.zeros(grid.shape, np.uint8),
        sirens=sirens, proposals=[], boundary={"type": "FeatureCollection", "features": []},
    ), root / "data")
    with TestClient(create_app(root / "data", root / "state")) as test_client:
        yield test_client


def evaluate(client, *operations):
    response = client.post(f"{API}/scenario", json={"operations": list(operations)})
    assert response.status_code == 200, response.text
    return response.json()


def test_baseline_population_is_conserved(client):
    total, a, b = evaluate(client)["population"]
    assert total["total"] == round(156 * 160 * 0.5) == a["total"] + b["total"]
    assert total["ge65"] >= total["ge70"] >= total["ge75"] > 0


def test_disable_add_and_exclusive_coverage(client):
    base = evaluate(client)
    without = evaluate(client, {"operation": "disable", "nr_ref": "S-0"})
    lost = base["population"][0]["ge65"] - without["population"][0]["ge65"]
    assert lost == pytest.approx(base["only_covered_by"]["S-0"], abs=1) and lost > 0
    assert without["active_sirens"] == 1
    added = evaluate(client, {"operation": "add", "nr_ref": "N", "moc_w": 600,
                              "wysokosc_nad_terenem_m": 12, **place(6000, 4000)})
    assert added["population"][2]["ge65"] > base["population"][2]["ge65"]
    assert added["baseline"] == base["population"]


@pytest.mark.parametrize("layer", ["coverage", "diff", "redundancy", "v10"])
def test_render(client, layer):
    key = evaluate(client)["key"]
    response = client.get(f"{API}/render/{key}/{layer}.png")
    assert response.status_code == 200 and response.content.startswith(b"\x89PNG")
    assert client.get(f"{API}/render/brak/{layer}.png").status_code == 404


@pytest.mark.parametrize("operation", [
    {"operation": "disable", "nr_ref": "NIE-MA"},
    {"operation": "update", "nr_ref": "S-0"},
    {"operation": "add", "nr_ref": "S-0", "moc_w": 600, "wysokosc_nad_terenem_m": 12, **place(1000, 1000)},
    {"operation": "add", "nr_ref": "N", "moc_w": 600, "wysokosc_nad_terenem_m": 12, **place(1000, 50)},
    {"operation": "add", "nr_ref": "N", **place(1000, 1000)},
    {"operation": "update", "nr_ref": "S-0", "moc_w": 9000},
])
def test_invalid_operations_are_rejected(client, operation):
    assert client.post(f"{API}/scenario", json={"operations": [operation]}).status_code == 422


def test_csv_round_trip_uses_repository_format(client, tmp_path):
    from soia.inventory import apply_updates, read_updates

    operations = [
        {"operation": "disable", "nr_ref": "S-0"},
        {"operation": "update", "nr_ref": "S-1", "moc_w": 1200},
        {"operation": "add", "nr_ref": "N", "moc_w": 600, "wysokosc_nad_terenem_m": 12, **place(6000, 4000)},
    ]
    text = client.post(f"{API}/export", json={"operations": operations}).text
    assert list(csv.DictReader(io.StringIO(text)))[2]["teryt_gmi"] == "9999022"
    path = tmp_path / "zmiany.csv"
    path.write_text(text, encoding="utf-8")
    inventory = [{k: str(v) for k, v in s.items()} for s in client.get(f"{API}/config").json()["sirens"]]
    apply_updates(inventory, read_updates(path), valid_gmina_codes={"9999022"})
    imported = client.post(f"{API}/import", content=text.encode()).json()["operations"]
    assert evaluate(client, *imported)["key"] == evaluate(client, *operations)["key"]


def test_bad_csv_is_rejected(client):
    for content in (b"a,b\n1,2\n", b"operation,nr_ref,moc_w\nupdate,S-0,abc\n", b"\xff\xfe\x00"):
        assert client.post(f"{API}/import", content=content).status_code == 422


def test_saved_scenario_and_point(client):
    operations = [{"operation": "disable", "nr_ref": "S-0"}]
    saved = client.post(f"{API}/scenarios", json={"name": "W1", "operations": operations}).json()
    assert client.get(f"{API}/scenarios/{saved['id']}").json()["operations"][0]["nr_ref"] == "S-0"
    assert client.get(f"{API}/scenarios/brak").status_code == 404
    heard = client.post(f"{API}/point", json={**place(2050, 4100), "operations": operations}).json()
    assert [s["nr_ref"] for s in heard["sirens"]] == ["S-1"]
    assert client.post(f"{API}/point", json=place(1000, 50)).status_code == 422


def test_saved_analyses_survive_restart_and_can_be_managed(client, tmp_path):
    data = client.app.state.areas.get("9999").data
    save_dataset(data, tmp_path / "data")
    disable = [{"operation": "disable", "nr_ref": "S-0"}]

    def start():
        return TestClient(create_app(tmp_path / "data", tmp_path / "state"))

    with start() as first:
        assert first.get(f"{API}/scenarios").json() == {"scenarios": []}
        ids = [first.post(f"{API}/scenarios", json={"name": n, "operations": disable}).json()["id"]
               for n in ("A", "B")]
        bad = {"name": "A", "operations": [{"operation": "disable", "nr_ref": "brak"}]}
        assert first.put(f"{API}/scenarios/{ids[0]}", json=bad).status_code == 422
        both = [*disable, {"operation": "disable", "nr_ref": "S-1"}]
        assert first.put(f"{API}/scenarios/{ids[0]}", json={"name": "A2", "operations": both}).json() == {"id": ids[0]}
    with start() as second:
        listed = {s["id"]: (s["name"], s["changes"]) for s in second.get(f"{API}/scenarios").json()["scenarios"]}
        assert listed == {ids[0]: ("A2", 2), ids[1]: ("B", 1)}
        assert second.delete(f"{API}/scenarios/{ids[1]}").status_code == 204
        assert second.delete(f"{API}/scenarios/{ids[1]}").status_code == 404
        assert second.put(f"{API}/scenarios/{ids[1]}", json={"name": "B", "operations": []}).status_code == 404
        assert [s["id"] for s in second.get(f"{API}/scenarios").json()["scenarios"]] == [ids[0]]


def test_interface_files_are_revalidated(client):
    for path in ("/", "/static/app.js", "/static/app.css"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_pdf_report(client):
    from pypdf import PdfReader

    added = {"operation": "add", "nr_ref": "N & <1>", "moc_w": 600, "wysokosc_nad_terenem_m": 12,
             **place(6000, 4000)}
    for operations in ([], [added, {"operation": "disable", "nr_ref": "S-0"},
                            {"operation": "update", "nr_ref": "S-1", "moc_w": 900}]):
        response = client.post(f"{API}/report", json={"operations": operations, "name": "A <b> & B", "threshold": 70})
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/pdf"
        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
        for part in ("A <b> & B", "70 dB(A)", "Mapa pokrycia", "Mapa zmian", "S-0", "S-1", "sposób montażu", "Szacunkowe koszty"):
            assert part in text
        assert ("N & <1>" in text) == bool(operations)
        # Nowa syrena i wymiana na mocniejszą: 2 x 40 000 zł.
        assert ("80\u00a0000\u00a0zł" in text.replace(" ", "\u00a0")) == bool(operations)
    assert client.post(f"{API}/report", json={"threshold": 66}).status_code == 422
    bad = [{"operation": "disable", "nr_ref": "brak"}]
    assert client.post(f"{API}/report", json={"operations": bad}).status_code == 422


def test_pareto_stages():
    from soia.live.report import _stages, _tick

    assert _stages([50, 30, 15, 5]) == [(0.5, 1), (0.8, 2), (0.95, 3), (1.0, 4)]
    assert _stages([100]) == [(1.0, 1)]
    assert _stages([]) == _stages([0.0]) == []
    assert [_tick(v, 5) for v in (5, 17_000, 30_000, 0.9)] == [1, 5_000, 10_000, 0.2]


def test_report_costs(client):
    from soia.live import report

    engine = client.app.state.areas.get("9999")
    sirens = engine.data.sirens
    old = [dict(s) for s in sirens]
    try:
        for siren, gsm in zip(sirens, (False, False)):
            siren["gsm"] = gsm
        new = {"operation": "add", "moc_w": 600.0, "wysokosc_nad_terenem_m": 12.0}
        spot, other = place(6000, 4000), place(6000, 5000)

        def costs(*operations):
            return report._Report(engine, list(operations), "", 65, 900, 5, True)._costs()
        assert costs()["total"] == 2 * 5_000
        # Doposażenie wszystkich syren daje cały zasięg, najpierw ta z większym zyskiem.
        curve = report._Report(engine, [], "", 65, 900, 5, True)._gsm_curve()
        covered = engine.baseline.summary["population"][0]["ge65"]
        assert curve["start"] == 0 and sum(curve["gains"]) == pytest.approx(covered, abs=1)
        assert curve["gains"] == sorted(curve["gains"], reverse=True)
        # Dwie propozycje w jednym punkcie to jedna syrena; wyłączona nie wymaga integracji.
        found = costs({**new, "nr_ref": "A", **spot}, {**new, "nr_ref": "B", **spot, "moc_w": 900.0},
                      {**new, "nr_ref": "C", **other}, {"operation": "disable", "nr_ref": "S-0"})
        assert [len(found[k]) for k in ("added", "stronger", "gsm")] == [2, 0, 1]
        assert max(s["moc_w"] for s in found["added"]) == 900 and found["total"] == 85_000
        # Mocniejsza syrena zastępuje integrację, słabsza nie jest zakupem.
        assert costs({"operation": "update", "nr_ref": "S-0", "moc_w": 900.0})["total"] == 45_000
        assert costs({"operation": "update", "nr_ref": "S-0", "wysokosc_nad_terenem_m": 15.0})["total"] == 10_000
    finally:
        for siren, before in zip(sirens, old):
            siren.clear()
            siren.update(before)


def test_missing_dataset_has_actionable_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="soia live prepare"):
        load_dataset(tmp_path)


def small_dataset(root):
    grid, surface = Grid(X0, Y0, 50.0, 40, 40), Grid(X0 - 500, Y0 + 500, 10.0, 300, 300)
    relief = np.random.default_rng(1).uniform(200, 1300, surface.shape).astype(np.float32)
    save_dataset(Dataset(
        meta={"teryt": "2403", "nazwa": "t", "terrain": "Copernicus 30 m", "created": "2026-01-01",
              "sources": ["Teren: Copernicus", "Las: x"], "gminy": []},
        grid=grid, surface_grid=surface, terrain=relief,
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=np.ones(grid.shape, np.uint8), population=np.ones(grid.shape, np.float32),
        v10_class=np.zeros(grid.shape, np.uint8), sirens=[], proposals=[], boundary={},
    ), root)
    return relief


def test_terrain_survives_packing(tmp_path):
    relief = small_dataset(tmp_path)
    assert np.abs(load_dataset(tmp_path).terrain - relief).max() <= 0.0501


def test_terrain_replacement_requires_full_coverage(tmp_path, monkeypatch):
    from soia.live import sources
    from soia.live.prepare import replace_terrain

    relief = small_dataset(tmp_path)
    holes = np.full(relief.shape, 400, np.float32)
    holes[:, 100:] = np.nan
    monkeypatch.setattr(sources, "gugik_terrain", lambda *a: holes)
    with pytest.raises(sources.SourceError, match="dane bez zmian"):
        replace_terrain(tmp_path, tmp_path)
    assert load_dataset(tmp_path).meta["terrain"] == "Copernicus 30 m"

    border = np.full(relief.shape, 400, np.float32)
    border[:, :10] = np.nan
    monkeypatch.setattr(sources, "gugik_terrain", lambda *a: border)
    assert replace_terrain(tmp_path, tmp_path)["terrain"] == "NMT GUGiK"
    changed = load_dataset(tmp_path)
    assert (changed.terrain[:, 10:] == 400).all() and np.isfinite(changed.terrain).all()
    assert changed.meta["sources"][0].startswith("Teren: NMT GUGiK")


def bdot_package(cache, trees, buildings, name="2403_GML.zip", extra=()):
    """Paczka jak z GUGiK: warstwy GML z rozszerzeniem .xml."""
    import zipfile

    import geopandas as gpd
    from shapely.geometry import box

    folder = cache / "bdot10k"
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / name, "w") as archive:
        for layer, column, rows in (
            ("OT_PTLZ_A", "rodzaj", trees), ("OT_BUBD_A", "kategoriaIstnienia", buildings),
            *extra,
        ):
            path = folder / f"{layer}.gml"
            gpd.GeoDataFrame(
                {column: [kind for kind, _ in rows]},
                geometry=[box(X0 + x, Y0 - y - h, X0 + x + w, Y0 - y) for _, (x, y, w, h) in rows],
                crs=2180,
            ).to_file(path, driver="GML")
            archive.write(path, f"PL.PZGiK.1.2403/BDOT10k/PL.PZGiK.1.2403__{layer}.xml")


def test_cover_replacement_changes_only_the_powiat(tmp_path):
    from soia.live.prepare import replace_cover

    small_dataset(tmp_path)
    before = load_dataset(tmp_path)
    before.forest[:] = 1
    before.built[:20] = 7
    save_dataset(before, tmp_path)
    # Las wychodzi 200 m poza powiat; zadrzewienie i budynek w budowie się nie liczą.
    bdot_package(
        tmp_path,
        [("las", (-200, 0, 400, 300)), ("zagajnik", (1000, 1000, 100, 100)),
         ("zadrzewienie", (500, 500, 300, 300))],
        [("eksploatowany", (1500, 1500, 50, 50)), ("w budowie", (600, 1500, 50, 50))],
    )
    result = replace_cover(tmp_path, tmp_path)
    after = load_dataset(tmp_path)
    inside = np.zeros(after.forest.shape, bool)
    inside[50:250, 50:250] = True
    assert (after.forest[~inside] == 1).all() and (after.built[~inside] == before.built[~inside]).all()
    assert after.forest[inside].sum() == 20 * 30 + 10 * 10
    assert after.forest[60, 60] == 1 and after.forest[155, 155] == 1 and after.forest[110, 110] == 0
    assert after.built[202, 202] == 100 and after.built[202, 112] == 0
    assert result["budynki"] == 1 and result["las_km2"] == {"przed": 4.0, "po": 0.1}
    assert after.meta["sources"][1].startswith("Las: BDOT10k")
    assert after.meta["sources"][0] == before.meta["sources"][0]
    assert np.array_equal(after.terrain, before.terrain)


def test_cover_replacement_rejects_foreign_package(tmp_path):
    from soia.live import sources
    from soia.live.prepare import replace_cover

    small_dataset(tmp_path)
    bdot_package(
        tmp_path, [("las", (90000, 0, 100, 100))], [("eksploatowany", (90000, 0, 50, 50))]
    )
    files = {p.name: p.read_bytes() for p in tmp_path.glob("*.*") if p.is_file()}
    with pytest.raises(sources.SourceError, match="dane bez zmian"):
        replace_cover(tmp_path, tmp_path)
    assert files == {p.name: p.read_bytes() for p in tmp_path.glob("*.*") if p.is_file()}


def test_single_user_without_accounts(client):
    assert client.get("/api/session").json()["areas"][0]["code"] == "9999"
    assert set(client.get("/api/session").json()) == {"areas"}
    for path in ("/logowanie", "/administracja", "/api/admin/users", "/9999", "/api/areas/0000/config"):
        assert client.get(path).status_code == 404
    page = client.get("/").text + client.get("/static/app.js").text
    assert not any(word in page for word in ("logowanie", "administracja", "Wyloguj"))
