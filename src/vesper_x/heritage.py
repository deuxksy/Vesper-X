"""Heritage 아카이브 정리 모듈 — aria2 이후 구간(압축 해제·정리·이력)의 소유자.

heritage ~/bin의 extract_loop/organize_models 스크립트를 이식한 것이다.
3층 구조: Runner(ssh subprocess+재시도) / 순수 로직(RULE 매칭·비번·decode)
/ 오케스트레이션(HeritageArchive.process). 이력은 cosplay.db heritage_files.
"""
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