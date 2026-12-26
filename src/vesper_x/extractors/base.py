import re
from abc import ABC, abstractmethod

from bs4 import BeautifulSoup

IMAGE_EXT_RE = re.compile(r"\.(webp|jpe?g|png|gif)(?:\?|#|$)", re.I)


class BaseExtractor(ABC):
    @abstractmethod
    def extract_download_links(self, html_content: str) -> list[str]:
        pass

    def extract_gallery_links(self, html_content: str) -> list[str]:
        """인라인 갤러리 포스트의 이미지 직링크.

        파일호스트 링크가 없는 포스트용 폴백이다 (Senya Miku 실측):
        - cosplaytele: 갤러리 <a href="...webp"> (entry-content 안)
        - misskon: lazy 로딩 <img data-src="..."> (article 안, blogspot CDN)

        본문 컨테이너(entry-content > article)로 스코프해 헤더 로고/사이드바
        썸네일을 제외한다. blogspot /sNNNN/ 크기 접미사는 /s0/(원본)로 변환한다.
        """
        soup = BeautifulSoup(html_content, "html.parser")
        containers = (soup.find_all(class_="entry-content")
                      or soup.find_all("article") or [soup])
        links: list[str] = []
        for container in containers:
            for a in container.find_all("a", href=True):
                href = a["href"].strip()
                if href.startswith("http") and IMAGE_EXT_RE.search(href.split("?")[0]):
                    links.append(href)
            for img in container.find_all("img"):
                src = (img.get("data-src") or "").strip()
                if src.startswith("http") and IMAGE_EXT_RE.search(src.split("?")[0]):
                    links.append(src)
        out: list[str] = []
        for link in links:
            if "blogspot" in link:
                link = re.sub(r"/s\d+(-c)?/", "/s0/", link)
            if link not in out:
                out.append(link)
        return out
