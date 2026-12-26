# Heritage 아카이브 정리 모듈화 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** aria2 이후 구간(압축 해제·정리·이력)을 heritage `~/bin` 스크립트에서 vesper-X의 `heritage.py` 모듈로 이식하고, `vesper dispatch` 완료 후 자동 실행하게 한다.

**Architecture:** `src/vesper_x/heritage.py` 하나에 3층을 둔다 — Runner(ssh subprocess+재시도), 순수 로직(RULE 매칭·비번·파일명 decode, mock 불요), 오케스트레이션(`HeritageArchive.process`). 이력은 `cosplay.db`의 `heritage_files` 테이블이 단일 소스. ssh 실행은 기존 `cli._live_heritage_counts`와 동일한 subprocess 패턴이다.

**Tech Stack:** Python 3.14 (표준 library만), sqlite3, subprocess ssh, typer CLI, pytest (mock 기반)

**Spec:** `docs/superpowers/specs/2026-12-26-heritage-organizer-design.md`

## Global Constraints

- Python >= 3.12 표준 library 우선 (신규 의존성 없음 — pyinfra 기각)
- Test는 실 network 없이 mock (전 suite mock 기반 컨벤션)
- 완료 조건: `uv run pytest` 전체 통과 (AGENTS.md)
- ssh 목표는 `media@heritage` (config `[archive] host`), 원격 루트 `/mnt/data2/torrent/downloads/aria` (config `[archive] root` — `AppConfig.archive_root`에 이미 존재)
- 주석·docstring·커밋 메시지는 한국어, 문서 어조는 신사스러운 어조 (RULES.md 규약)
- 커밋 메시지는 `feat:`/`docs:`/`test:` prefix 관례

## Review Focus

- ssh 단절(tailscale `failed to look up local user`, exit 255)이 나면 재시도 3회 후 `HeritageSSHError` — 부분 실패가 전체 패스를 깨지 않고 다음 파일로 진행 (Task 3·4)
- `.aria2` 잔존 파일은 미완성 다운로드 — garbage가 아니라 skip (Task 4)
- 비번 대조 실패 rar(예: `Dongeuran - Jump Rope.part2.rar`)는 삭제하지 않고 failed로 이력만 남긴다 (Task 4)
- 대상 폴더가 이미 존재하면 병합(자식 이동), 덮어쓰기 금지 (Task 4)
- 미매칭 flat 파일은 제자리에 둔다 — ETC로 강제 이동하지 않는다 (Task 4)
- dispatch 대기 큐가 비어 조기 return하는 경로에서는 heritage가 돌지 않는다 (Task 5)
- 재실행 멱등: `heritage_files`에 done인 경로와 파일시스템상 없는 압축은 모두 skip (Task 2·4)

---

### Task 1: 순수 로직 — RULE 테이블·매칭·파일명 decode

**Files:**
- Create: `src/vesper_x/heritage.py`
- Test: `tests/test_heritage.py`

**Interfaces:**
- Produces:
  - `ARCHIVE_ROOT_DEFAULT = "/mnt/data2/torrent/downloads/aria"`
  - `PASSWORDS: list[str] = ["cosplaytele", "misskon.com", "mrcong.com"]`
  - `RULES: list[dict]` — `{"keywords": [...], "target_dir": str}`, target_dir은 archive_root 기준 상대경로 문자열 (예: `"KOR/Yeha (예하)"`, `"CHN/c/Cncmeng8 (白日梦)"`, `"ETC/Itchika Red-Beryl"`) — heritage `organize_models.py`의 RULES 8개를 그대로 이식하되 `DL_DIR /` 접두를 제거한 문자열로
  - `match_rule(name: str) -> str | None` — 소문자 부분문자열 매칭, 첫 히트 반환, 미매칭 None
  - `decode_archive_name(stem: str) -> str` — `urllib.parse.unquote` 후 `+`→space
  - `is_html_garbage(head: str) -> bool` — head 6바이트에 `<!` 또는 `<html` 포함

- [ ] **Step 1: 실패하는 테스트 작성** — `tests/test_heritage.py`

```python
from vesper_x.heritage import RULES, match_rule, decode_archive_name, is_html_garbage, PASSWORDS


def test_rules_targets_are_relative_posix_paths():
    assert any(r["target_dir"] == "KOR/Yeha (예하)" for r in RULES)
    assert any(r["target_dir"] == "ETC/Itchika Red-Beryl" for r in RULES)
    assert len(RULES) == 8


def test_match_rule_case_insensitive_substring():
    assert match_rule("Yeha First Night") == "KOR/Yeha (예하)"
    assert match_rule("CNCMENG8 vol.3") == "CHN/c/Cncmeng8 (白日梦)"
    assert match_rule("unknown thing") is None


def test_match_rule_precedence_is_first_hit():
    # 키워드가 겹치는 항목이 앞선 RULE가 이긴다 (organize_models.py와 동일 동작)
    assert match_rule("byoru bikini") == "SEA/Byoru (ビョル)"


def test_decode_archive_name():
    assert decode_archive_name("Pure+Media%20Vol.346") == "Pure Media Vol.346"


def test_is_html_garbage():
    assert is_html_garbage("<!DOCTYPE html>")
    assert is_html_garbage("<html><body>x")
    assert not is_html_garbage("Rar!\x1a\x07\x00")


def test_passwords_order():
    assert PASSWORDS == ["cosplaytele", "misskon.com", "mrcong.com"]
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_heritage.py -v` → FAIL (ImportError)
- [ ] **Step 3: 구현** — `heritage.py`에 상수 4개·함수 3개. RULES는 위 Interfaces의 상대경로 문자열 그대로. `match_rule`은 `name.lower()`로 합성 소문자 비교
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_heritage.py -v` → PASS
- [ ] **Step 5: 커밋** — `git add src/vesper_x/heritage.py tests/test_heritage.py && git commit -m "feat: heritage RULE 테이블과 순수 매칭 로직"`

---

### Task 2: 이력 — heritage_files 테이블

**Files:**
- Modify: `src/vesper_x/heritage.py`
- Test: `tests/test_heritage.py`

**Interfaces:**
- Consumes: `models_db.DEFAULT_DB_PATH`
- Produces: `HeritageHistory(db_path: Path | None = None)` 클래스
  - `record(path: str, kind: str, status: str, detail: str = "") -> None` — status: `moved`/`extracted`/`garbage`/`skipped`/`failed`, `ON CONFLICT(path) DO UPDATE`로 upsert, `processed_at = datetime('now')`
  - `is_done(path: str) -> bool` — status가 `moved`/`extracted`/`garbage`인 행 존재
  - `recent(limit: int = 10) -> list[dict]` — processed_at 내림차순, 키: path/kind/status/detail/processed_at

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from vesper_x.heritage import HeritageHistory


def test_history_record_and_is_done(tmp_path):
    h = HeritageHistory(tmp_path / "test.db")
    h.record("aria/misskon/x.rar", "archive", "extracted", "pw=cosplaytele")
    assert h.is_done("aria/misskon/x.rar")
    assert not h.is_done("aria/cosplaytele/y.rar")


def test_history_failed_is_not_done(tmp_path):
    h = HeritageHistory(tmp_path / "test.db")
    h.record("aria/cosplaytele/z.rar", "archive", "failed", "no pw match")
    assert not h.is_done("aria/cosplaytele/z.rar")


def test_history_upsert_and_recent(tmp_path):
    h = HeritageHistory(tmp_path / "test.db")
    h.record("aria/a.rar", "archive", "failed", "1st")
    h.record("aria/a.rar", "archive", "extracted", "2nd")
    h.record("aria/b.rar", "flat", "moved", "")
    rows = h.recent()
    assert len(rows) == 2
    assert rows[0]["path"] in ("aria/a.rar", "aria/b.rar")
    assert any(r["path"] == "aria/a.rar" and r["status"] == "extracted" for r in rows)
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_heritage.py -k history -v` → FAIL
- [ ] **Step 3: 구현** — `HeritageHistory`: 생성 시 `CREATE TABLE IF NOT EXISTS heritage_files (path TEXT PRIMARY KEY, kind TEXT, status TEXT, detail TEXT, processed_at TEXT DEFAULT (datetime('now')))`. upsert SQL은 `models_db.record_unavailable`의 `ON CONFLICT ... DO UPDATE` 관례를 따른다. DB 파일이 없어도 생성 가능해야 한다 (tmp_path 테스트)
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_heritage.py -v` → PASS
- [ ] **Step 5: 커밋** — `git add src/vesper_x/heritage.py tests/test_heritage.py && git commit -m "feat: heritage_files 이력 테이블"`

---

### Task 3: Runner — ssh 실행기

**Files:**
- Modify: `src/vesper_x/heritage.py`
- Test: `tests/test_heritage.py`

**Interfaces:**
- Produces:
  - `HeritageSSHError(Exception)`
  - `HeritageRunner(host: str = "media@heritage", timeout: int = 60, retries: int = 3)`
    - `run(remote_cmd: str) -> str` — `ssh -o ConnectTimeout=10 <host> <remote_cmd>` subprocess 실행, stdout 반환. exit code != 0이면 재시도(최대 retries회), 모두 실패하면 `HeritageSSHError`
    - `run_ok(remote_cmd: str) -> bool` — exit 0 여부만 (재시동 동일)

- [ ] **Step 1: 실패하는 테스트 작성** — subprocess mock (`monkeypatch`로 `subprocess.run` 교체)

```python
import subprocess
from vesper_x.heritage import HeritageRunner, HeritageSSHError


def _fake_run(results):
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        return results[len(calls) - 1]
    fake.calls = calls
    return fake


def test_runner_success(monkeypatch):
    r = HeritageRunner()
    monkeypatch.setattr(subprocess, "run",
                        _fake_run([subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")]))
    assert r.run("echo ok") == "ok"


def test_runner_retries_then_succeeds(monkeypatch):
    r = HeritageRunner(retries=3)
    monkeypatch.setattr(subprocess, "run",
                        _fake_run([
                            subprocess.CompletedProcess([], 255, stdout="", stderr="tailscale"),
                            subprocess.CompletedProcess([], 255, stdout="", stderr="tailscale"),
                            subprocess.CompletedProcess([], 0, stdout="ok", stderr=""),
                        ]))
    assert r.run("ls") == "ok"


def test_runner_exhausted_raises(monkeypatch):
    r = HeritageRunner(retries=2)
    monkeypatch.setattr(subprocess, "run",
                        _fake_run([subprocess.CompletedProcess([], 255, stdout="", stderr="")] * 2))
    try:
        r.run("ls")
        assert False
    except HeritageSSHError:
        pass
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_heritage.py -k runner -v` → FAIL
- [ ] **Step 3: 구현** — `subprocess.run(["ssh", "-o", "ConnectTimeout=10", host, remote_cmd], capture_output=True, text=True, timeout=timeout)`. `SubprocessError`/`TimeoutExpired`도 재시도 대상. stdout은 `.strip()` 후 반환하지 말고 그대로 반환하되 호출부가 split하게 둔다 (기존 `_live_heritage_counts` 패턴)
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_heritage.py -v` → PASS
- [ ] **Step 5: 커밋** — `git commit -am "feat: heritage ssh runner와 재시도"`

---

### Task 4: 오케스트레이션 — scan·plan·process

**Files:**
- Modify: `src/vesper_x/heritage.py`
- Test: `tests/test_heritage.py`

**Interfaces:**
- Consumes: Task 1의 `RULES`/`match_rule`/`decode_archive_name`/`is_html_garbage`/`PASSWORDS`, Task 2의 `HeritageHistory`, Task 3의 `HeritageRunner`
- Produces:
  - `HeritageArchive(runner: HeritageRunner, history: HeritageHistory, root: str = ARCHIVE_ROOT_DEFAULT)`
    - `scan() -> dict` — Runner로 `find` 출력 파싱. 반환: `{"archives": [(site, name)], "flat": [(site, name)], "incomplete": [name]}` — site는 `misskon`/`cosplaytele`/`root`, flat은 `.rar`/`.zip`/`.7z`/`.aria2` 제외한 파일 (webp/jpg/png/gif)
    - `plan_archive(site: str, name: str) -> dict` — 판단만: `{"op": "extract"|"garbage"|"skip"|"failed_plan", ...}` (`.aria2` 잔존→skip, history.is_done→skip, HTML magic→garbage)
    - `plan_flat(name: str) -> dict | None` — `match_rule` 히트 시 `{"op": "flat_move", "dest": "<rel>"}`, 미매칭 None
    - `process(dry_run: bool = False) -> dict` — scan → 각 항목 plan → 실행(dry_run이면 출력만) → history 기록. 반환: `{"dry_run": bool, "moved": n, "extracted": n, "garbage": n, "skipped": n, "failed": n, "plan": [...]}`. 항목 단위 예외는 caught되어 failed로 카운트되고 패스 지속
  - 실행 원자 작업은 Runner 명령 문자열로 구성: 비번 대조 `7zz t -p<pw> -- <path>`, 해제 `7zz x -p<pw> -y -o<tmp> -- <path>`, 이동 `mv`, 삭제 `rm`, `chown -R media:media`
  - 해제 후 내부 폴더 1개면 그 이름, 여러 개면 `decode_archive_name(stem)`으로 폴더명 결정 (organize_models.py 동일)

  - 대상 존재 시 병합: `for sub in <src>/*; do [ -e dest/$(basename) ] || mv ...; done`

- [ ] **Step 1: 실패하는 테스트 작성** — Runner·History를 fake로 교체 (scan 출력 fixture)

```python
from vesper_x.heritage import HeritageArchive


class FakeRunner:
    def __init__(self, outputs):
        self.outputs = outputs  # 명령 부분문자열 → stdout
        self.commands = []

    def run(self, cmd):
        self.commands.append(cmd)
        for key, out in self.outputs.items():
            if key in cmd:
                return out
        return ""

    def run_ok(self, cmd):
        self.commands.append(cmd)
        return any(key in cmd for key in self.outputs)


SCAN_OUT = (
    "cosplaytele|MS - Keqing.rar\n"
    "cosplaytele|Clockwork-Girl-Collection-1_result-scaled.webp\n"
    "misskon|Pure Media Vol.9.rar\n"
)
INCOMPLETE_OUT = "pending.rar\n"


def test_process_extracts_and_moves(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({
        "find": SCAN_OUT,
        "ls pending.rar.aria2": INCOMPLETE_OUT,   # 미완성 마커 조회
        "7zz t": "",                              # 첫 비번(cosplaytele) 성공
        "7zz x": "",
        "mv": "", "rm": "", "chown": "",
        "ls -A": "Album Folder\n",                # 해제 결과 내부 폴더 1개
    })
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["extracted"] >= 1
    assert any(r["kind"] == "archive" for r in history.recent())
```

테스트 세분: ① extract+move+history 기록, ② `.aria2` 잔존 → skip, ③ HTML garbage → 삭제+record, ④ dry_run이면 Runner에 쓰기 명령(mv/rm/7zz x)이 하나도 가지 않음, ⑤ 미매칭 flat → None (제자리), ⑥ 매칭 flat → flat_move 계획, ⑦ 비번 전부 failure → failed 카운트+파일 보존, ⑧ 항목 예외가 패스를 깨지 않음(다음 항목 진행), ⑨ ETC 안 어긋난 폴더의 RULE 재배치(cleanup_etc). 각 테스트는 위 fake 구조 재사용.

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_heritage.py -k "plan or process" -v` → FAIL
- [ ] **Step 3: 구현** — scan은 `find <root>/cosplaytele <root>/misskon -maxdepth 1 -type f` 출력 파싱(이름에 `|` 구분자 prepend는 Runner 명령에서 `printf`로 구성하거나 파일명만 받고 site는 디렉토리별로 2회 호출 — 구현자가 선택, 테스트는 파싱 결과만 pins). process는 plan 실행 전 `history.is_done`으로 필터링
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_heritage.py -v` → PASS
- [ ] **Step 5: 커밋** — `git commit -am "feat: heritage scan/plan/process 오케스트레이션"`

---

### Task 5: CLI — heritage 커맨드 + dispatch 자동 트리거

**Files:**
- Modify: `src/vesper_x/cli.py` (dispatch 커맨드 917~969행, app 등록부)
- Test: `tests/test_cli.py` 또는 신규 `tests/test_heritage_cli.py`

**Interfaces:**
- Consumes: `HeritageArchive`, `HeritageRunner`, `HeritageHistory`, `load_config()`의 `archive_host`/`archive_root`
- Produces:
  - `heritage` typer 서브앱 (`app.add_typer(heritage_app, name="heritage")`):
    - `heritage status` — scan 기반 적체 rar 수(사이트별)·flat 수 + `history.recent()` 요약 출력. read-only
    - `heritage process [--dry-run]` — `HeritageArchive.process(dry_run)` 호출, report 요약 출력
  - `dispatch --no-heritage` 플래그 — 기본은 완료 후 `heritage process` 1패스 자동 실행 (cli.py 969행 "완료: dispatch" 출력 직후). 큐가 비어 조기 return하는 경로(927행)는 트리거 없음

- [ ] **Step 1: 실패하는 테스트 작성** — `typer.testing.CliRunner`로 `heritage --help`, `dispatch --help`에 플래그 존재 확인 + HeritageArchive mock으로 process 호출 확인

```python
def test_dispatch_has_no_heritage_flag():
    from vesper_x.cli import app
    result = CliRunner().invoke(app, ["dispatch", "--help"])
    assert "--no-heritage" in result.output


def test_heritage_command_registered():
    from vesper_x.cli import app
    result = CliRunner().invoke(app, ["heritage", "--help"])
    assert "status" in result.output and "process" in result.output
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_heritage_cli.py -v` → FAIL
- [ ] **Step 3: 구현** — cli.py에 `heritage_app = typer.Typer()` + 두 커맨드 + dispatch 끝부분에 트리거. 생성자 배선은 `HeritageArchive(HeritageRunner(config.archive_host), HeritageHistory(), config.archive_root)`
- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_heritage_cli.py -v` → PASS, 이어서 `uv run pytest -q` 전체
- [ ] **Step 5: 커밋** — `git commit -am "feat: vesper heritage 커맨드와 dispatch 후 자동 정리"`

---

### Task 6: 은퇴 + 문서

**Files:**
- Modify: `.ai/RULES.md` (Gotchas의 heritage 정리 loop 항목 교체)
- Modify: `docs/okf/explanation/pipeline.md` (60행 `EX[extract_organize.sh]` 노드 → `EX[heritage.py - vesper 모듈]`)
- Modify: heritage 원격 — `~/bin` loop 2개 stop, 스크립트 4개 `.bak` 관례 백업 (ssh 수동 작업)

**Interfaces:**
- Consumes: Task 5 완료 (process가 실동작해야 loop를 끌 수 있다)

- [ ] **Step 1: 원격 loop stop** — `ssh media@heritage "pkill -f extract_loop.sh; pkill -f auto_organize_loop.sh"` 후 `ps aux | grep loop` 공백 확인
- [ ] **Step 2: 원격 스크립트 백업** — `ssh media@heritage "cd ~/bin && for f in extract_loop.sh extract_organize.sh auto_organize_loop.sh organize_models.py; do cp $f $f.bak-20261226; done"`
- [ ] **Step 3: RULES.md 갱신** — "정리 파이프라인은 heritage의 수동 loop 2개" 항목을 "정리 파이프라인은 vesper-X `heritage.py`(dispatch 후 자동 + `vesper heritage process` 수동)"로 교체. ssh 접속법은 유지
- [ ] **Step 4: pipeline.md 갱신** — EX 노드와 화살표 라벨을 vesper 모듈 기준으로 갱신
- [ ] **Step 5: 실동작 검증** — `uv run vesper heritage status` → 적체 rar 130건 보고, `uv run vesper heritage process --dry-run` → 계획 출력, 승인 후 `uv run vesper heritage process` 실행 → `vesper heritage status` 재조회로 적체 감소 확인
- [ ] **Step 6: 커밋** — `git commit -am "docs: heritage 정리 파이프라인을 vesper 모듈로 이동"` + push

---

## Self-Review 기록

1. **Spec coverage**: RULE 이식(Task 1) · 이력 테이블(Task 2) · Runner+재시도(Task 3) · scan/plan/process+flat 처리+cleanup_etc(Task 4) · CLI+dispatch 트리거(Task 5) · 은퇴+문서(Task 6) — spec 완료 기준 7개항 전부 태스크에 대응
2. **Step scan**: 각 step은 단일 행동+검증 커맨드. Task 4 Step 3의 scan 파싱 방식 2택은 구현자 선택으로 명시 (테스트가 결과만 pins)
3. **Type consistency**: `HeritageHistory.record(path, kind, status, detail)` 시그니처가 Task 2 정의와 Task 4 사용 일치. `HeritageRunner.run` 반환은 raw stdout (Task 3 정의 = Task 4 파싱 가정)
4. **Review Focus**: 7개 failure mode 각각 Task 3·4·5 테스트에 pin됨 (재시도=Task 3, .aria2/garbage/pw-fail/merge/flat미매칭/멱등=Task 4, 빈큐=Task 5)
5. **Proportion**: spec ~70행, plan ~200행 — codeblock은 테스트와 상수 위주로 과도하지 않음