# CLI 사용 가이드

## 카테고리 / 태그 연속 크롤링

```bash
mise run vesper:crawl -- "https://example-archive.com/category/model-name/" --pages 2
```

## 클립보드 URL 즉시 처리

```bash
mise run vesper:clip
```

## 수집과 다운로드 분리 (2-Phase)

```bash
mise run vesper:crawl -- "https://misskon.com/tag/<model>/" --collect   # 수집만
mise run vesper:dispatch                                             # 나중에 일괄 전송
```

## 프리미엄 사이트 크롤링 (Hegre·W4B)

```bash
mise run vesper:crawl -- --site hegre --new        # 신작 목록 크롤 및 체크포인트 기록
mise run vesper:crawl -- --site hegre --model ani  # 모델 전체
mise run vesper:crawl -- --site w4b --model christy-white  # W4B 모델 전체
mise run vesper:crawl -- --site hegre --new --type video  # 영상만
mise run vesper:crawl -- --site w4b --new --type photo    # 사진만
mise run vesper:crawl -- "https://www.hegre.com/movies" --site hegre --pages 3  # 영화 목록 크롤링
```

`--type`은 `video`, `photo`, `all`을 지원하며 기본값은 `all`입니다. W4B 겸용 세트는 파일 유형별로 전송 이력을 관리합니다.

## 모델 조회 (사이트 보유량 + 내 아카이브 현황)

```bash
mise run vesper:models -- zinieq
```

## 아카이브 정리 (heritage)

```bash
mise run vesper:heritage -- status    # 원경 적체와 정리 이력 조회
mise run vesper:heritage -- process   # 정리 1패스 실행
```

`vesper dispatch`가 완료되면 정리 1패스가 자동으로 따라갑니다 (`--no-heritage`로 생략합니다).
