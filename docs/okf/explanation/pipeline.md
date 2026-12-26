# 아키텍처 및 파이프라인

## 🚀 주요 기능

- **Post Parsing**: 지원 대상 웹 아카이브 게시글에서 호스트 다운로드 링크 자동 추출
- **Shortener Bypass**: 단축링크 및 광고 페이지 Playwright 기반 브라우저 자동 우회
- **Direct Link Extraction**: 파일 호스트(MediaFire, Gofile 등) 직링크 자동 변환
- **Aria2 Dispatch**: aria2 RPC 데몬 연동 백그라운드 고속 전송
- **수집/다운로드 2-Phase**: `crawl --collect`로 수집 후 `vesper dispatch`로 별도 전송 (mediafire 직전 재 resolve)
- **프리미엄 사이트 크롤러**: Hegre·W4B 인증 세션으로 프리미엄 원본(ZIP·4K mp4) 추출 (premium.db 이력 관리)
- **Model Registry**: cosplay.db 기반 모델명 통일·사이트별 보유/아카이브 현황 조회 (`vesper models`)

---

## 파이프라인 구성

```mermaid
graph LR
    URL[CLI 입력 URL] --> Fetcher[BrowserFetcher - proxy + Chrome]
    Fetcher --> Parser[Crawler / Parser - 게시글 및 호스트 링크 파싱]
    Parser --> Bypasser[Shortener Bypasser - ouo real Chrome headed]
    Bypasser --> Resolver[Host Resolver - MediaFire Gofile 직링크]
    Resolver --> Dispatcher[Aria2Dispatcher - 원격 aria2 RPC 전송]
```

전체 시스템 구성도 — 무료/프리미엄 두 부류가 DB와 dispatch를 분담한다:

```mermaid
graph TD
    subgraph FREE[무료 파이프라인 - misskon/cosplaytele]
        F1[vesper crawl - sites 도메인 매칭 - BrowserFetcher proxy+Chrome ECH]
        F1 --> F2[CategoryCrawler/CosplayteleCrawler - post URL 수집]
        F2 --> F3[MisskonParser/CosplayteleParser - host 링크 추출]
        F3 --> F4[OuoBypasser - real Chrome headed - Cloudflare 우회]
        F4 --> F5[Mediafire/Gofile Resolver - 직링크 변환]
        F5 --> FM[DownloadMetadata]
        F2 -.이력/스킵.-> CDB[(cosplay.db - dispatch_log + 모델 사전)]
    end

    subgraph PREM[프리미엄 파이프라인 - Hegre]
        P1[run_premium_crawl - site 옵션 진입]
        P1 --> P2[HegreCrawler - persistent Chrome profile 인증]
        P1 --> P3[collect - 모델 전체/신작 목록]
        P3 --> P4[fetch - 인증 세션 페이지 HTML]
        P4 --> P5[HegreParser - best video/zip 선택]
        P5 --> P6[resolve_content - dispatch 직전 CDN resolve]
        P6 --> PM[DownloadMetadata + cookies]
        P2 -.이력/스킵.-> PDB[(premium.db - models/galleries/downloads/crawl_state)]
        CFG[config - sites 도메인 매핑 + credentials + proxy]
        CFG -.-> P1
        CFG -.-> P2
    end

    CLI[vesper CLI - parse/crawl/clip/batch/models/dispatch/heritage] --> BR{진입 분기}
    BR -->|무료 부류| F1
    BR -->|premium| P1
    FM --> AR[Aria2Dispatcher - aria2p RPC]
    PM --> AR
    AR --> HD[heritage aria2 daemon - /downloads/subdir - 프록시 미경유 직접 다운로드]
    HD --> EX[heritage.py - vesper 모듈 - 압축 해제/RULE 배치/이력]
```
