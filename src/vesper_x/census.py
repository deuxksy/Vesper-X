"""Collect complete census snapshots and publish each source transactionally."""
import json
from datetime import datetime, timezone
import shlex
import sqlite3
import subprocess
from pathlib import Path

import httpx

SEED = Path(__file__).with_name("data") / "census_seed.db"


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, uri=True)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 1:
            return
        if version != 0:
            raise ValueError(f"Unsupported census schema version {version}")
        db.execute("ATTACH DATABASE ? AS seed", (SEED.as_uri() + "?mode=ro",))
        db.execute("BEGIN IMMEDIATE")
        for kind, name, sql in db.execute(
            "SELECT type,name,sql FROM seed.sqlite_master WHERE type IN ('table','view') ORDER BY type"
        ).fetchall():
            if db.execute("SELECT 1 FROM main.sqlite_master WHERE name=?", (name,)).fetchone():
                continue
            db.execute(sql)
            if kind == "table":
                db.execute(f'INSERT INTO main."{name}" SELECT * FROM seed."{name}"')
        required = {"models": {"id","grade","region","slug","canonical_name","is_aggregator"},
                    "model_names": {"site_id","model_id","variant","post_count","slug_url"},
                    "archive_artists": {"model_id","region","folder_name","album_count","size_kb"}}
        for table, columns in required.items():
            present = {c[1] for c in db.execute(f"PRAGMA main.table_info({table})")}
            if not columns <= present:
                raise ValueError(f"Unsupported legacy table {table}: missing {columns-present}")
        db.execute("CREATE TABLE initial_model_names AS SELECT * FROM model_names")
        db.execute("CREATE TABLE initial_archive_artists AS SELECT * FROM archive_artists")
        view = db.execute("SELECT sql FROM sqlite_master WHERE name='v_model_summary'").fetchone()[0]
        db.execute("DROP VIEW v_model_summary")
        db.execute("DROP TABLE archive_artists")
        db.execute("CREATE TABLE archive_artists(model_id INTEGER REFERENCES models(id),region TEXT,"
                   "folder_name TEXT,album_count INTEGER,size_kb INTEGER,PRIMARY KEY(region,folder_name))")
        db.execute("INSERT INTO archive_artists SELECT * FROM initial_archive_artists")
        db.execute(view)
        for name, slug, grade, region, aggregator in db.execute(
            "SELECT canonical_name,slug,grade,region,is_aggregator FROM seed.models"
        ).fetchall():
            if db.execute("SELECT 1 FROM models WHERE canonical_name=?", (name,)).fetchone():
                continue
            if db.execute("SELECT 1 FROM models WHERE slug=?", (slug,)).fetchone():
                raise ValueError(f"Conflicting model slug: {slug}")
            db.execute("INSERT INTO models(canonical_name,slug,grade,region,is_aggregator) "
                       "VALUES (?,?,?,?,?)", (name,slug,grade,region,aggregator))
        db.execute("INSERT OR IGNORE INTO model_names SELECT n.site_id,m.id,n.variant,n.post_count,n.slug_url "
                   "FROM seed.model_names n JOIN seed.models s ON n.model_id=s.id "
                   "JOIN main.models m ON m.canonical_name=s.canonical_name")
        db.execute("INSERT OR IGNORE INTO archive_artists SELECT m.id,a.region,a.folder_name,a.album_count,a.size_kb "
                   "FROM seed.archive_artists a JOIN seed.models s ON a.model_id=s.id "
                   "JOIN main.models m ON m.canonical_name=s.canonical_name")
        db.execute("PRAGMA user_version=1")
        db.commit()
    finally:
        db.close()


def taxonomy(client, domain, taxonomy):
    rows = []
    seen = set()
    page = 1
    while True:
        response = client.get(f"https://{domain}/wp-json/wp/v2/{taxonomy}",
                              params={"page": page, "per_page": 100, "orderby": "id"})
        response.raise_for_status()
        pages = int(response.headers["X-WP-TotalPages"])
        total = int(response.headers["X-WP-Total"])
        for item in response.json():
            if item["id"] in seen:
                raise ValueError("Repeated taxonomy entry")
            seen.add(item["id"])
            rows.append((item["name"], int(item["count"]), item["link"]))
        if page >= pages:
            if not rows or len(rows) != total:
                raise ValueError("Incomplete taxonomy listing")
            return rows
        page += 1


SCAN = """
import json, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
rows = []
for region in ('KOR','JPN','CHN','SEA','WEST','ETC'):
    base = root / region
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        artists = entry.iterdir() if len(entry.name) == 1 and entry.name.isascii() and entry.name.isalpha() else [entry]
        for artist in artists:
            if artist.is_dir():
                albums = sum(child.is_dir() for child in artist.iterdir())
                size = int(subprocess.check_output(['du','-sk','--',str(artist)]).split()[0])
                rows.append((region,str(artist.relative_to(base)),albums,size))
print(json.dumps(rows))
"""


def collect(source, config):
    if source == "heritage":
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "--", config.archive_host, "python3 - " + shlex.quote(config.archive_root)],
                                input=SCAN, text=True, capture_output=True, check=True)
        rows = json.loads(result.stdout)
        if not rows:
            raise ValueError("Empty archive scan")
        return rows
    with httpx.Client(proxy=config.proxy, follow_redirects=True, timeout=30) as client:
        if source == "misskon":
            return taxonomy(client, "misskon.com", "tags")
        return taxonomy(client, "cosplaytele.com", "categories")


def publish(path, source, started, rows):
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS census_runs "
                   "(source TEXT, started INTEGER, observations TEXT, PRIMARY KEY(source,started))")
        db.execute("INSERT INTO census_runs VALUES (?,?,?)", (source, started, json.dumps(rows)))
        latest = db.execute("SELECT max(started) FROM census_runs WHERE source=?", (source,)).fetchone()[0]
        if latest != started:
            return
        site = 1 if source == "misskon" else 2
        if source == "heritage":
            previous = {(region, folder): mid for region, folder, mid in
                        db.execute("SELECT region,folder_name,model_id FROM archive_artists")}
            db.execute("DELETE FROM archive_artists")
        else:
            previous = dict(db.execute("SELECT variant,model_id FROM model_names WHERE site_id=?", (site,)))
            db.execute("DELETE FROM model_names WHERE site_id=?", (site,))
        from vesper_x.models_db import tokens, flat
        candidates = [(label, mid, tokens(label), flat(label)) for label, mid in db.execute(
            "SELECT variant, model_id FROM model_names JOIN models ON models.id=model_id "
            "WHERE is_aggregator=0 AND (site_id=1 OR ?='heritage')", (source,)
        )]
        if source != "heritage":
            date = datetime.fromtimestamp(started / 1e9, timezone.utc).date().isoformat()
            db.execute("UPDATE sites SET census_date=? WHERE id=?", (date,site))
        for row in rows:
            if len(row) != (4 if source == "heritage" else 3):
                raise ValueError("Invalid observation")
            name = Path(row[1]).name if source == "heritage" else row[0]
            key = (row[0], row[1]) if source == "heritage" else name
            if source == "cosplaytele" and name.lower().startswith(
                ("cosplay", "free style", "game", "anime", "video", "nude", "ero", "ai ")
            ) and name not in previous:
                continue
            mid = previous.get(key)
            if mid is None:
                curated = db.execute("SELECT canonical FROM curated_names WHERE variant=?", (name,)).fetchone()
                name = curated[0] if curated else name
                found = db.execute("SELECT id FROM models WHERE canonical_name=? UNION ALL "
                                   "SELECT model_id FROM model_names WHERE variant=? LIMIT 1", (name,name)).fetchone()
                if not found and source != "misskon":
                    roman, cjk = tokens(name)
                    compact = flat(name)
                    matches = {candidate for _, candidate, (r,c), f in candidates
                               if cjk & c or len(roman & r) >= (1 if source == "heritage" else 2)
                               or (min(len(f),len(compact)) >= 4 and (f in compact or compact in f))}
                    if len(matches) == 1:
                        found = (matches.pop(),)
                if found:
                    mid = found[0]
                else:
                    mid = db.execute("INSERT INTO models(canonical_name) VALUES (?)", (name,)).lastrowid
                    db.execute("UPDATE models SET slug=? WHERE id=?", (f"model-{mid}",mid))
            if source == "heritage":
                db.execute("INSERT INTO archive_artists VALUES (?,?,?,?,?)", (mid,*row))
            else:
                db.execute("INSERT OR REPLACE INTO model_names VALUES (?,?,?,?,?)", (site,mid,*row))
