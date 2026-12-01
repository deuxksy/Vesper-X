# Vesper-X

*Direct Link Extractor & Shortener Bypass Automation Suite*

**Vesper-X**는 웹 미디어 및 디지털 화보 게시글에서 단축 링크와 광고를 자동으로 우회하고, 파일 호스트(MediaFire, Gofile 등)의 무손실 원본 통압축(ZIP/RAR) 직링크를 추출하여 aria2 다운로더로 전송하는 고성능 자동화 도구입니다.

## 철학

신사의 수집에는 절도가 있어야 합니다. **Vesper-X**는 고른 작품의 원본을 온전히, 정해진 곳에 전달합니다.

- **선별** — 원하는 작품과 형식을 고르고, 이미 보유한 것은 건너뜁니다.
- **보존** — 원본의 품질과 파일 구성을 그대로 유지합니다.
- **전달** — 수집과 전송을 나누어, 무엇을 받을지와 언제 받을지를 직접 정할 수 있게 합니다.

## 빠른 시작

### 설치

```bash
mise run setup
mise tasks ls
```

mise는 Python 3.14와 uv를 관리합니다. 호스트의 Chrome은 별도로 준비합니다. aria2 연결 등 환경별 설정은 [설정 샘플](./config/config.example.toml)을 `~/.config/url-resolver/config.toml`로 복사해 작성합니다. 도구와 작업 목록은 [mise.toml](./mise.toml)에서 확인할 수 있습니다.

### 단일 게시글 파싱

```bash
mise run vesper:parse -- "<게시글 URL>" --extract-only
```

## 공식 문서

- [CLI 사용 가이드](./docs/okf/how-to/cli-workflows.md)
- [아키텍처 및 파이프라인](./docs/okf/explanation/pipeline.md)
- [전체 문서](./docs/README.md)

## 라이선스

MIT

## SQLite 전수조사

`uv run vesper census`로 세 소스를 조사한다. 한 곳만 갱신할 때는 `--source misskon`, `--source cosplaytele`, `--source heritage`를 사용한다. 최초 실행은 패키지의 SQLite 시드로 모델 사전을 설치한다. 전체 복원 시 Vesper 프로세스를 중지하고 기존 DB를 백업한 뒤 cosplay.db와 premium.db를 원래 위치에 복원한다. 각 DB에서 PRAGMA integrity_check 결과가 ok인지 확인한다.
