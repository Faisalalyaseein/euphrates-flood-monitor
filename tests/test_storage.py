"""The cache button deletes only downloaded images, tidying keeps everything that has no other copy, names never repeat."""
from engine import storage


def _put(path, size=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_clearing_the_cache_touches_only_the_downloaded_images(tmp_path):
    images = [_put(tmp_path / "s2" / "k" / "a.tif", 100), _put(tmp_path / "s1" / "k" / "b.tif", 50),
              _put(tmp_path / "anc" / "c_dem.tif", 5), _put(tmp_path / "s2" / "meta" / "m.json", 1)]
    others = [_put(tmp_path / "notes.txt"), _put(tmp_path / "mine.tif"), _put(tmp_path / "s2" / "keep.docx")]
    assert storage.cache_size(tmp_path) == (156, 4)
    assert storage.clear_cache(tmp_path) == (156, 4, 0)
    assert not any(p.exists() for p in images) and all(p.exists() for p in others)
    assert storage.cache_size(tmp_path) == (0, 0) and not (tmp_path / "s1" / "k").exists()


def test_tidying_removes_copies_and_keeps_what_exists_only_in_a_part(tmp_path):
    _put(tmp_path / "rasters" / "a.tif")
    _put(tmp_path / "vectors" / "flood_change.gpkg")
    _put(tmp_path / "report" / "r.html")
    part = tmp_path / "parts" / "part_001"
    copy = [_put(part / "rasters" / "a.tif"), _put(part / "rasters" / "a.tif.aux.xml"), _put(part / "vectors" / "flood_change.gpkg"),
            _put(part / "report" / "p.png")]
    kept = [_put(part / "rasters" / "only_here.tif"), _put(part / "metadata.json"), _put(part / "tables" / "section_statistics.csv"),
            _put(part / "styles" / "s.qml")]                                  # no merged styles folder: kept
    assert storage.drop_duplicates(tmp_path) == 40
    assert not any(p.exists() for p in copy) and all(p.exists() for p in kept)


def test_a_result_name_says_what_is_inside_and_is_never_used_twice(tmp_path):
    event = ("2026-12-10", "2026-12-16")
    name = storage.result_name(tmp_path, event, "s1", (410.2, 219.8))
    assert name == "flood_20261210_20261216_km220-410_radar"
    (tmp_path / name).mkdir()
    assert storage.result_name(tmp_path, event, "s1", (410.2, 219.8)) == name + "_2"
    _put(tmp_path / "_tmp" / f"{name}_2_request.json")
    assert storage.result_name(tmp_path, event, "s1", (410.2, 219.8)) == name + "_3"
    assert storage.result_name(tmp_path, event, "s2") == "flood_20261210_20261216_optical"
