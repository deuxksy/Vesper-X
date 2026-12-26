# tests/test_cosplaytele.py
from vesper_x.extractors.cosplaytele import CosplayteleParser, CosplayteleCrawler

def test_cosplaytele_parser_extract_links():
    html_content = '''
    <html>
      <body>
        <a href="https://ouo.io/test123">Download link</a>
        <a href="https://gofile.io/d/xyz">Gofile link</a>
      </body>
    </html>
    '''
    parser = CosplayteleParser()
    links = parser.extract_download_links(html_content)
    assert "https://ouo.io/test123" in links
    assert "https://gofile.io/d/xyz" in links

def test_cosplaytele_crawler_extract_post_urls():
    html_content = '''
    <html>
      <body>
        <a href="https://cosplaytele.com/eve-swimsuit-2/" class="plain">Eve Swimsuit Post</a>
        <a href="https://cosplaytele.com/columbina-6/" class="plain">Columbina Post</a>
      </body>
    </html>
    '''
    crawler = CosplayteleCrawler()
    post_urls = crawler.extract_post_urls(html_content)
    assert "https://cosplaytele.com/eve-swimsuit-2/" in post_urls
    assert "https://cosplaytele.com/columbina-6/" in post_urls


def test_cosplaytele_crawler_scoped_to_main():
    html_content = '''
    <html>
      <body>
        <div id="main">
          <a href="https://cosplaytele.com/post-1/" class="plain">Post 1</a>
        </div>
        <div id="sidebar">
          <a href="https://cosplaytele.com/unrelated-recent-post/" class="plain">Recent</a>
        </div>
      </body>
    </html>
    '''
    crawler = CosplayteleCrawler()
    post_urls = crawler.extract_post_urls(html_content)
    assert post_urls == ["https://cosplaytele.com/post-1/"]

def test_cosplaytele_gallery_links_from_anchors():
    html_content = '''
    <html>
      <body>
        <nav><a href="https://cosplaytele.com/wp-content/uploads/nav-banner.webp">banner</a></nav>
        <div class="entry-content single-page">
          <div id="gallery-1" class="gallery">
            <figure class="gallery-item">
              <a href="https://cosplaytele.com/wp-content/uploads/2022/12/SenyaMiku-Tifaa-1_result.webp">
                <img src="https://cosplaytele.com/wp-content/uploads/2022/12/thumb-150x150.webp">
              </a>
            </figure>
          </div>
        </div>
      </body>
    </html>
    '''
    parser = CosplayteleParser()
    links = parser.extract_gallery_links(html_content)
    # entry-content 스코프(내비 배지 제외) + <a> 직링크만 수집(img 썸네일 src는 data-src 전용)
    assert links == ["https://cosplaytele.com/wp-content/uploads/2022/12/SenyaMiku-Tifaa-1_result.webp"]
