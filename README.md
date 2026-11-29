# Vesper-X

*Direct Link Extractor & Shortener Bypass Automation Suite*

**Vesper-X**는 웹 미디어 및 디지털 화보 게시글에서 단축 링크와 광고를 자동으로 우회하고, 파일 호스트(MediaFire, Gofile 등)의 무손실 원본 통압축(ZIP/RAR) 직링크를 추출하여 aria2 다운로더로 전송하는 고성능 자동화 도구입니다.

## 📦 설치

```bash
mise run setup
mise tasks ls
```

mise는 Python 3.14와 uv를 관리합니다. 호스트의 Chrome과 aria2 RPC 데몬 연결 설정(`~/.config/url-resolver/config.toml`)은 별도로 준비합니다. 도구와 작업 목록은 [mise.toml](./mise.toml)에서 확인할 수 있습니다.

---

## 단일 게시글 파싱

```bash
mise run vesper:parse -- "<게시글 URL>" --extract-only
```

## 문서

- [CLI 사용 가이드](./docs/okf/how-to/cli-workflows.md)
- [아키텍처 및 파이프라인](./docs/okf/explanation/pipeline.md)
- [전체 문서](./docs/README.md)

## 📄 라이선스

MIT
