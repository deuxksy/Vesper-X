import asyncio
import datetime
import json
import re
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup
import httpx
import typer
from rich.console import Console

from vesper_x.config import AppConfig, load_config
from vesper_x.dispatchers.aria2 import Aria2Dispatcher
from vesper_x.extractors.crawler import CategoryCrawler
from vesper_x.extractors.cosplaytele import CosplayteleParser, CosplayteleCrawler
from vesper_x.extractors.gofile import GofileResolver
from vesper_x.extractors.hegre import HegreCrawler, HegreParser
from vesper_x.extractors.w4b import W4BCrawler
from vesper_x.extractors.mediafire import MediafireResolver
from vesper_x.extractors.misskon import MisskonParser
from vesper_x.extractors.ouo import OuoBypasser
from vesper_x.fetchers import BrowserFetcher
from vesper_x.heritage import HeritageArchive, HeritageHistory, HeritageRunner
from vesper_x.models import DownloadMetadata
from vesper_x.models_db import ModelRegistry
from vesper_x.premium_db import PremiumDB

try:
    import pyperclip
except ImportError:
    pyperclip = None

app = typer.Typer(name="url-resolver", help="Direct Link Extractor & Aria2 Dispatcher CLI")
console = Console()

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

GENRE_TAG_KEYWORDS = [
    "cosplay", "ero", "game", "free style", "nude", "anime", "manga",
    "video", "part", "photos", "ai art", "cheongsam", "hktv", "video cosplay"
]


def extract_tags_from_html_and_url(html_content: str, post_url: str) -> list[str]:
    """Extract all tags as an Array (list) from HTML rel='tag' links and URL."""
    tags = []
    soup = BeautifulSoup(html_content, "html.parser")
    for a in soup.find_all("a", rel="tag"):
        tag_text = a.text.strip()
        if tag_text and tag_text not in tags:
            tags.append(tag_text)

    match = re.search(r"/(?:tag|category)/([^/]+)/", post_url)
    if match and match.group(1) not in tags:
        tags.append(match.group(1))

    return tags


def extract_models_from_tags_and_html(tags: list[str], html_content: str, post_url: str, config_models: list[str], canonicalize=None) -> list[str]:
    """Smart auto-extract model names from tags, config, and title.

    canonicalize를 넘기면 사이트 표기 변형을 캐노니컬명(cosplay.db)으로 통일해 기록한다.
    """
    models = []
    for m in config_models:
        if m in post_url or m in html_content:
            name = canonicalize(m) or m if canonicalize else m
            if name not in models:
                models.append(name)

    for tag in tags:
        lower_t = tag.lower().strip()
        is_genre = any(kw in lower_t for kw in GENRE_TAG_KEYWORDS)
        if not is_genre:
            name = canonicalize(tag) or tag if canonicalize else tag
            if name not in models:
                models.append(name)

    return models


def run_async(coro):
    """Playwright sync 세션 중에는 main thread에 running loop가 남아 asyncio.run()이 실패한다 - worker thread에서 실행."""
    with ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


def _is_hegre_url(url: str) -> bool:
    """Hegre 분기 판정은 hostname 기준 - 부분문자열 검사 금지 (ouo /st/ 교훈)."""
    host = urllib.parse.urlparse(url).hostname or ""
    return host == "hegre.com" or host.endswith(".hegre.com")


def _is_w4b_url(url: str) -> bool:
    """W4B 분기 판정도 hostname 기준 - hegre와 동일 (부분문자열 검사 금지)."""
    host = urllib.parse.urlparse(url).hostname or ""
    return host == "watch4beauty.com" or host.endswith(".watch4beauty.com")


def _select_crawler(url: str, config: AppConfig):
    """config [sites]의 도메인 매칭으로 crawler를 고른다 - 미등록 도메인은 category 기본."""
    crawlers = {
        "category": CategoryCrawler,
        "cosplaytele": CosplayteleCrawler,
        "hegre": lambda: HegreCrawler(config),
        "w4b": lambda: W4BCrawler(config),
    }
    host = urllib.parse.urlparse(url).hostname or ""
    for domain, site in config.sites.items():
        if host == domain or host.endswith("." + domain):
            return crawlers[site.crawler]()
    return crawlers["category"]()


def _is_challenge_page(html_content: str) -> bool:
    """Cloudflare 등 봇 차단/빈 페이지인지 판정 - 영구 불가 오판 방지용."""
    lowered = (html_content or "").strip().lower()
    if not lowered:
        return True
    return any(marker in lowered for marker in (
        "just a moment...",
        "cf-browser-verification",
        "challenge-error-text",
    ))


def _mediafire_unavailable_reason(
    mediafire_resolver: MediafireResolver,
    mf_resp,
    url: str,
) -> Optional[str]:
    status = mf_resp.status_code if isinstance(getattr(mf_resp, "status_code", None), int) else 200
    raw_url = getattr(mf_resp, "url", None)
    final_url = str(raw_url) if isinstance(raw_url, (str, httpx.URL)) else ""
    if mediafire_resolver.is_permanently_unavailable(status, mf_resp.text, final_url):
        return f"mediafire unavailable ({url})"
    return None


def resolve_post(
    post_url: str,
    config: Optional[AppConfig] = None,
    current_tag: Optional[str] = None,
    fetcher: Optional[BrowserFetcher] = None,
    unavailable_reasons: Optional[list[str]] = None,
) -> list[DownloadMetadata]:
    if config is None:
        config = load_config()

    # Hegre는 인증 세션이 필요해 기존 httpx/fetcher 경로를 타지 않는다 -
    # 전용 crawler 세션(Task 6 완성)으로 fetch+resolve한다
    if _is_hegre_url(post_url):
        crawler = HegreCrawler(config)
        html = run_async(crawler.fetch(post_url))
        return crawler.resolve_content(html, post_url)

    headers = {"User-Agent": DEFAULT_USER_AGENT}

    def _fetch(url: str) -> str:
        if fetcher is not None:
            return fetcher.fetch(url)
        resp = httpx.get(url, headers=headers, follow_redirects=True, timeout=30.0, proxy=config.proxy)
        return resp.text

    try:
        html_content = _fetch(post_url)
    except Exception as e:
        console.print(f"[bold red]Failed to fetch post URL {post_url}: {e}[/bold red]")
        return []

    # misskon 멀티페이지 포스트: 다운로드 링크가 뒷 페이지(/N/)에 있기도 하다 -
    # 전 페이지를 병합해 파싱한다 (baegjm06 실측: 링크가 2페이지 이후에만 존재)
    if "misskon.com" in post_url:
        page_soup = BeautifulSoup(html_content, "html.parser")
        base = post_url.rstrip("/") + "/"
        page_urls = {post_url}
        for a in page_soup.find_all("a", class_="post-page-numbers", href=True):
            href = a["href"].strip()
            if href.startswith(base) and href not in page_urls:
                page_urls.add(href)
        for p_url in sorted(page_urls - {post_url})[:40]:
            try:
                html_content += _fetch(p_url)
            except Exception:
                pass

    if "cosplaytele.com" in post_url:
        parser = CosplayteleParser()
    else:
        parser = MisskonParser()

    links = parser.extract_download_links(html_content)
    if not links:
        if any(domain in post_url for domain in ["ouo.io", "ouo.press", "mediafire.com", "mega.nz", "gofile.io"]):
            links = [post_url]

    if not links:
        # 인라인 갤러리 포스트: 파일호스트 링크가 없으면 이미지 직링크로 수집한다
        # (Senya Miku 실측 - cosplaytele 갤러리 <a>, misskon lazy data-src)
        links = parser.extract_gallery_links(html_content)
        if links:
            console.print(f"[dim]Gallery images {len(links)} (인라인 갤러리 폴백)[/dim]")

    has_transient_failure = False
    permanent_reasons: list[str] = []
    if not links:
        if _is_challenge_page(html_content):
            has_transient_failure = True
        else:
            permanent_reasons.append("no supported download links")

    tags = extract_tags_from_html_and_url(html_content, post_url)
    if current_tag and current_tag not in tags:
        tags.append(current_tag)

    matched_models = extract_models_from_tags_and_html(
        tags, html_content, post_url, config.models, canonicalize=ModelRegistry().canonicalize)

    results: list[DownloadMetadata] = []
    # ouo는 한국 미차단 + Cloudflare challenge에 데이터센터 IP가 불리해 직접 경로,
    # gofile은 프록시 경유
    ouo_bypasser = OuoBypasser()
    mediafire_resolver = MediafireResolver()
    gofile_resolver = GofileResolver(proxy=config.proxy)

    for link in links:
        current_url = link
        if "ouo.io" in current_url or "ouo.press" in current_url:
            # ouo는 연속 요청 시 throttling 한다 - backoff 재시도
            bypassed = None
            for attempt in range(3):
                try:
                    bypassed = run_async(ouo_bypasser.resolve(current_url))
                except Exception as e:
                    console.print(f"[bold red]Failed to bypass shortener link {link}: {e}[/bold red]")
                    break
                # ouo 우회는 간헐 실패 시 입력 URL을 그대로 반환한다
                if "ouo.io" not in bypassed and "ouo.press" not in bypassed:
                    break
                if attempt < 2:
                    time.sleep(8 * (attempt + 1))
            if bypassed is None or "ouo.io" in bypassed or "ouo.press" in bypassed:
                console.print(f"[yellow]Bypass failed after retry, skipping: {link}[/yellow]")
                has_transient_failure = True
                continue
            current_url = bypassed

        # gofile 폴더 링크는 파일 여러 개로 확장된다 - 파일별 직링크+인증 쿠키로 dispatch
        if "gofile.io" in current_url:
            if config.skip_gofile:
                console.print(f"[yellow]Gofile 링크 스킵 (skip_gofile 활성): {current_url}[/yellow]")
                has_transient_failure = True
                continue
            try:
                gf_downloads = run_async(gofile_resolver.resolve(current_url))
            except Exception as e:
                console.print(f"[yellow]Warning resolving gofile {current_url}: {e}[/yellow]")
                has_transient_failure = True
                continue
            if not gf_downloads:
                console.print(f"[yellow]No gofile downloads resolved, skipping: {current_url}[/yellow]")
                if gofile_resolver.last_unavailable_reason:
                    permanent_reasons.append(gofile_resolver.last_unavailable_reason)
                else:
                    has_transient_failure = True
                continue
            for gf in gf_downloads:
                results.append(
                    DownloadMetadata(
                        direct_url=gf.direct_url,
                        referer=post_url,
                        user_agent=DEFAULT_USER_AGENT,
                        filename=gf.filename,
                        source_page=post_url,
                        tags=list(tags),
                        models=list(matched_models),
                        cookies=gf.cookies,
                    )
                )
            continue

        # mediafire 폴더 링크는 개별 파일 여러 개로 확장된다
        if "mediafire.com" in current_url and "/folder/" in current_url:
            folder_files = mediafire_resolver.resolve_folder(current_url)
            if not folder_files:
                has_transient_failure = True
                continue
            for f_url in folder_files:
                try:
                    mf_resp = httpx.get(f_url, headers=headers, follow_redirects=True, timeout=30.0, proxy=None)
                    extracted_direct = mediafire_resolver.extract_direct_url(mf_resp.text)
                    if extracted_direct:
                        fname = extracted_direct.split("/")[-1].split("?")[0]
                        fname = urllib.parse.unquote(fname).replace("+", " ") if fname else None
                        results.append(
                            DownloadMetadata(
                                direct_url=extracted_direct,
                                referer=post_url,
                                user_agent=DEFAULT_USER_AGENT,
                                filename=fname,
                                source_page=post_url,
                                tags=list(tags),
                                models=list(matched_models),
                                file_page_url=f_url,
                            )
                        )
                    else:
                        reason = _mediafire_unavailable_reason(mediafire_resolver, mf_resp, f_url)
                        if reason:
                            permanent_reasons.append(reason)
                        else:
                            has_transient_failure = True
                except Exception as e:
                    console.print(f"[yellow]Warning fetching Mediafire folder item {f_url}: {e}[/yellow]")
                    has_transient_failure = True
            continue

        direct_url = current_url
        if "mediafire.com" in current_url:
            try:
                # mediafire 직링크는 요청 IP에 묶인다 - 프록시(SG)로 resolve하면
                # heritage가 홈페이지 HTML을 받는다(2026-09-07 실측). 직접 경로 필수.
                mf_resp = httpx.get(current_url, headers=headers, follow_redirects=True, timeout=30.0, proxy=None)
                extracted_direct = mediafire_resolver.extract_direct_url(mf_resp.text)
                if extracted_direct:
                    direct_url = extracted_direct
                else:
                    reason = _mediafire_unavailable_reason(mediafire_resolver, mf_resp, current_url)
                    if reason:
                        permanent_reasons.append(reason)
                    else:
                        has_transient_failure = True
                    console.print(f"[yellow]Mediafire direct URL not found, skipping: {current_url}[/yellow]")
                    continue
            except Exception as e:
                console.print(f"[yellow]Warning fetching Mediafire page {current_url}: {e}[/yellow]")
                has_transient_failure = True
                continue

        # Ignore non-downloadable auxiliary links like blog.mediafire.com or repair scripts
        if any(bad in direct_url for bad in ["blog.mediafire.com", "download_repair.php", "af_link.php"]):
            continue

        filename = direct_url.split("/")[-1].split("?")[0] if "/" in direct_url else None
        if not filename or filename == direct_url:
            filename = None
        else:
            # mediafire direct URL의 filename은 percent-encoding + '+'(space) 그대로 aria2에 전달된다
            filename = urllib.parse.unquote(filename).replace("+", " ")

        meta = DownloadMetadata(
            direct_url=direct_url,
            referer=post_url,
            user_agent=DEFAULT_USER_AGENT,
            filename=filename,
            source_page=post_url,
            tags=list(tags),
            models=list(matched_models),
            file_page_url=current_url,
        )
        results.append(meta)

    if not results and not has_transient_failure and permanent_reasons and unavailable_reasons is not None:
        unavailable_reasons.extend(permanent_reasons)

    return results


def handle_results(
    metadata_list: list[DownloadMetadata],
    extract_only: bool,
    output: Optional[str],
    copy: bool,
    json_output: bool,
    config: Optional[AppConfig] = None,
):
    if not metadata_list:
        console.print("[yellow]No download metadata resolved.[/yellow]")
        return

    if json_output:
        json_data = [
            {
                "direct_url": m.direct_url,
                "referer": m.referer,
                "user_agent": m.user_agent,
                "filename": m.filename,
                "source_page": m.source_page,
                "tags": m.tags,
                "models": m.models,
            }
            for m in metadata_list
        ]
        print(json.dumps(json_data, indent=2))
    else:
        for m in metadata_list:
            console.print(f"[bold green]Direct URL:[/bold green] {m.direct_url}")
            if m.tags:
                console.print(f"  [bold yellow]Tags:[/bold yellow] {', '.join(m.tags)}")
            if m.models:
                console.print(f"  [bold magenta]Models:[/bold magenta] {', '.join(m.models)}")
            if m.filename:
                console.print(f"  [bold cyan]Filename:[/bold cyan] {m.filename}")

    if copy:
        urls_str = "\n".join(m.direct_url for m in metadata_list)
        if pyperclip is not None:
            try:
                pyperclip.copy(urls_str)
                console.print("[green]Copied direct URL(s) to clipboard.[/green]")
            except Exception as e:
                console.print(f"[yellow]Failed to copy to clipboard: {e}[/yellow]")
        else:
            console.print("[yellow]pyperclip module not available for copying.[/yellow]")

    if output:
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if json_output:
            out_path.write_text(
                json.dumps(
                    [
                        {
                            "direct_url": m.direct_url,
                            "referer": m.referer,
                            "user_agent": m.user_agent,
                            "filename": m.filename,
                            "source_page": m.source_page,
                            "tags": m.tags,
                            "models": m.models,
                        }
                        for m in metadata_list
                    ],
                    indent=2,
                )
            )
        else:
            out_path.write_text("\n".join(m.direct_url for m in metadata_list) + "\n")
        console.print(f"[green]Saved extracted output to {output}[/green]")

    if not extract_only:
        if config is None:
            config = load_config()
        dispatcher = Aria2Dispatcher(config)
        registry = ModelRegistry()
        for m in metadata_list:
            if "gofile.io" in m.direct_url:
                while dispatcher.active_gofile_count() > 0:
                    console.print(f"[dim]gofile 진행 중 [{dispatcher.format_status(dispatcher.status_summary())}] - 1개씩 순차 처리를 위해 대기...[/dim]")
                    time.sleep(15)
            try:
                gid = dispatcher.dispatch(m)
                console.print(f"[bold green]Dispatched to aria2[/bold green] (GID: [cyan]{gid}[/cyan]) - {m.direct_url}")
                if m.source_page:
                    registry.record_dispatch(
                        m.source_page,
                        note=m.filename,
                        direct_url=m.file_page_url or m.direct_url,
                        model_name=m.models[0] if m.models else None,
                    )
            except Exception as e:
                console.print(f"[bold red]Failed to dispatch to aria2: {e}[/bold red]")


def _live_misskon_count(info: dict, proxy: Optional[str] = None) -> Optional[int]:
    """misskon 태그 리스팅을 순차 페치해 실시간 포스트 수를 센다 (페이지당 20)."""
    slug_url = info.get("misskon_slug") or f"https://misskon.com/tag/{info['slug']}/"
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    total = 0
    url = slug_url
    for _page in range(60):
        try:
            resp = httpx.get(url, headers=headers, follow_redirects=True, timeout=20.0, proxy=proxy)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            break
        n = resp.text.count("post-box-title")
        if n == 0:
            break
        total += n
        if n < 20:
            break
        url = f"{slug_url.rstrip('/')}/page/{_page + 2}/"
    return total


def _live_cosplaytele_count(info: dict, proxy: Optional[str] = None) -> Optional[int]:
    """cosplaytele WP REST 검색에서 제목에 모델명이 든 포스트 수를 센다."""
    names = [info["canonical"].lower(), info["slug"].lower()]
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    query = urllib.parse.quote(info["canonical"])
    total = 0
    for page in range(1, 16):
        try:
            resp = httpx.get(
                f"https://cosplaytele.com/wp-json/wp/v2/posts?per_page=100&page={page}&search={query}",
                headers=headers, timeout=20.0, proxy=proxy)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            break
        try:
            posts = resp.json()
        except ValueError:
            break
        if not isinstance(posts, list) or not posts:
            break
        for p in posts:
            title = (p.get("title") or {}).get("rendered", "").lower()
            if any(n in title for n in names if n):
                total += 1
        if len(posts) < 100:
            break
    return total


def _live_heritage_counts(info: dict) -> dict:
    """heritage 아카이브의 실시간 앨범 수/용량 (SSH)."""
    total_albums, total_kb = 0, 0
    for folder in info["archive"]["folders"]:
        try:
            import shlex
            # folder는 region 하부 상대경로(a/AikoUwU) - 직접 경로 조합
            region = (info["archive"]["region"] or "ETC").split(",")[0]
            path = f"/mnt/data2/torrent/downloads/aria/{region}/{folder}"
            r = subprocess.run(
                ["ssh", "-o", "ConnectTimeout=10", "media@heritage",
                 f"d={shlex.quote(path)}; [ -d \"$d\" ] && find \"$d\" -mindepth 1 -maxdepth 1 -type d | wc -l && du -sk \"$d\" | cut -f1"],
                capture_output=True, text=True, timeout=30)
            out = r.stdout.split()
            if len(out) >= 2:
                total_albums += int(out[0])
                total_kb += int(out[1])
        except (subprocess.SubprocessError, ValueError):
            continue
    return {"albums": total_albums, "size_kb": total_kb}


@app.command()
def models(
    query: str = typer.Argument(..., help="모델 이름/slug (예: zinieq, Byoru)"),
):
    """모델 조회: 사이트별 실시간 보유수 + heritage/premium(H) 보유 + 크롤 사이트 추천."""
    registry = ModelRegistry()
    info = registry.lookup(query)
    holdings = PremiumDB().holding_by_model(query)
    if info is None and not holdings:
        console.print(f"[yellow]'{query}' 을(를) cosplay.db에서 찾을 수 없습니다. "
                      f"(SQLite 모델 사전)[/yellow]")
        raise typer.Exit(1)

    if holdings:
        console.print("[bold]premium 보유[/bold]")
        for h in holdings:
            console.print(f"  [magenta]{h['name']}[/magenta]  {h['site']}  "
                          f"영상 {h['videos']} / 사진 {h['photos']}"
                          f"  (최근 dispatch {h['last_at'] or '-'})")

    if info is None:
        return

    config = load_config()
    mk_live = _live_misskon_count(info, proxy=config.proxy)
    ct_live = _live_cosplaytele_count(info, proxy=config.proxy)
    heritage_live = _live_heritage_counts(info)

    grade = info.get("grade") or "-"
    console.print(f"[bold]{info['canonical']}[/bold]  [grade {grade}]  (slug: {info['slug']})")
    snap = info["snapshot"]
    mk_str = f"{mk_live}편 (실시간)" if mk_live is not None else "조회 실패"
    ct_str = f"{ct_live}편 (실시간)" if ct_live is not None else "조회 실패"
    console.print(f"  misskon       [cyan]{mk_str}[/cyan]  (스냅샷 {snap['misskon']})")
    console.print(f"  cosplaytele   [cyan]{ct_str}[/cyan]  (스냅샷 {snap['cosplaytele']})")
    gb = heritage_live["size_kb"] / 1024 / 1024
    console.print(f"  heritage      [magenta]{heritage_live['albums']}앨범 / {gb:.1f}GB[/magenta]  [{info['archive']['region'] or '-'}]")

    # 추천: 실시간 수가 많은 쪽 (실패 시 스냅샷으로), 진입 URL은 model_names에서 도출
    mk_n = mk_live if mk_live is not None else snap["misskon"]
    ct_n = ct_live if ct_live is not None else snap["cosplaytele"]
    if mk_n == 0 and ct_n == 0:
        console.print("  [yellow]두 사이트 모두 보유 없음[/yellow]")
        return
    site = "misskon" if mk_n >= ct_n else "cosplaytele"
    n = max(mk_n, ct_n)
    if site == "misskon":
        entry = info.get("misskon_slug") or f"https://misskon.com/tag/{info['slug']}/"
    else:
        entry = info.get("cosplaytele_url") or f"https://cosplaytele.com/?s={urllib.parse.quote(info['canonical'])}"
    console.print(f"  [green]→ 추천: {site} ({n}편)[/green]  진입: {entry}")


@app.command()
def census(source: Optional[str] = typer.Option(None, "--source")):
    """MissKon, CosplayTele, Heritage 전수조사 결과를 SQLite에 저장한다."""
    import time
    from vesper_x.census import initialize, collect, publish
    from vesper_x.models_db import DEFAULT_DB_PATH

    sources = ("misskon", "cosplaytele", "heritage")
    if source is not None and source not in sources:
        raise typer.BadParameter("misskon, cosplaytele, heritage 중 하나를 선택하세요.")
    initialize(DEFAULT_DB_PATH)
    failed = False
    for name in (source,) if source else sources:
        started = time.time_ns()
        try:
            rows = collect(name, load_config())
            publish(DEFAULT_DB_PATH, name, started, rows)
            console.print(f"{name} {len(rows)}건")
        except Exception as exc:
            console.print(f"{name} 조사 실패: {exc}")
            failed = True
    if failed:
        raise typer.Exit(1)


@app.command()
def status():
    """aria2 상태 조회: 전체/진행/대기/완료/오류 + 진행 중 상세."""
    dispatcher = Aria2Dispatcher(load_config())
    summary = dispatcher.status_summary()
    console.print(f"[bold][aria2] {dispatcher.format_status(summary)}[/bold]")
    actives = dispatcher.active_downloads()
    if actives:
        console.print("\n[bold]진행 중:[/bold]")
        for d in actives:
            pct = d["done_mb"] * 100 / d["total_mb"] if d["total_mb"] else 0
            console.print(f"  {pct:5.1f}%  {d['done_mb']:8.1f}/{d['total_mb']:.0f}MB  "
                          f"{d['speed_mb']:5.1f}MB/s  {d['name'][:60]}")


@app.command()
def parse(
    url: str = typer.Argument(..., help="Target post URL"),
    extract_only: bool = typer.Option(False, "--extract-only", help="Extract direct URL without dispatching to aria2"),
    output: Optional[str] = typer.Option(None, "-o", "--output", help="Save extracted URLs to file"),
    copy: bool = typer.Option(False, "-c", "--copy", help="Copy extracted direct URL(s) to clipboard"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON format"),
):
    """Parse single post page, extract direct download link, and dispatch to aria2."""
    metadata_list = resolve_post(url)
    handle_results(metadata_list, extract_only=extract_only, output=output, copy=copy, json_output=json_output)


PREMIUM_SITES = {
    "hegre": (HegreCrawler, "H"),
    "w4b": (W4BCrawler, "W4B"),
}


def run_premium_crawl(site: str, url: Optional[str] = None, model: Optional[str] = None,
                      new_only: bool = False, extract_only: bool = False, limit: int = 0,
                      pages: int = 0,
                      config: Optional[AppConfig] = None,
                      db: Optional[PremiumDB] = None,
                      crawler=None, content_type: str = "all") -> None:
    """프리미엄 크롤 공용 루프 — site가 crawler/site 코드/creds 키를 결정한다.

    목록 수집은 URL만, CDN resolve는 dispatch 직전 (spec 4.3).
    skip 패정/이력은 premium.db 단일 소스다 (cosplay.db dispatch_log 미참조, spec 4.4).
    """
    crawler_cls, site_code = PREMIUM_SITES[site]
    config = config or load_config()
    db = db or PremiumDB()
    crawler = crawler or crawler_cls(config)
    creds = config.credentials.get(site)
    if not creds or not creds.username:
        console.print(f"[bold red]config.toml [credentials.{site}] 미설정 - "
                      "username/password를 추가한다[/bold red]")
        raise typer.Exit(1)

    if site == "w4b" and hasattr(crawler, "login"):
        try:
            run_async(crawler.login())
        except Exception as e:
            console.print(f"[yellow]W4B 사전 로그인 시도 경고: {e}[/yellow]")

    is_content = getattr(crawler, "is_content_url", lambda u: True)(url) if url else False
    if url and is_content:
        refs = [{"url": url, "title": url}]
    elif url:
        refs = run_async(crawler.collect(start_url=url, max_pages=pages or 10))
    elif site == "w4b":
        refs = run_async(crawler.collect(model_slug=model))
    else:
        refs = run_async(crawler.collect(model_slug=model, max_pages=pages or 10))
    if limit:
        refs = refs[:limit]

    dispatcher = None if extract_only else Aria2Dispatcher(config)
    for ref in refs:
        if site == "hegre" and content_type != "all" and HegreCrawler.is_content_url(ref["url"]):
            if HegreParser.content_type(ref["url"]) != content_type:
                continue
        if content_type != "all" and db.is_downloaded(ref["url"], content_type):
            console.print(f"[dim]skip (dispatched): {ref['url']}[/dim]")
            continue
        try:
            # 대역 및 토큰 만료 방어: aria2 waiting 큐가 비어 있을 때만 진행한다.
            while dispatcher and hasattr(dispatcher, "waiting_count") and int(dispatcher.waiting_count()) > 0:
                console.print(f"[dim]aria2 대기 있음 [{dispatcher.format_status(dispatcher.status_summary())}] - 30초 대기...[/dim]")
                time.sleep(30)

            # W4B: 30분 세션/토큰 만료 방어를 위해 이전 세트 완료까지 대기 (순차 집중 다운로드)
            if site == "w4b" and dispatcher and hasattr(dispatcher, "active_w4b_count"):
                while dispatcher.active_w4b_count() > 0:
                    console.print(f"[dim]W4B 다운로드 진행 중 [{dispatcher.format_status(dispatcher.status_summary())}] - 세트 완료까지 15초 대기...[/dim]")
                    time.sleep(15)

            metadata_list = run_async(crawler.resolve(ref["url"]))
            if not metadata_list:
                console.print(f"[yellow]다운로드 링크 없음: {ref['url']}[/yellow]")
                continue
            for m in metadata_list:
                ctype = "video" if urllib.parse.urlparse(m.direct_url).path.lower().endswith(".mp4") else "photo"
                if (content_type != "all" and ctype != content_type) or db.is_downloaded(ref["url"], ctype):
                    continue
                if dispatcher:
                    gid = dispatcher.dispatch(m)
                    console.print(f"[bold green]Dispatched to aria2[/bold green] "
                                  f"(GID: [cyan]{gid}[/cyan]) - {m.filename}")
                    # 이력 기록은 dispatch 성공 후에만 - extract-only가 skip 상태를
                    # 오염시키지 않는다 (기존 handle_results와 동일 의미론)
                    model_name = m.models[0] if m.models else "Unknown"
                    model_id = db.upsert_model(model_name, site_code)
                    gallery_id = db.upsert_gallery(
                        model_id, ref.get("title") or ref["url"], m.file_page_url, site_code, ctype)
                    # downloads 키는 파일별 분리(#type) - 겸용 세트의 두 번째 파일이
                    # 첫 파일 기록을 덮어쓰지 않게 한다 (2026-09-28 리뷰)
                    db.record_download(gallery_id, f"{m.file_page_url}#{ctype}", m.filename,
                                       direct_url=m.direct_url)
                else:
                    console.print(f"[cyan]extract-only: {m.filename} - {m.direct_url}[/cyan]")
        except NotImplementedError:
            raise
        except Exception as e:
            # 1건 실패가 전체 크롤을 중단하지 않는다 (run_crawl/handle_results와 동일)
            console.print(f"[bold red]{site} 처리 실패 {ref['url']}: {e}[/bold red]")
            continue
    if new_only:
        db.update_crawl_checkpoint(
            site_code, datetime.datetime.now(datetime.timezone.utc).isoformat())


def run_crawl(url: str, pages: int = 1, limit: int = 0, extract_only: bool = False,
              output: Optional[str] = None, json_output: bool = False,
              config: Optional[AppConfig] = None, collect: bool = False,
              retry_unavailable: bool = False):
    """Crawl category or tag listing across multiple pages and process all posts.

    페이지를 페치할 때마다 해당 post를 즉시 resolve+dispatch 한다 (최신 페이지 우선, 스트리밍).
    collect=True면 resolve 결과를 dispatch_log 큐(collected)에만 저장하고 dispatch는 하지 않는다."""
    tag_match = re.search(r"/(?:tag|category)/([^/]+)/", url)
    tag_slug = tag_match.group(1) if tag_match else None

    config = config or load_config()
    # 사이트별 crawler는 config [sites]가 결정한다
    crawler = _select_crawler(url, config)
    dispatcher = None if (extract_only or collect) else Aria2Dispatcher(config)

    visited_pages = set()
    visited_posts: set[str] = set()
    registry = ModelRegistry()
    to_visit = [url]
    all_metadata: list[DownloadMetadata] = []

    with BrowserFetcher(proxy=config.proxy) as fetcher:
        page_count = 0
        post_count = 0
        while to_visit:
            if pages > 0 and page_count >= pages:
                break
            current_page_url = to_visit.pop(0)
            if current_page_url in visited_pages:
                continue
            visited_pages.add(current_page_url)
            page_count += 1

            try:
                page_html = fetcher.fetch(current_page_url)
            except Exception as e:
                console.print(f"[bold red]Failed to fetch category page {current_page_url}: {e}[/bold red]")
                continue

            for post_url in crawler.extract_post_urls(page_html):
                if post_url in visited_posts:
                    continue
                visited_posts.add(post_url)
                post_count += 1
                if registry.is_dispatched(post_url):
                    console.print(f"[dim]({post_count}) SKIP (이미 전송됨): {post_url}[/dim]")
                    continue
                if not retry_unavailable and registry.is_unavailable(post_url):
                    console.print(f"[dim]({post_count}) SKIP (다운로드 불가): {post_url}[/dim]")
                    continue
                console.print(f"[bold cyan]({post_count})[/bold cyan] {post_url}")

                # 대역 게이트: aria2 waiting 큐가 비어 있을 때만 진행한다.
                # active는 정상 동시성이지만 waiting 적체는 대역 포화를 뜻한다
                # (heritage 링크는 Meridian-X transmission과 공유).
                while dispatcher and int(dispatcher.waiting_count()) > 0:
                    console.print(f"[dim]aria2 대기 있음 [{dispatcher.format_status(dispatcher.status_summary())}] - 30초 대기...[/dim]")
                    time.sleep(30)

                unavail_reasons: list[str] = []
                metadata = resolve_post(
                    post_url,
                    config=config,
                    current_tag=tag_slug,
                    fetcher=fetcher,
                    unavailable_reasons=unavail_reasons,
                )
                if not metadata and unavail_reasons and not extract_only:
                    reason = "; ".join(unavail_reasons)
                    registry.record_unavailable(post_url, reason=reason, model_name=tag_slug)
                    console.print(f"[yellow]Marked unavailable ({reason}): {post_url}[/yellow]")
                all_metadata.extend(metadata)

                if collect:
                    # 수집 모드: dispatch_log 큐에 collected로 저장만 한다.
                    # url 키는 파일 단위 불변 식별자(file_page_url)다
                    post_title = post_url.rstrip("/").rsplit("/", 1)[-1]
                    post_host = urllib.parse.urlparse(post_url).hostname or ""
                    site_name = next((sc.subdir for dom, sc in config.sites.items()
                                      if post_host == dom or post_host.endswith("." + dom)),
                                     "etc")
                    for m in metadata:
                        registry.record_collect(
                            file_page_url=m.file_page_url or m.direct_url,
                            post_url=post_url, title=post_title,
                            site=site_name,
                            direct_url=m.direct_url, filename=m.filename,
                            model_name=m.models[0] if m.models else None)
                        console.print(f"[bold magenta]Queued[/bold magenta] - {m.filename or m.direct_url[:60]}")
                    continue

                if dispatcher:
                    for m in metadata:
                        if "gofile.io" in m.direct_url:
                            while dispatcher.active_gofile_count() > 0:
                                console.print(f"[dim]gofile 진행 중 [{dispatcher.format_status(dispatcher.status_summary())}] - 1개씩 순차 처리를 위해 대기...[/dim]")
                                time.sleep(15)

                        # dispatch 직전 재확인 - resolve(ouo bypass 수 분) 사이 waiting이 찰 수 있다
                        while int(dispatcher.waiting_count()) > 0:
                            console.print(f"[dim]aria2 대기 있음 [{dispatcher.format_status(dispatcher.status_summary())}] - 30초 대기...[/dim]")
                            time.sleep(30)
                        try:
                            gid = dispatcher.dispatch(m)
                            console.print(f"[bold green]Dispatched to aria2[/bold green] (GID: [cyan]{gid}[/cyan]) - {m.filename or m.direct_url[:60]}")
                            console.print(f"[dim]  [aria2] {dispatcher.format_status(dispatcher.status_summary())}[/dim]")
                            registry.record_dispatch(post_url, note=m.filename,
                                     direct_url=m.file_page_url or m.direct_url,
                                     model_name=m.models[0] if m.models else None)
                        except Exception as e:
                            console.print(f"[bold red]Failed to dispatch to aria2: {e}[/bold red]")

                if limit > 0 and post_count >= limit:
                    to_visit.clear()
                    break

            for p in crawler.extract_pagination_urls(page_html):
                if p not in visited_pages and p not in to_visit:
                    to_visit.append(p)

    # dispatch는 위에서 이미 처리 - 출력/저장만
    handle_results(all_metadata, extract_only=True, output=output, copy=False, json_output=json_output, config=config)


@app.command()
def crawl(
    url: Optional[str] = typer.Argument(None, help="Category or Tag list URL"),
    pages: int = typer.Option(1, "--pages", help="Max pages to crawl (0 for all)"),
    limit: int = typer.Option(0, "--limit", help="Max posts to process (0 for all)"),
    extract_only: bool = typer.Option(False, "--extract-only", help="Extract direct URL without dispatching to aria2"),
    output: Optional[str] = typer.Option(None, "-o", "--output", help="Save extracted URLs to file"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON format"),
    skip_gofile: bool = typer.Option(False, "--skip-gofile", help="Skip Gofile links (e.g. quota exceeded)"),
    site: Optional[str] = typer.Option(None, "--site", help="사이트 명시 선택 (hegre, w4b)"),
    model: Optional[str] = typer.Option(None, "--model", help="모델 전체 크롤 (hegre)"),
    new: bool = typer.Option(False, "--new", help="신작 크롤 (체크포인트 기반)"),
    collect: bool = typer.Option(False, "--collect", help="수집만: dispatch_log 큐에 저장 (dispatch는 별도 커맨드)"),
    retry_unavailable: bool = typer.Option(False, "--retry-unavailable", help="다운로드 불가(unavailable)로 기록된 게시글도 재시도"),
    content_type: str = typer.Option("all", "--type", help="프리미엄 콘텐츠 유형: all, video, photo"),
):
    """Crawl category or tag listing across multiple pages and process all posts."""
    if content_type not in ("all", "video", "photo"):
        raise typer.BadParameter("all, video, photo 중 하나를 선택하세요", param_hint="--type")
    if site == "w4b" or (url and _is_w4b_url(url)):
        return run_premium_crawl(site="w4b", url=url, model=model, new_only=new,
                                 extract_only=extract_only, limit=limit, pages=pages, content_type=content_type)
    if site == "hegre" or (url and _is_hegre_url(url)):
        return run_premium_crawl(site="hegre", url=url, model=model, new_only=new,
                                 extract_only=extract_only, limit=limit, pages=pages, content_type=content_type)
    if content_type != "all":
        raise typer.BadParameter("--type은 hegre 또는 w4b에서만 사용할 수 있습니다", param_hint="--type")
    if not url:
        console.print("[red]URL이 필요하다 (--site hegre 제외)[/red]")
        raise typer.Exit(1)
    cfg = load_config()
    if skip_gofile:
        cfg.skip_gofile = True
    run_crawl(url, pages=pages, limit=limit, extract_only=extract_only,
              output=output, json_output=json_output, config=cfg, collect=collect,
              retry_unavailable=retry_unavailable)


@app.command()
def dispatch(
    limit: int = typer.Option(0, "--limit", help="최대 처리 수 (0=전체)"),
    no_heritage: bool = typer.Option(False, "--no-heritage", help="완료 후 heritage 정리 패스 생략"),
):
    """collected 수집 큐를 다운로드한다 - mediafire는 dispatch 직전 재 resolve."""
    config = load_config()
    registry = ModelRegistry()
    items = registry.pending_collects(limit=limit or 1000)
    if not items:
        console.print("[yellow]대기 중인 수집 항목이 없다[/yellow]")
        return
    console.print(f"[bold]{len(items)}건 다운로드 시작[/bold]")
    dispatcher = Aria2Dispatcher(config)
    resolver = MediafireResolver()
    ok = fail = 0
    for item in items:
        url = item["url"]
        direct = item["direct_url"]
        if "mediafire.com" in url:
            # mediafire 직링크는 resolve IP에 묶이고 만료된다 - dispatch 직전 재 resolve
            try:
                resp = httpx.get(url, headers={"User-Agent": DEFAULT_USER_AGENT},
                                 follow_redirects=True, timeout=30.0, proxy=None)
                direct = resolver.extract_direct_url(resp.text)
            except Exception as e:
                console.print(f"[bold red]mediafire 재 resolve 실패 {url}: {e}[/bold red]")
                direct = None
        if not direct:
            registry.mark_failed(url, error="resolve failed")
            fail += 1
            continue
        while int(dispatcher.waiting_count()) > 0:
            console.print(f"[dim]aria2 대기 있음 [{dispatcher.format_status(dispatcher.status_summary())}] - 30초 대기...[/dim]")
            time.sleep(30)
        try:
            meta = DownloadMetadata(
                direct_url=direct,
                referer=item["post_url"],
                user_agent=DEFAULT_USER_AGENT,
                filename=item["note"],
                source_page=item["post_url"],
                file_page_url=url,
            )
            gid = dispatcher.dispatch(meta)
            registry.mark_dispatched(url, direct_url=direct)
            ok += 1
            console.print(f"[bold green]Dispatched to aria2[/bold green] "
                          f"(GID: [cyan]{gid}[/cyan]) - {item['note'] or url}")
        except Exception as e:
            registry.mark_failed(url, error=str(e))
            fail += 1
            console.print(f"[bold red]dispatch 실패 {url}: {e}[/bold red]")
    console.print(f"[bold]완료: dispatch {ok}, 실패 {fail}[/bold]")
    if not no_heritage:
        _heritage_pass(config, dry_run=False)


def _build_heritage(config: AppConfig) -> HeritageArchive:
    """config에서 배선한 HeritageArchive 생성자 — heritage 커맨드들이 공유한다."""
    return HeritageArchive(HeritageRunner(config.archive_host),
                           HeritageHistory(), config.archive_root)


def _heritage_pass(config: AppConfig, dry_run: bool) -> None:
    """heritage 정리 1패스 — dispatch 완료 후 자동 실행되는 트리거 지점."""
    try:
        report = _build_heritage(config).process(dry_run=dry_run)
    except Exception as e:
        console.print(f"[bold red]heritage 정리 실패: {e}[/bold red]")
        return
    console.print(
        f"[bold]heritage 정리: 이동 {report['moved']} · 해제 {report['extracted']} "
        f"· 쓰레기 {report['garbage']} · skip {report['skipped']} · 실패 {report['failed']}[/bold]")


heritage_app = typer.Typer(help="heritage 아카이브 정리 — 압축 해제·RULE 배치·이력")
app.add_typer(heritage_app, name="heritage")


@heritage_app.command("status")
def heritage_status():
    """적체 현황과 최근 처리 이력을 조회한다 - read-only."""
    config = load_config()
    scan = _build_heritage(config).scan()
    for site in ("cosplaytele", "misskon", "root"):
        arcs = sum(1 for s, _ in scan["archives"] if s == site)
        flats = sum(1 for s, _ in scan["flat"] if s == site)
        console.print(f"[bold]{site}[/bold]: 압축 {arcs} · flat {flats}")
    console.print(f"[bold]미완성(.aria2)[/bold]: {len(scan['incomplete'])}")
    for row in HeritageHistory().recent():
        console.print(f"[dim]{row['processed_at']} {row['path']} "
                      f"({row['kind']}/{row['status']})[/dim]")


@heritage_app.command("process")
def heritage_process(
    dry_run: bool = typer.Option(False, "--dry-run", help="계획만 출력하고 실행하지 않는다"),
):
    """정리 1패스를 실행한다 - 디버깅용. 평소에는 dispatch가 자동 실행한다."""
    config = load_config()
    report = _build_heritage(config).process(dry_run=dry_run)
    for p in report["plan"]:
        console.print(f"[dim]plan: {p}[/dim]")
    console.print(
        f"[bold]{'DRY RUN' if report['dry_run'] else '정리 완료'}: "
        f"이동 {report['moved']} · 해제 {report['extracted']} "
        f"· 쓰레기 {report['garbage']} · skip {report['skipped']} · 실패 {report['failed']}[/bold]")


@app.command()
def sync(
    grade: str = typer.Option("A", "--grade", help="동기화할 모델 등급 (기본 A)"),
    pages: int = typer.Option(1, "--pages", help="모델당 크롤 페이지 수"),
    retry_unavailable: bool = typer.Option(False, "--retry-unavailable", help="다운로드 불가(unavailable)로 기록된 게시글도 재시도"),
):
    """등급별 모델 동기화: entry URL로 신규 post를 크롤+dispatch (dispatch_log 중복 스킵)."""
    registry = ModelRegistry()
    models = registry.list_by_grade(grade)
    if not models:
        console.print(f"[yellow]'{grade}' 등급 모델이 없습니다[/yellow]")
        return
    console.print(f"[bold]{grade}급 {len(models)}명 동기화 시작[/bold]")
    for m in models:
        if not m["entry_url"]:
            console.print(f"[yellow]skip (진입 URL 없음): {m['canonical']}[/yellow]")
            continue
        console.print(f"[bold cyan]== {m['canonical']} ==[/bold cyan]  {m['entry_url']}")
        try:
            run_crawl(m["entry_url"], pages=pages, retry_unavailable=retry_unavailable)
        except Exception as e:
            console.print(f"[bold red]sync 실패 {m['canonical']}: {e}[/bold red]")


@app.command()
def clip(
    extract_only: bool = typer.Option(False, "--extract-only", help="Extract direct URL without dispatching to aria2"),
    output: Optional[str] = typer.Option(None, "-o", "--output", help="Save extracted URLs to file"),
    copy: bool = typer.Option(False, "-c", "--copy", help="Copy extracted direct URL(s) to clipboard"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON format"),
):
    """Read URL from clipboard and parse it."""
    if pyperclip is None:
        console.print("[bold red]pyperclip module is not installed.[/bold red]")
        raise typer.Exit(1)

    url = pyperclip.paste().strip()
    if not url:
        console.print("[bold red]Clipboard is empty.[/bold red]")
        raise typer.Exit(1)

    console.print(f"[bold green]Read URL from clipboard:[/bold green] {url}")
    metadata_list = resolve_post(url)
    handle_results(metadata_list, extract_only=extract_only, output=output, copy=copy, json_output=json_output)


@app.command()
def batch(
    file_path: str = typer.Argument(..., help="Path to file containing URLs (one per line)"),
    extract_only: bool = typer.Option(False, "--extract-only", help="Extract direct URL without dispatching to aria2"),
    output: Optional[str] = typer.Option(None, "-o", "--output", help="Save extracted URLs to file"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON format"),
):
    """Batch process list of URLs from text file."""
    path = Path(file_path)
    if not path.exists():
        console.print(f"[bold red]File not found: {file_path}[/bold red]")
        raise typer.Exit(1)

    lines = path.read_text().splitlines()
    urls = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]

    config = load_config()
    all_metadata: list[DownloadMetadata] = []
    for url in urls:
        metadata = resolve_post(url, config=config)
        all_metadata.extend(metadata)

    handle_results(all_metadata, extract_only=extract_only, output=output, copy=False, json_output=json_output, config=config)


if __name__ == "__main__":
    app()
