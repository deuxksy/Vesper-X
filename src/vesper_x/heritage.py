"""Heritage 아카이브 정리 모듈 — aria2 이후 구간(압축 해제·정리·이력)의 소유자.

heritage ~/bin의 extract_loop/organize_models 스크립트를 이식한 것이다.
3층 구조: Runner(ssh subprocess+재시도) / 순수 로직(RULE 매칭·비번·decode)
/ 오케스트레이션(HeritageArchive.process). 이력은 cosplay.db heritage_files.
"""
import sqlite3
import subprocess
import urllib.parse
from pathlib import Path
from typing import Optional

ARCHIVE_ROOT_DEFAULT = "/mnt/data2/torrent/downloads/aria"

# heritage organize_models.py의 PASSWORDS와 동일 순서
PASSWORDS: list[str] = ["cosplaytele", "misskon.com", "mrcong.com"]

# heritage organize_models.py의 RULES 8개를 이식 — target_dir은 archive_root 기준 상대경로
RULES: list[dict] = [
    {"keywords": ["yeha", "예하"], "target_dir": "KOR/Yeha (예하)"},
    {"keywords": ["seoahn", "seoan", "서안"], "target_dir": "KOR/Seoahn (서안)"},
    {"keywords": ["cncmeng8", "白日梦", "bairimeng"],
     "target_dir": "CHN/c/Cncmeng8 (白日梦)"},
    {"keywords": ["jiu yan", "jiuyan", "九言"], "target_dir": "CHN/j/Jiu Yan (九言)"},
    {"keywords": ["puypuy", "puypuychan", "プィプィ"],
     "target_dir": "CHN/Puypuychan (Puypuy プィプィ)"},
    {"keywords": ["byoru", "ビョル"], "target_dir": "SEA/Byoru (ビョル)"},
    {"keywords": ["itchika", "red-beryl"], "target_dir": "ETC/Itchika Red-Beryl"},
    {"keywords": ["wanco", "wanco chan"], "target_dir": "ETC/Wanco chan"},
]


def match_rule(name: str) -> Optional[str]:
    """소문자 부분문자열 매칭 — 첫 히트의 target_dir 반환, 미매칭 None."""
    lower = name.lower()
    for rule in RULES:
        if any(k in lower for k in rule["keywords"]):
            return rule["target_dir"]
    return None


def decode_archive_name(stem: str) -> str:
    """percent-encoding + '+'(space) 압축 파일명을 폴더명으로 decode."""
    return urllib.parse.unquote(stem).replace("+", " ")


def is_html_garbage(head: str) -> bool:
    """head 6바이트에 HTML magic이 있으면 만료 URL로 받은 쓰레기."""
    head = head[:6]
    return "<!" in head or "<html" in head


class HeritageHistory:
    """cosplay.db heritage_files 테이블 — '무엇을 언제 처리했는지'의 단일 소스.

    status: moved/extracted/garbage/skipped/failed. 멱등성은 is_done으로 담보한다.
    DB 파일이 없어도 생성된다 (tmp_path 테스트).
    """

    _DONE_STATUSES = ("moved", "extracted", "garbage")

    def __init__(self, db_path: Optional[Path] = None):
        if db_path is None:
            from vesper_x.models_db import DEFAULT_DB_PATH
            db_path = DEFAULT_DB_PATH
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.execute("""CREATE TABLE IF NOT EXISTS heritage_files (
                path TEXT PRIMARY KEY,
                kind TEXT,
                status TEXT,
                detail TEXT,
                processed_at TEXT DEFAULT (datetime('now')))""")
            self._conn.commit()
        return self._conn

    def record(self, path: str, kind: str, status: str, detail: str = "") -> None:
        conn = self._connect()
        conn.execute(
            """INSERT INTO heritage_files (path, kind, status, detail, processed_at)
               VALUES (?, ?, ?, ?, datetime('now'))
               ON CONFLICT(path) DO UPDATE SET
                 kind=excluded.kind, status=excluded.status,
                 detail=excluded.detail, processed_at=datetime('now')""",
            (path, kind, status, detail))
        conn.commit()

    def is_done(self, path: str) -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT 1 FROM heritage_files WHERE path = ? AND status IN (?,?,?)",
            (path, *self._DONE_STATUSES)).fetchone()
        return row is not None

    def recent(self, limit: int = 10) -> list[dict]:
        conn = self._connect()
        rows = conn.execute(
            "SELECT path, kind, status, detail, processed_at FROM heritage_files "
            "ORDER BY processed_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(zip(("path", "kind", "status", "detail", "processed_at"), r))
                for r in rows]