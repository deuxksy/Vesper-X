from vesper_x.heritage import (RULES, match_rule, decode_archive_name,
                               is_html_garbage, PASSWORDS, HeritageHistory,
                               HeritageRunner, HeritageSSHError)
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
