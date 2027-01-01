"""Zestaw kilku powiatów: granice, dane źródłowe i metadane."""

import zipfile

import numpy as np
import pytest

pytest.importorskip("numba")
pytest.importorskip("fastapi")

import geopandas as gpd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from shapely.geometry import box  # noqa: E402

from soia.live import prepare as prep  # noqa: E402
from soia.live import sources  # noqa: E402
from soia.live.app import create_app  # noqa: E402
from soia.live.dataset import Dataset, Grid, load_dataset, powiat_codes, save_dataset  # noqa: E402

X0, Y0 = 480000.0, 220000.0
CODES = ["0206", "0261"]


def square(x, y, w, h):
    return box(X0 + x, Y0 - y - h, X0 + x + w, Y0 - y)


@pytest.fixture
def layers(tmp_path):
    """Miasto 0261 wewnątrz powiatu 0206, jego sąsiad i powiat odległy o 100 km."""
    city = square(1000, 0, 1000, 2000)
    rows = [
        ("0261", "Miasto", "0261011", "Miasto", city),
        ("0206", "ziemski", "0206022", "Beta", square(2000, 0, 1000, 2000)),
        ("0206", "ziemski", "0206012", "Alfa", square(0, 0, 1000, 2000)),
        ("1201", "daleki", "1201012", "Gamma", square(100000, 0, 1000, 1000)),
    ]
    path = tmp_path / "layers/soia-quickstart.gpkg"
    path.parent.mkdir()
    names = ("teryt_pow", "powiat", "teryt_gmi", "gmina")
    frame = {name: [row[i] for row in rows] for i, name in enumerate(names)}
    gpd.GeoDataFrame(frame, geometry=[r[4] for r in rows], crs=2180).to_file(path, layer="gminy")
    points = [r[4].centroid for r in rows]
    wgs = gpd.GeoSeries(points, crs=2180).to_crs(4326)
    gpd.GeoDataFrame({
        "candidate_id": [f"K{i}" for i in range(4)], "lat": wgs.y, "lon": wgs.x,
        "recommended_power_class_w": 600, "new_pop_ge65_proxy": 5.0,
        "candidate_type": "gap_centroid", "recommended_action": "nowa_syrena",
        "gmina": frame["gmina"], "teryt_gmi": frame["teryt_gmi"],
    }, geometry=points, crs=2180).to_file(path, layer="candidates")
    return path


def test_area_joins_neighbours_and_rejects_bad_codes(layers):
    assert prep.load_area(layers, CODES).gmina.tolist() == ["Alfa", "Beta", "Miasto"]
    assert prep.load_area(layers, ["0206"]).gmina.tolist() == ["Alfa", "Beta"]
    with pytest.raises(ValueError, match="0299"):
        prep.load_area(layers, ["0206", "0299"])
    with pytest.raises(ValueError, match="zbyt daleko"):
        prep.load_area(layers, ["0206", "1201"])
    for codes in ([], ["0206011"]):
        with pytest.raises(ValueError, match="czterocyfrowych"):
            prep.load_area(layers, codes)


def test_names_and_codes():
    city, land = {"teryt": "0261", "nazwa": "Jelenia Góra"}, {"teryt": "0206", "nazwa": "karkonoski"}
    assert prep.area_name([land]) == "powiat karkonoski"
    assert prep.area_name([land, city]) == "powiat karkonoski i Jelenia Góra"
    assert prep.area_name([land, land, city]).count(",") == 1
    assert prep.dataset_code(["0261", "0206", "0261"]) == "0206-0261"
    assert powiat_codes({"teryt": "2403"}) == ["2403"]
    assert powiat_codes({"teryt": "0206-0261", "powiaty": [land, city]}) == CODES


def test_prepare_builds_one_dataset(layers, tmp_path, monkeypatch):
    """Cały przebieg `prepare` bez sieci: źródła rastrowe i wydanie są podstawione."""
    homes = [square(x, 1000, 10, 10).centroid for x in (500, 1500, 2500, 3500)]
    archive = tmp_path / "building_population_V11.gpkg"
    gpd.GeoDataFrame(
        {"area_m2": 100.0, "pop_night": [1.0, 10.0, 100.0, 1000.0]}, geometry=homes, crs=2180
    ).to_file(archive)
    rest = tmp_path / "grid_residual_population_V11.gpkg"
    gpd.GeoDataFrame({"pop_night": [0.5]}, geometry=homes[:1], crs=2180).to_file(rest)
    monkeypatch.setattr(prep.sources, "fetch_zip_member", lambda u, s, suffix, target: target)
    monkeypatch.setattr(prep.sources, "worldcover_forest", lambda g, c: np.zeros(g.shape, "u1"))
    monkeypatch.setattr(prep.sources, "copernicus_surface", lambda g, c: np.full(g.shape, 300, "f4"))
    monkeypatch.setattr(prep.sources, "warp_to_grid", lambda p, g, r: np.zeros(g.shape, "f4"))
    monkeypatch.setattr(
        prep, "load_manifest",
        lambda p: {"archives": [{"role": "derived", "url": "", "size_bytes": 0}]},
    )
    wgs = gpd.GeoSeries(homes, crs=2180).to_crs(4326)
    monkeypatch.setattr(prep, "table_path", lambda root, name: root / name)
    monkeypatch.setattr(prep, "read_csv", lambda path: [
        {"nr_ref": f"S{i}", "lat": p.y, "lon": p.x, "moc_w": "600", "wysokosc_nad_terenem_m": "10",
         "rodzaj_syreny": "cyfrowa", "wlasciciel": "OSP", "gsm_flag": str(i % 2), "gmina": "Alfa"} for i, p in enumerate(wgs)
    ])
    result = prep.prepare(
        ["0261", "0206"], data_root=tmp_path, manifest_path=tmp_path, cache=tmp_path,
        output=tmp_path / "out", terrain_source="copernicus", name="KM PSP Miasto", corrections=None,
    )
    data = load_dataset(tmp_path / "out")
    assert result["obszar"] == data.meta["nazwa"] == "KM PSP Miasto"
    assert data.meta["teryt"] == "0206-0261" and powiat_codes(data.meta) == CODES
    assert [g["nazwa"] for g in data.meta["gminy"]] == ["Alfa", "Beta", "Miasto"]
    assert float(data.population.sum()) == 111.5       # bez domu poza obszarem
    assert [s["in_powiat"] for s in data.sirens] == [True, True, True, False]
    assert {s["wlasciciel"] for s in data.sirens} == {"OSP"}
    assert [s["gsm"] for s in data.sirens] == [False, True, False, True]
    assert {(p["place"], p["action"]) for p in data.proposals} == {("punkt w luce, brak budynku", "nowa_syrena")}
    assert sorted(p["nr_ref"] for p in data.proposals) == ["K0", "K1", "K2"]
    levels = [f["properties"]["level"] for f in data.boundary["features"]]
    assert levels.count("powiat") == 2 and levels.count("gmina") == 3

    with TestClient(create_app(tmp_path / "out", tmp_path / "state")) as client:
        config = client.get("/api/areas/0206-0261/config").json()
        assert config["obszar"] == "KM PSP Miasto"
        assert [p["teryt"] for p in config["powiaty"]] == CODES
        rows = client.post("/api/areas/0206-0261/scenario", json={}).json()["population"]
        assert [row["teryt"] for row in rows] == ["0206-0261", "0206012", "0206022", "0261011"]


def two_powiaty(root):
    """Lewa połowa to 0206, prawa 0261."""
    grid, surface = Grid(X0, Y0, 50.0, 40, 40), Grid(X0 - 500, Y0 + 500, 10.0, 300, 300)
    gmina = np.ones(grid.shape, np.uint8)
    gmina[:, 20:] = 2
    save_dataset(Dataset(
        meta={"teryt": "0206-0261", "nazwa": "t", "terrain": "Copernicus 30 m",
              "created": "2026-01-01", "sources": ["Teren: x", "Las: x"],
              "powiaty": [{"teryt": code, "nazwa": code} for code in CODES],
              "gminy": [{"teryt": "0206012", "nazwa": "A"}, {"teryt": "0261011", "nazwa": "B"}]},
        grid=grid, surface_grid=surface, terrain=np.full(surface.shape, 300, np.float32),
        forest=np.zeros(surface.shape, np.uint8), built=np.zeros(surface.shape, np.uint8),
        gmina=gmina, population=np.ones(grid.shape, np.float32),
        v10_class=np.zeros(grid.shape, np.uint8), sirens=[], proposals=[], boundary={},
    ), root)


def package(cache, code, forest, building):
    folder = cache / "bdot10k"
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / f"{code}_GML.zip", "w") as archive:
        for layer, column, kind, shape in (
            ("OT_PTLZ_A", "rodzaj", "las", forest),
            ("OT_BUBD_A", "kategoriaIstnienia", "eksploatowany", building),
        ):
            path = folder / f"{code}_{layer}.gml"
            gpd.GeoDataFrame({column: [kind]}, geometry=[shape], crs=2180).to_file(path, driver="GML")
            archive.write(path, f"PL.PZGiK__{layer}.xml")


def test_cover_uses_every_package_and_checks_each_powiat(tmp_path):
    two_powiaty(tmp_path)
    package(tmp_path, "0206", square(0, 0, 100, 100), square(500, 500, 50, 50))
    package(tmp_path, "0261", square(1500, 0, 100, 100), square(1500, 500, 50, 50))
    result = prep.replace_cover(tmp_path, tmp_path)
    data = load_dataset(tmp_path)
    assert result["budynki"] == 2 and set(result["zabudowa_po_do_przed"]) == set(CODES)
    assert data.forest[50:60, 50:60].all() and data.forest[50:60, 200:210].all()
    assert data.forest.sum() == 200 and data.built[102, 102] > 0 and data.built[102, 202] > 0

    # Zabudowa miasta leży w całości w drugim powiecie: suma się zgadza, powiat nie.
    package(tmp_path, "0261", square(1500, 0, 100, 100), square(300, 1500, 50, 50))
    files = {p.name: p.read_bytes() for p in tmp_path.glob("*.*") if p.is_file()}
    with pytest.raises(sources.SourceError, match="0261; dane bez zmian"):
        prep.replace_cover(tmp_path, tmp_path)
    assert files == {p.name: p.read_bytes() for p in tmp_path.glob("*.*") if p.is_file()}


def test_terrain_must_cover_each_powiat(tmp_path, monkeypatch):
    two_powiaty(tmp_path)
    nmt = np.full((300, 300), 400, np.float32)
    nmt[:, 245:] = np.nan          # tylko brzeg 0261
    monkeypatch.setattr(sources, "gugik_terrain", lambda *a: nmt)
    with pytest.raises(sources.SourceError, match="powiatu 0261"):
        prep.replace_terrain(tmp_path, tmp_path)
    monkeypatch.setattr(sources, "gugik_terrain", lambda *a: np.full((300, 300), 400, "f4"))
    assert prep.replace_terrain(tmp_path, tmp_path)["pokrycie_powiatu"] == {"0206": 1, "0261": 1}


def test_town_and_rural_gmina_with_one_name_are_told_apart():
    import geopandas as gpd
    from shapely.geometry import box

    from soia.live import prepare as prep

    x, y = 480000.0, 220000.0
    frame = gpd.GeoDataFrame({"teryt_gmi": ["0207011", "0207032", "0207043"], "gmina": ["Góra", "Góra", "Lubawka"]},
                             geometry=[box(x + i * 1000, y, x + i * 1000 + 1000, y + 1000) for i in range(3)], crs=2180)
    named = prep.distinct_names(frame)
    assert list(named.gmina) == ["Góra (miasto)", "Góra (gmina wiejska)", "Lubawka"]
    points = gpd.GeoSeries(gpd.points_from_xy([x + 500, x + 1500, x + 2500, x + 9000], [y + 500] * 4), crs=2180).to_crs(4326)
    # Nazwa spoza swojego terenu zostaje, żeby panel pokazał ją „do sprawdzenia”.
    items = [{"gmina": "Góra", "lon": p.x, "lat": p.y} for p in points]
    assert [i["gmina"] for i in prep._rename_by_place(items, named)] == [
        "Góra (miasto)", "Góra (gmina wiejska)", "Góra", "Góra"]
    single = frame.iloc[1:].reset_index(drop=True)
    assert "ewidencja" not in prep.distinct_names(single) and prep._rename_by_place(items, single) is items
