"""Heritage 아카이브 정리 모듈 — aria2 이후 구간(압축 해제·정리·이력)의 소유자.

heritage ~/bin의 extract_loop/organize_models 스크립트를 이식한 것이다.
3층 구조: Runner(ssh subprocess+재시도) / 순수 로직(RULE 매칭·비번·decode)
/ 오케스트레이션(HeritageArchive.process). 이력은 cosplay.db heritage_files.
"""
import shlex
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


class HeritageSSHError(Exception):
    """ssh 재시도를 모두 소진했을 때."""


class HeritageRunner:
    """ssh 실행기 — cli._live_heritage_counts와 동일한 subprocess 패턴.

    tailscale 단절(exit 255)에 대비해 retries회 재시도한다.
    """

    def __init__(self, host: str = "media@heritage", timeout: int = 60, retries: int = 3):
        self.host = host
        self.timeout = timeout
        self.retries = retries

    def run(self, remote_cmd: str) -> str:
        result = self._run(remote_cmd)
        if result.returncode != 0:
            raise HeritageSSHError(
                f"ssh exit {result.returncode}: {remote_cmd[:80]} — {result.stderr.strip()[:120]}")
        return result.stdout.strip()

    def run_ok(self, remote_cmd: str) -> bool:
        try:
            self._run(remote_cmd)
        except HeritageSSHError:
            return False
        return True

    def _run(self, remote_cmd: str) -> subprocess.CompletedProcess:
        last: Optional[subprocess.CompletedProcess] = None
        for _ in range(self.retries):
            try:
                result = subprocess.run(
                    ["ssh", "-o", "ConnectTimeout=10", self.host, remote_cmd],
                    capture_output=True, text=True, timeout=self.timeout)
                if result.returncode == 0:
                    return result
                last = result
            except (subprocess.SubprocessError, OSError):
                last = None  # 재시도 루프가 소진되면 아래에서 raise
        if last is not None:
            raise HeritageSSHError(
                f"ssh exit {last.returncode} ({self.retries}회 시도): {remote_cmd[:80]}")
        raise HeritageSSHError(f"ssh 실행 실패 ({self.retries}회 시도): {remote_cmd[:80]}")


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


class HeritageArchive:
    """scan → plan → 실행 → 이력. heritage organize_models.py의 소유자.

    실행 원자 작업은 모두 Runner 명령 문자열로 구성된다. 항목 단위 예외는
    failed로 카운트되고 패스가 지속된다 — 한 파일의 사고가 전체를 막지 않는다.
    """

    ARCHIVE_EXTS = (".rar", ".zip", ".7z")
    SITES = ("cosplaytele", "misskon", "root")

    def __init__(self, runner: HeritageRunner, history: HeritageHistory,
                 root: str = ARCHIVE_ROOT_DEFAULT):
        self.runner = runner
        self.history = history
        self.root = root

    # -- scan ---------------------------------------------------------------

    def _site_dir(self, site: str) -> str:
        return self.root if site == "root" else f"{self.root}/{site}"

    @staticmethod
    def _rel(site: str, name: str) -> str:
        return f"{site}/{name}"

    def scan(self) -> dict:
        """사이트별 최상위 파일을 아카이브/flat/미완성으로 분류한다."""
        result: dict = {"archives": [], "flat": [], "incomplete": []}
        parts = [
            f"[ -d {shlex.quote(self._site_dir(s))} ] && "
            f"find {shlex.quote(self._site_dir(s))} -maxdepth 1 -type f "
            f"! -name '.*' -printf '{s}|%f\\n'"
            for s in self.SITES]
        out = self.runner.run("; ".join(parts))
        for line in out.splitlines():
            line = line.strip()
            if "|" not in line:
                continue
            site, name = line.split("|", 1)
            if name.endswith(".aria2"):
                result["incomplete"].append((site, name[:-len(".aria2")]))
            elif name.lower().endswith(self.ARCHIVE_EXTS):
                result["archives"].append((site, name))
            else:
                result["flat"].append((site, name))
        return result

    # -- plan ---------------------------------------------------------------

    def plan_archive(self, site: str, name: str) -> dict:
        """아카이브 1건의 작업 판단 — 실행은 하지 않는다."""
        rel = self._rel(site, name)
        path = f"{self._site_dir(site)}/{name}"
        if self.history.is_done(rel):
            return {"op": "skip", "why": "done", "path": rel}
        out = self.runner.run(f"[ -e {shlex.quote(path + '.aria2')} ] && echo Y; true")
        if "Y" in out:
            return {"op": "skip", "why": "incomplete", "path": rel}
        head = self.runner.run(f"head -c 6 {shlex.quote(path)}")
        if is_html_garbage(head):
            return {"op": "garbage", "path": path, "rel": rel}
        return {"op": "extract", "path": path, "rel": rel, "site": site, "name": name}

    def plan_flat(self, name: str) -> Optional[dict]:
        """flat 파일 판단 — RULE 히트 시 이동 계획, 미매칭은 None(제자리)."""
        dest = match_rule(name)
        return None if dest is None else {"op": "flat_move", "dest": dest}

    # -- process ------------------------------------------------------------

    def process(self, dry_run: bool = False) -> dict:
        report: dict = {"dry_run": dry_run, "moved": 0, "extracted": 0,
                        "garbage": 0, "skipped": 0, "failed": 0, "plan": []}
        self._cleanup_etc(report)
        scan = self.scan()
        for site, name in scan["incomplete"]:
            rel = self._rel(site, name)
            report["plan"].append({"op": "skip", "path": rel, "why": "incomplete"})
            report["skipped"] += 1
            if not dry_run:
                self.history.record(rel, "archive", "skipped", "aria2 incomplete")
        for site, name in scan["flat"]:
            p = self.plan_flat(name)
            if p is None:
                continue                       # 미매칭 flat은 제자리에 둔다
            report["plan"].append({**p, "path": self._rel(site, name)})
            if dry_run:
                continue
            try:
                src = shlex.quote(f"{self._site_dir(site)}/{name}")
                dest_dir = shlex.quote(f"{self.root}/{p['dest']}")
                self.runner.run(f"mv {src} {dest_dir}/")
                self.runner.run(f"chown -R media:media {dest_dir}")
                self.history.record(self._rel(site, name), "flat", "moved", p["dest"])
                report["moved"] += 1
            except Exception:
                self.history.record(self._rel(site, name), "flat", "failed", "move error")
                report["failed"] += 1
        for site, name in scan["archives"]:
            rel = self._rel(site, name)
            try:
                p = self.plan_archive(site, name)
            except Exception:
                report["failed"] += 1
                report["plan"].append({"op": "failed", "path": rel})
                continue
            report["plan"].append(p)
            if p["op"] == "skip":
                report["skipped"] += 1
                continue
            if dry_run:
                continue
            try:
                if p["op"] == "garbage":
                    self.runner.run(f"rm {shlex.quote(p['path'])}")
                    self.history.record(rel, "archive", "garbage", "html magic")
                    report["garbage"] += 1
                else:
                    self._extract(p, report)
            except Exception:
                self.history.record(rel, "archive", "failed", "process error")
                report["failed"] += 1
        return report

    def _extract(self, p: dict, report: dict) -> None:
        """비번 대조 → 해제 → RULE 배치 → chown → rar 삭제."""
        path, rel, name = p["path"], p["rel"], p["name"]
        stem = Path(name).stem
        tmp = f"{self.root}/.extract_{stem}"
        matched = None
        for pw in PASSWORDS:
            if self.runner.run_ok(f"~/bin/7zz t -p{pw} -- {shlex.quote(path)}"):
                matched = pw
                break
        if matched is None:
            self.history.record(rel, "archive", "failed", "no pw match")
            report["failed"] += 1
            return
        if not self.runner.run_ok(
                f"~/bin/7zz x -p{matched} -y -o{shlex.quote(tmp)} -- {shlex.quote(path)}"):
            self.runner.run(f"rm -rf {shlex.quote(tmp)}")
            self.history.record(rel, "archive", "failed", "extract failed")
            report["failed"] += 1
            return
        out = self.runner.run(f"ls -A -p {shlex.quote(tmp)}")
        entries = [e.strip() for e in out.splitlines() if e.strip()]
        if not entries:
            self.runner.run(f"rm -rf {shlex.quote(tmp)}")
            self.history.record(rel, "archive", "failed", "empty extract")
            report["failed"] += 1
            return
        inner_dirs = [e.rstrip("/") for e in entries if e.endswith("/")]
        if len(inner_dirs) == 1:
            folder = inner_dirs[0]
            source = f"{tmp}/{folder}"
        else:
            folder = decode_archive_name(stem)
            source = tmp
        cleanup_tmp = f"rm -rf {shlex.quote(tmp)}"
        dest_parent = match_rule(f"{folder} {stem}") or "ETC"
        dest = f"{self.root}/{dest_parent}/{folder}"
        self.runner.run(f"mkdir -p {shlex.quote(f'{self.root}/{dest_parent}')}")
        if "Y" in self.runner.run(f"test -e {shlex.quote(dest)} && echo Y; true"):
            self.runner.run(self._merge_cmd(source, dest, cleanup_tmp))
        else:
            self.runner.run(f"mv {shlex.quote(source)} {shlex.quote(dest)}")
            self.runner.run(cleanup_tmp)
        self.runner.run(f"chown -R media:media {shlex.quote(dest)}")
        self.runner.run(f"rm {shlex.quote(path)}")
        self.history.record(rel, "archive", "extracted", f"pw={matched} -> {dest_parent}/{folder}")
        report["extracted"] += 1

    @staticmethod
    def _merge_cmd(source: str, dest: str, cleanup_tmp: str) -> str:
        """대상 폴더 존재 시 병합 — 이미 있는 자식은 덮어쓰지 않는다."""
        return (f"for sub in {shlex.quote(source)}/*; do "
                f"d={shlex.quote(dest)}/$(basename \"$sub\"); "
                f"[ -e \"$d\" ] || mv \"$sub\" \"$d\"; done; {cleanup_tmp or 'true'}")

    def _cleanup_etc(self, report: dict) -> None:
        """ETC 안의 어긋난 폴더를 RULE destination으로 재배치한다."""
        etc = f"{self.root}/ETC"
        out = self.runner.run(
            f"[ -d {shlex.quote(etc)} ] && "
            f"find {shlex.quote(etc)} -maxdepth 1 -mindepth 1 -type d -printf '%f\\n'")
        for folder in (line.strip() for line in out.splitlines()):
            if not folder:
                continue
            dest_parent = match_rule(folder)
            if dest_parent is None or f"ETC/{folder}" == dest_parent:
                continue                       # 제자리에 이미 맞는 폴더는 건드리지 않는다
            dest = f"{self.root}/{dest_parent}/{folder}"
            report["plan"].append({"op": "etc_move", "name": folder, "dest": dest_parent})
            if report["dry_run"]:
                continue
            try:
                self.runner.run(f"mkdir -p {shlex.quote(f'{self.root}/{dest_parent}')}")
                if "Y" in self.runner.run(f"test -e {shlex.quote(dest)} && echo Y; true"):
                    self.runner.run(self._merge_cmd(
                        f"{etc}/{folder}", dest, f"rm -rf {shlex.quote(etc + '/' + folder)}"))
                else:
                    self.runner.run(f"mv {shlex.quote(etc + '/' + folder)} {shlex.quote(dest)}")
                self.runner.run(f"chown -R media:media {shlex.quote(dest)}")
                self.history.record(f"ETC/{folder}", "folder", "moved", dest_parent)
                report["moved"] += 1
            except Exception:
                self.history.record(f"ETC/{folder}", "folder", "failed", "move error")
                report["failed"] += 1