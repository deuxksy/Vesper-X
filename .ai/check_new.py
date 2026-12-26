import re
import sys

sys.path.insert(0, "src")
from vesper_x.fetchers import BrowserFetcher

PROXY = "http://brla.bun-bull.ts.net:8888"

MODELS = [
    ("Senyamiku", "https://misskon.com/tag/senyamiku/"),
    ("Clockwork Girl", "https://cosplaytele.com/category/clockwork-girl/"),
]


def main():
    with BrowserFetcher(proxy=PROXY) as bf:
        for name, url in MODELS:
            html = bf.fetch(url, timeout_ms=30000)
            heads = re.findall(r"<h\d[^>]*>(.*?)</h\d>", html, re.S)
            clean = [re.sub(r"<[^>]+>", "", h).strip() for h in heads]
            clean = [c for c in clean if c and len(c) > 8 and "Daily Hottie" not in c]
            own = [c for c in clean if name.split()[0].lower() in c.lower()]
            print(f"== {name} ({len(own)}편)")
            for c in own[:10]:
                print("   ", c[:95])
            print()


main()
