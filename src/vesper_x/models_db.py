"""cosplay.db 접근 계층 — 캐노니컬 모델 사전 (vesper models 조회 + 메타데이터 통일의 공통 기반).

동기화 키 설계:
  models.id    - DB 내부 조인 전용
  models.slug  - 외부 동기화 키 (폴더명/사이트 태그와 연결되는 안정 식별자)
  canonical_name - 표시명
DB 파일이 없으면 조용히 비활성(모든 조회 None) - 기존 파이프라인 동작 유지.
"""
import re
import sqlite3
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ((_ROOT / "data") if (_ROOT / "pyproject.toml").is_file()
                   else Path.home() / ".config" / "url-resolver") / "cosplay.db"


# 일반명사 토큰은 모델 매칭에 쓰지 않는다 - "ZinieQ (ジニCosplayer)"와
# "Unknown Cosplayer"가 cosplayer 토큰으로 잘못 이어지는 사고 방지
STOP_TOKENS = {"cosplayer", "cosplay", "coser", "photos", "photo", "video", "hd"}


def tokens(name: str) -> tuple[set, set]:
    """로마 토큰(3자+, 일반명사 제외)과 CJK 토큰(2자+)으로 분해."""
    return (set(re.findall(r"[a-z0-9_.]{3,}", name.lower())) - STOP_TOKENS,
            set(re.findall(r"[一-鿿぀-ヿ가-힯]{2,}", name)))


def flat(name: str) -> str:
    """공백/구둣점 제거한 소문자 전체 문자열 - 공백 변형 매칭용."""
    return re.sub(r"[^a-z0-9一-鿿぀-ヿ가-힯]", "", name.lower())


def _token_match(a: str, b: str) -> bool:
    (ar, ac), (br, bc) = tokens(a), tokens(b)
    if (ac and bc and (ac & bc)) or (ar and br and (ar & br)):
        return True
    fa, fb = flat(a), flat(b)
    return len(fa) >= 4 and len(fb) >= 4 and (fa in fb or fb in fa)


class ModelRegistry:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        if db_path is None:
            from vesper_x.census import initialize
            initialize(self.db_path)
        self._conn: Optional[sqlite3.Connection] = None
        self._variants: Optional[list[tuple[str, int]]] = None  # (variant, model_id) 캐시

    def _connect(self) -> Optional[sqlite3.Connection]:
        if not self.db_path.exists():
            return None
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
        return self._conn

    def _load_variants(self) -> list[tuple[str, int]]:
        if self._variants is None:
            conn = self._connect()
            rows = conn.execute(
                "SELECT mn.variant, mn.model_id FROM model_names mn "
                "JOIN models m ON m.id = mn.model_id WHERE m.is_aggregator = 0"
            ).fetchall() if conn else []
            self._variants = rows
        return self._variants

    def _resolve_model_id(self, query: str) -> Optional[int]:
        conn = self._connect()
        if conn is None:
            return None
        row = conn.execute(
            "SELECT model_id FROM model_names WHERE variant = ? LIMIT 1", (query,)).fetchone()
        if row:
            return row[0]
        row = conn.execute(
            "SELECT id FROM models WHERE slug = ? LIMIT 1", (query.lower(),)).fetchone()
        if row:
            return row[0]
        for variant, model_id in self._load_variants():
            if _token_match(query, variant):
                return model_id
        return None

    def _ensure_dispatch_log(self, conn: sqlite3.Connection) -> None:
        conn.execute("""CREATE TABLE IF NOT EXISTS dispatch_log (
            url TEXT PRIMARY KEY,
            dispatched_at TEXT DEFAULT (datetime('now')),
            note TEXT,
            direct_url TEXT,
            model_id INTEGER,
            status TEXT,
            post_url TEXT,
            title TEXT,
            site TEXT,
            collected_at TEXT,
            attempted_at TEXT,
            error TEXT)""")
        # 기존 테이블 컬럼 마이그레이션
        cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatch_log)")}
        for col in ("direct_url", "model_id", "status", "post_url", "title",
                    "site", "collected_at", "attempted_at", "error"):
            if col not in cols:
                conn.execute(f"ALTER TABLE dispatch_log ADD COLUMN {col} TEXT")

    # url 키는 파일 단위 불변 식별자다: collect 행은 mediafire/mega 파일페이지 URL,
    # legacy 행은 post URL. status NULL(legacy)은 dispatched로 취급한다.
    _DISPATCHED_EXPR = "COALESCE(status, 'dispatched') = 'dispatched'"

    def is_dispatched(self, url: str) -> bool:
        """이미 aria2에 전송한 URL인지 - 재크롤 중복 스킵용."""
        conn = self._connect()
        if conn is None:
            return False
        self._ensure_dispatch_log(conn)
        return conn.execute(
            f"SELECT 1 FROM dispatch_log WHERE url = ? AND {self._DISPATCHED_EXPR}",
            (url,)).fetchone() is not None

    def is_unavailable(self, url: str) -> bool:
        """영구 다운로드 불가로 기록된 URL인지 - 재크롤 중복 스킵용."""
        conn = self._connect()
        if conn is None:
            return False
        self._ensure_dispatch_log(conn)
        return conn.execute(
            "SELECT 1 FROM dispatch_log WHERE url = ? AND status = 'unavailable'",
            (url,)).fetchone() is not None

    def record_unavailable(self, url: str, reason: str,
                           model_name: Optional[str] = None) -> None:
        """영구 다운로드 불가 URL을 unavailable로 기록. dispatched 행은 덮어쓰지 않는다."""
        conn = self._connect()
        if conn is None:
            return
        self._ensure_dispatch_log(conn)
        model_id = self._resolve_model_id(model_name) if model_name else None
        conn.execute(
            """INSERT INTO dispatch_log (url, model_id, status, attempted_at, error)
               VALUES (?, ?, 'unavailable', datetime('now'), ?)
               ON CONFLICT(url) DO UPDATE SET
                 model_id=COALESCE(excluded.model_id, dispatch_log.model_id),
                 status='unavailable',
                 attempted_at=datetime('now'),
                 error=excluded.error
               WHERE COALESCE(dispatch_log.status, 'dispatched') <> 'dispatched'""",
            (url, model_id, reason))
        conn.commit()

    def record_collect(self, file_page_url: str, post_url: str, title: str,
                       site: str, direct_url: Optional[str] = None,
                       model_name: Optional[str] = None,
                       filename: Optional[str] = None) -> None:
        """수집 결과를 collected로 기록. dispatched 행은 재수집이 덮어쓰지 않는다."""
        conn = self._connect()
        if conn is None:
            return
        self._ensure_dispatch_log(conn)
        model_id = self._resolve_model_id(model_name) if model_name else None
        conn.execute(
            """INSERT INTO dispatch_log (url, post_url, title, site, note,
               direct_url, model_id, status, collected_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'collected', datetime('now'))
               ON CONFLICT(url) DO UPDATE SET
                 post_url=excluded.post_url, title=excluded.title,
                 site=excluded.site, note=excluded.note,
                 direct_url=excluded.direct_url, model_id=excluded.model_id,
                 status='collected', collected_at=datetime('now'), error=NULL
               WHERE COALESCE(dispatch_log.status, 'dispatched') <> 'dispatched'""",
            (file_page_url, post_url, title, site, filename, direct_url, model_id))
        conn.commit()

    def pending_collects(self, limit: int = 100) -> list[dict]:
        """dispatch 대기 중인 수집 항목 (collected 상태, 오래된 순)."""
        conn = self._connect()
        if conn is None:
            return []
        self._ensure_dispatch_log(conn)
        rows = conn.execute(
            """SELECT url, post_url, title, site, note, direct_url, status FROM dispatch_log
               WHERE status = 'collected'
               ORDER BY COALESCE(collected_at, dispatched_at) LIMIT ?""",
            (limit,)).fetchall()
        return [dict(zip(("url", "post_url", "title", "site", "note", "direct_url", "status"), r))
                for r in rows]

    def mark_dispatched(self, url: str, direct_url: Optional[str] = None) -> None:
        """dispatch 성공 갱신 - direct_url은 실제 전송된 링크로 갱신한다."""
        conn = self._connect()
        if conn is None:
            return
        self._ensure_dispatch_log(conn)
        conn.execute(
            """UPDATE dispatch_log SET status='dispatched',
               dispatched_at=datetime('now'),
               direct_url=COALESCE(?, direct_url) WHERE url = ?""",
            (direct_url, url))
        conn.commit()

    def mark_failed(self, url: str, error: str) -> None:
        conn = self._connect()
        if conn is None:
            return
        self._ensure_dispatch_log(conn)
        conn.execute(
            """UPDATE dispatch_log SET status='failed',
               attempted_at=datetime('now'), error=? WHERE url = ?""",
            (error, url))
        conn.commit()

    def record_dispatch(self, url: str, note: Optional[str] = None,
                        direct_url: Optional[str] = None,
                        model_name: Optional[str] = None) -> None:
        conn = self._connect()
        if conn is None:
            return
        self._ensure_dispatch_log(conn)
        model_id = None
        if model_name:
            model_id = self._resolve_model_id(model_name)
        conn.execute("INSERT OR REPLACE INTO dispatch_log (url, note, direct_url, model_id) VALUES (?, ?, ?, ?)",
                     (url, note, direct_url, model_id))
        conn.commit()

    def set_grade(self, slug: str, grade: str) -> None:
        """모델 등급(A~F) 수동 지정 - build 시 보존된다."""
        conn = self._connect()
        if conn is None:
            return
        conn.execute("UPDATE models SET grade = ? WHERE slug = ?", (grade, slug))
        conn.commit()

    def list_by_grade(self, grade: str) -> list[dict]:
        """해당 등급 모델 목록 (slug/캐노니컬/진입 URL) - sync 명령용."""
        conn = self._connect()
        if conn is None:
            return []
        result = []
        for mid, canonical, slug in conn.execute(
                "SELECT id, canonical_name, slug FROM models WHERE grade = ? "
                "AND is_aggregator = 0 ORDER BY canonical_name", (grade,)):
            entry = None
            for site_id, cnt, url in conn.execute(
                    "SELECT site_id, post_count, slug_url FROM model_names "
                    "WHERE model_id = ? AND slug_url IS NOT NULL", (mid,)):
                if url and (entry is None or cnt > entry[0]):
                    entry = (cnt, url)
            result.append({"slug": slug, "canonical": canonical,
                           "entry_url": entry[1] if entry else None})
        return result

    def canonicalize(self, name: str) -> Optional[str]:
        """변형 이름 → 캐노니컬 이름. 미매칭/DB 없음 → None."""
        conn = self._connect()
        if conn is None:
            return None
        model_id = self._resolve_model_id(name)
        if model_id is None:
            return None
        row = conn.execute(
            "SELECT canonical_name FROM models WHERE id = ?", (model_id,)).fetchone()
        return row[0] if row else None

    def lookup(self, query: str) -> Optional[dict]:
        """조회용 종합 정보: 캐노니컬/slug/사이트 카운트/misskon 태그 URL/heritage 보유."""
        conn = self._connect()
        if conn is None:
            return None
        model_id = self._resolve_model_id(query)
        if model_id is None:
            return None

        canonical, slug, grade = conn.execute(
            "SELECT canonical_name, COALESCE(slug, ''), COALESCE(grade, '') FROM models WHERE id = ?",
            (model_id,)).fetchone()

        snapshot = {"misskon": 0, "cosplaytele": 0}
        entry_urls = {}  # (site_id, count, url) - 진입 URL은 포스트 수 많은 사이트 것
        misskon_slug = None
        for site_id, cnt, slug_url in conn.execute(
                "SELECT site_id, post_count, slug_url FROM model_names WHERE model_id = ?",
                (model_id,)):
            if site_id == 1:
                snapshot["misskon"] += cnt
                misskon_slug = slug_url or misskon_slug
                if slug_url:
                    entry_urls[1] = (cnt, slug_url)
            elif site_id == 2:
                snapshot["cosplaytele"] += cnt
                if slug_url:
                    entry_urls[2] = (cnt, slug_url)
        # 진입 URL 도출: 포스트 수 많은 사이트 (동점이면 cosplaytele)
        entry_url = None
        if entry_urls:
            best_site = max(entry_urls, key=lambda k: (entry_urls[k][0], k == 2))
            entry_url = entry_urls[best_site][1]

        archive = {"albums": 0, "size_kb": 0, "region": None, "folders": []}
        for region, folder, albums, size_kb in conn.execute(
                "SELECT region, folder_name, album_count, size_kb FROM archive_artists WHERE model_id = ?",
                (model_id,)):
            archive["albums"] += albums
            archive["size_kb"] += size_kb
            archive["region"] = region if archive["region"] is None else f"{archive['region']},{region}"
            archive["folders"].append(folder)

        ct_url = entry_urls.get(2, (0, None))[1]
        return {
            "canonical": canonical,
            "slug": slug,
            "grade": grade,
            "entry_url": entry_url,
            "misskon_slug": misskon_slug,
            "cosplaytele_url": ct_url,
            "snapshot": snapshot,
            "archive": archive,
        }
