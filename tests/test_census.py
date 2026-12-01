import sqlite3
import httpx
import pytest

from vesper_x.census import initialize, publish, taxonomy


def test_seed_and_migration(tmp_path):
    path = tmp_path / "catalog.db"
    initialize(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM legacy_misskon_census_full").fetchone() == (446,)
        assert db.execute("SELECT count(*) FROM sites WHERE rar_password IS NOT NULL").fetchone() == (0,)
        db.execute("UPDATE models SET grade='custom' WHERE id=1")
    initialize(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT grade FROM models WHERE id=1").fetchone() == ("custom",)


def test_publish_atomic_and_ordered(tmp_path):
    path = tmp_path / "catalog.db"
    initialize(path)
    publish(path, "misskon", 2, [("Artist", 12, "https://example.org/a")])
    publish(path, "misskon", 1, [("Artist", 1, "https://example.org/a")])
    with pytest.raises(ValueError):
        publish(path, "misskon", 3, [()])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT post_count FROM model_names WHERE variant='Artist'").fetchone() == (12,)
        assert db.execute("SELECT count(*) FROM census_runs").fetchone() == (2,)


def test_incomplete_taxonomy():
    def respond(request):
        return httpx.Response(200, headers={"X-WP-TotalPages":"1","X-WP-Total":"2"},
                              json=[{"id":1,"name":"a","count":3,"link":"https://example.org/a"}])
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError, match="Incomplete"):
            taxonomy(client, "example.org", "tags")


def test_refresh_retains_baseline_and_updates_date(tmp_path):
    path = tmp_path / "catalog.db"
    initialize(path)
    publish(path, "cosplaytele", 1_700_000_000_000_000_000,
            [("Cosplay Example", 9, "https://example.org/category"), ("New Artist", 2, "https://example.org/new")])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM initial_model_names WHERE site_id=2").fetchone()[0] > 1
        assert db.execute("SELECT variant FROM model_names WHERE site_id=2").fetchall() == [("New Artist",)]
        assert db.execute("SELECT census_date FROM sites WHERE id=2").fetchone() == ("2023-11-14",)


def test_same_folder_in_two_regions(tmp_path):
    path = tmp_path / "catalog.db"
    initialize(path)
    publish(path, "heritage", 1, [("KOR","Artist",1,32),("JPN","Artist",2,64)])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT sum(album_count) FROM archive_artists").fetchone() == (3,)
