from vesper_x.heritage import (RULES, match_rule, decode_archive_name,
                               is_html_garbage, PASSWORDS, HeritageHistory,
                               HeritageRunner, HeritageSSHError,
                               HeritageArchive)
import subprocess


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


class FakeRunner:
    """outputs: 명령 부분문자열 → stdout. fail_keys에 히트하는 명령은 run_ok이 False."""

    def __init__(self, outputs, fail_keys=()):
        self.outputs = outputs
        self.fail_keys = tuple(fail_keys)
        self.commands = []

    def run(self, cmd):
        self.commands.append(cmd)
        for key, out in self.outputs.items():
            if key in cmd:
                return out
        return ""

    def run_ok(self, cmd):
        self.commands.append(cmd)
        if any(k in cmd for k in self.fail_keys):
            return False
        return any(key in cmd for key in self.outputs)


# scan()의 파싱 결과만 pins — 라인 형식은 "site|name"
SCAN_OUT = (
    "cosplaytele|MS - Keqing.rar\n"
    "cosplaytele|Clockwork-Girl-Collection-1_result-scaled.webp\n"
    "misskon|Pure Media Vol.9.rar\n"
)
EXTRACT_OK = {
    "maxdepth 1 -type f": SCAN_OUT,
    "[ -e": "",              # .aria2 마커 없음
    "test -e": "",           # 대상 폴더 없음 → 이동
    "head -c": "Rar!\x1a\x07\x00",
    "7zz t": "", "7zz x": "",
    "ls -A": "Album Folder/\n",   # 해제 결과 내부 폴더 1개
    "mv": "", "rm": "", "chown": "",
}


def test_process_extracts_and_moves(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner(dict(EXTRACT_OK))
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["extracted"] == 2
    assert report["dry_run"] is False
    recs = [r for r in history.recent(20) if r["kind"] == "archive"]
    assert len(recs) == 2 and all(r["status"] == "extracted" for r in recs)
    # 성공한 아카이브는 삭제된다
    assert any("rm" in c and "Keqing" in c for c in runner.commands)
    # 내부 폴더 판정은 ls -A -p (GNU ls -A는 슬래시를 붙이지 않는다)
    assert any("ls -A -p" in c for c in runner.commands)
    # find는 디렉토리 부재 시 exit 1 — [ -d ] 가드가 명령 안에 있어야 한다
    assert any("[ -d" in c for c in runner.commands if "maxdepth 1 -type f" in c)
    # 원본 이식 충실도: 이동 전 대상 부모 mkdir
    assert any(c.startswith("mkdir -p") for c in runner.commands)


def test_process_merges_into_existing_dest(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({**EXTRACT_OK,
                         "maxdepth 1 -type f": "misskon|Pure Media Vol.9.rar\n",
                         "test -e": "Y\n"})          # 대상 존재 → 병합 경로
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["extracted"] == 1
    # 병합 명령: 자식 단위 존재 확인(덮어쓰기 금지) + tmp 잔여 삭제
    assert any("basename" in c and "rm -rf" in c for c in runner.commands)


def test_process_rerun_is_idempotent(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner(dict(EXTRACT_OK))
    arch = HeritageArchive(runner, history)
    first = arch.process()
    runner.commands.clear()
    second = arch.process()
    assert first["extracted"] == 2
    assert second["extracted"] == 0 and second["skipped"] == 2   # is_done skip
    assert not any("7zz" in c for c in runner.commands)          # 재실행은 원망을 타지 않는다


def test_process_incomplete_aria2_skipped(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({**EXTRACT_OK,
                         "maxdepth 1 -type f": "misskon|pending.rar.aria2\nmisskon|Pure Media Vol.9.rar\n"})
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["skipped"] == 1
    assert any(r["path"] == "misskon/pending.rar" and r["status"] == "skipped"
               for r in history.recent())
    assert not history.is_done("misskon/pending.rar")   # 다운로드 완료 후 재검사 가능해야 한다


def test_process_html_garbage_removed(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({**EXTRACT_OK,
                          "maxdepth 1 -type f": "cosplaytele|expired.rar\n",
                          "head -c": "<!DOCTYPE html>"})
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["garbage"] == 1
    assert any("rm" in c and "expired" in c for c in runner.commands)
    assert any(r["status"] == "garbage" for r in history.recent())


def test_process_dry_run_no_writes(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({**EXTRACT_OK,
                         "maxdepth 1 -type f": "misskon|Pure Media Vol.9.rar\n"})
    arch = HeritageArchive(runner, history)
    report = arch.process(dry_run=True)
    assert report["dry_run"] is True and report["extracted"] == 0
    assert any(p["op"] == "extract" for p in report["plan"])
    assert not any("7zz" in c or "chown" in c for c in runner.commands)
    assert not any("mv" in c or "rm " in c for c in runner.commands)
    # 존재 확인 명령은 파일이 없어도 exit 0이어야 한다 (Runner가 non-zero를 예외로 변환)
    assert all(c.rstrip().endswith("true") for c in runner.commands
               if "[ -e" in c or "test -e" in c)


def test_plan_flat(tmp_path):
    arch = HeritageArchive(FakeRunner({}), HeritageHistory(tmp_path / "f.db"))
    assert arch.plan_flat("Clockwork-Girl-Collection.webp") is None      # 미매칭 → 제자리
    assert arch.plan_flat("Yeha Collection 1.webp") == {"op": "flat_move", "dest": "KOR/Yeha (예하)"}


def test_process_moves_matched_flat(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({**EXTRACT_OK,
                         "maxdepth 1 -type f": "cosplaytele|Yeha Collection.webp\n"})
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["moved"] == 1
    assert any("mv" in c and "Yeha Collection.webp" in c for c in runner.commands)
    assert any(r["kind"] == "flat" and r["status"] == "moved" for r in history.recent())


def test_process_password_failure_keeps_file(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner(dict(EXTRACT_OK), fail_keys=("7zz t",))
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["failed"] == 2          # 두 아카이브 모두 비번 실패
    assert not any("rm" in c for c in runner.commands)   # 파일 보존
    assert all(r["status"] == "failed" for r in history.recent(20) if r["kind"] == "archive")


def test_process_item_exception_does_not_break_pass(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")

    class BoomRunner(FakeRunner):
        def run(self, cmd):
            if "bad" in cmd:
                raise RuntimeError("boom")
            return super().run(cmd)

    runner = BoomRunner({**EXTRACT_OK,
                         "maxdepth 1 -type f": "cosplaytele|bad file.rar\ncosplaytele|MS - Keqing.rar\n"})
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["failed"] == 1 and report["extracted"] == 1


def test_process_cleanup_etc(tmp_path):
    history = HeritageHistory(tmp_path / "h.db")
    runner = FakeRunner({
        "maxdepth 1 -type f": "",                       # 루트 스캔: 없음
        "-mindepth 1 -type d": "Cncmeng8 vol 2\n",     # ETC 안 어긋난 폴더
        "test -e": "",
        "mv": "", "chown": "",
    })
    arch = HeritageArchive(runner, history)
    report = arch.process()
    assert report["moved"] >= 1
    assert any("mv" in c and "Cncmeng8 vol 2" in c for c in runner.commands)
    assert any(r["kind"] == "folder" and r["status"] == "moved" for r in history.recent())


def test_process_cleanup_etc_already_in_place(tmp_path):
    # RULE 대상이 ETC 자체인 폴더(Itchika Red-Beryl 등)는 제자리 — 자기 밑으로 재배치하지 않는다
    runner = FakeRunner({
        "maxdepth 1 -type f": "",
        "-mindepth 1 -type d": "Itchika Red-Beryl\nWanco chan\n",
        "test -e": "", "mv": "", "chown": "",
    })
    report = HeritageArchive(runner, HeritageHistory(tmp_path / "h.db")).process()
    assert report["moved"] == 0
    assert not any("mv" in c for c in runner.commands)


def test_cleanup_etc_merge_removes_source(tmp_path):
    # 병합 후 원본 폴더는 지워야 한다 — 안 지우면 매 패스 재병합·재기록된다 (원본 rmtree 대응)
    runner = FakeRunner({
        "maxdepth 1 -type f": "",
        "-mindepth 1 -type d": "Cncmeng8 vol 2\n",
        "test -e": "Y\n", "mv": "", "chown": "",
    })
    report = HeritageArchive(runner, HeritageHistory(tmp_path / "h.db")).process()
    assert report["moved"] == 1
    assert any("basename" in c and "rm -rf" in c for c in runner.commands)
