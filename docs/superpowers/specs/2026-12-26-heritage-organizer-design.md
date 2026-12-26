# aria2 이후 작업의 모듈화 — Heritage 아카이브 정리

## 목표와 선택

파이프라인의 aria2 이전(크롤 → 파싱 → 우회 → resolve → dispatch)은 이미 `extractors/`, `dispatchers/`, `fetchers.py`로 모듈화 완료다. **aria2 이후** — 파일이 heritage에 도착한 뒤의 압축 해제·정리·이력 — 만 heritage `~/bin` 스크립트가 소유하고 있다. 이 구간의 모듈화가 목표다.

heritage 쪽 파일 처리 지식 — 압축 비번, 키워드 RULE, 계층 이동 — 이 세 곳에 쪼개져 있다: vesper-X cli의 읽기 전용 ssh 호출, heritage `~/bin`의 nohup loop 2개(`extract_loop.sh`→`extract_organize.sh`, `auto_organize_loop.sh`→`organize_models.py`), RULES.md의 문서 언급. loop는 수동 기동이라 꺼지면 적체가 쌓이고 아무도 알아채지 못한다 (2026-12-26 실측: rar 130건 적체, flat 파일 102건 방치).

정리 로직 전체를 vesper-X의 heritage 모듈로 이식한다. 실행만 ssh로 보내고, 판단과 이력은 vesper-X가 소유한다. heritage 스크립트는 은퇴 대상이다. pyinfra는 검토했으나 기각했다 — ssh 표면적이 `ls`/`7zz`/`mv`/`rm` 몇 개에 없고, 핵심 가치는 도메인 로직이며, 기존 subprocess ssh 패턴(`cli._live_heritage_counts`)과 일관해야 하기 때문이다.

## 현재 heritage 스크립트가 하는 일 (이식 대상)

`organize_models.py`가 실질 전부이고, `extract_organize.sh`는 그 부분집합이다 (사이트별 비번 분기 해제 후 폴더를 `aria/` 루트로 이동 — RULE 계층으로 가지 않는다). 두 loop가 같은 rar를 두고 경쟁하는 구조라, 모듈은 하나로 통합한다.

- 비번 후보: `["cosplaytele", "misskon.com", "mrcong.com"]` — `7zz t -p<pw>` 대조로 선택
- 스캔: `aria/cosplaytele/`, `aria/misskon/`, `aria/` 루트의 `*.rar`·`*.zip`·`*.7z` (숨김 제외)
- `.aria2` 잔존 파일(미완성 다운로드)은 skip
- 해제: temp 디렉토리에 해제 → 내부 폴더가 하나면 그 이름 채택, 여러 개면 압축 파일명의 decode(`urllib.parse.unquote`, `+`→space)로 폴더명 생성
- 이동: 폴더명+압축파일명 합성 소문자로 RULE 키워드 매칭 → `[권역]/[이니셜]/[아티스트 (원문)]` 계층, 미매칭은 `ETC`. 대상 존재 시 병합(자식 이동). 성공 시 압축 삭제, `chown -R media:media`
- `cleanup_etc`: ETC 안의 어긋난 폴더를 RULE 재매칭으로 재배치
- 비압축 HTML(만료 URL 응답)은 삭제 후 `_garbage.log` 기록

## vesper-X 모듈 설계

파이프라인 다이어그램의 `EX[extract_organize.sh]` 노드(aria2 이후 구간)가 vesper-X 코드 안으로 들어오는 것이다: `… → Dispatcher(aria2) → [heritage.py: extract → organize → 이력]`.

### `src/vesper_x/heritage.py`

`HeritageArchive` 클래스 하나. 3층으로 나눈다:

1. **Runner** — `ssh media@heritage "<cmd>"` subprocess 실행. 호스트는 config `[archive] host`에서 읽는다 (기본 `media@heritage`). tailscale 단절(`failed to look up local user`, exit 255)에 대비해 재시도(3회, 백오프). 출력 파싱 헬퍼 포함
2. **순수 로직** — ssh 없이 테스트 가능한 함수들: 비번 대조 순서, RULE 키워드 매칭(소문자 부분문자열), 목표 경로 계산(`[권역]/[이니셜]/[아티스트]`, 미매칭 `ETC`), flat 파일 판정. RULE 테이블은 `organize_models.py`에서 그대로 이식하되 상수로 모듈에 둔다
3. **오케스트레이션** — `process(dry_run)`: 스캔 → 각 파일에 대해 작업 계획(extract/move/skip/garbage/flat-move) 수립 → dry_run이면 계획 출력만, 아니면 Runner로 실행 → 이력 기록

flat 파일(사이트 디렉토리에 떨어진 개별 webp/jpg)은 기존 스크립트가 처리하지 못하던 공백이다: 파일명으로 RULE 매칭 성공 시 아티스트 디렉토리로 이동하고, 미매칭은 제자리에 둔다. 그룹화는 하지 않는다 (파일 1건 = 포스트 1건의 매핑 정보가 없으므로).

### 이력 — `cosplay.db`의 `heritage_files` 테이블

`(path PRIMARY KEY, kind, status, detail, processed_at)`. status: `moved`/`extracted`/`garbage`/`skipped`/`failed`. 멱등성은 테이블과 파일시스템 상태(압축 존재 여부, `.aria2` 잔존)로 담보한다 — 이미 처리된 경로는 재시작 후에도 skip. 이 테이블이 "무엇을 언제 처리했는지"의 단일 소스이며, loop가 꺼져 있던 공백을 메운다.

### 트리거 — dispatch 후 자동 (C)

`vesper dispatch`가 aria2에 모두 전송한 뒤 `heritage process` 1패스를 이어서 실행한다. 다운로드 완료 시점의 정리가 워크플로("dispatch → 완료 → 정리")와 자연스럽고, 상시 loop가 필요 없다. 아직 내려받는 파일은 `.aria2` 잔존으로 skip되므로 일부만 정리되어도 문제가 없고, 다음 dispatch나 수동 process가 나머지를 마무리한다. 수동 진입은 디버깅·적체 정리용으로 유지한다.

### CLI

- `vesper heritage status` — 적체 rar 수(사이트별), flat 파일 수, `heritage_files` 최근 처리 요약. read-only
- `vesper heritage process [--dry-run]` — 1패스. dry-run은 계획만 출력하고 쓰지 않는다
- `vesper dispatch` — 완료 후 heritage process 자동 호출 (건너뛸 수 있는 플래그 제공)

기존 `vesper models`의 heritage 카운트(`_live_heritage_counts`)는 그대로 두되, 가능하면 모듈 Runner로 흡수한다 (동작 변경 없는 리팩토링).

## 은퇴

heritage `~/bin`의 loop 2개를 stop하고, 스크립트 4개(`extract_loop.sh`, `extract_organize.sh`, `auto_organize_loop.sh`, `organize_models.py`)는 `.bak` 관례대로 백업 유지. 재부팅 후 기동 절차가 사라지는 것이 은퇴의 실익이다.

## 테스트

- 순수 로직: RULE 매칭, 목표 경로 계산, 비번 대조 순서, flat 판정 — mock 없이 단위 테스트
- Runner: ssh 실행·출력 파싱·재시도 — subprocess mock
- 오케스트레이션: 스캔 결과별 작업 계획(extract/move/skip/garbage), dry-run 무쓰기, 이력 기록, 재실행 멱등 — Runner mock
- 전 suite는 `uv run pytest` (AGENTS.md 완료 조건)

## 완료 기준

- `vesper heritage status`가 적체 rar·flat 파일 수와 최근 이력을 보고한다
- `vesper heritage process --dry-run`이 계획만 출력하고 heritage에 쓰기를 하지 않는다
- `vesper heritage process`가 적체 rar를 해제·정리하고, flat 파일을 RULE 매칭으로 이동하며, 전 결과를 `heritage_files`에 기록한다
- `vesper dispatch` 완료 후 heritage process 1패스가 자동 실행되고, 건너뛰기 플래그가 동작한다
- 재실행 시 처리 완료 항목이 skip된다 (멱등)
- ssh 단절 시 재시도 후 실패를 보고하고, 부분 실패가 전체 패스를 깨지 않는다
- heritage loop 2개가 stop되고 스크립트는 백업으로 남으며, RULES.md에 새 경로가 기록된다
- `uv run pytest` 전체 통과