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
