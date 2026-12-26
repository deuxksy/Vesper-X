from vesper_x.extractors.misskon import MisskonParser

def test_extract_shortener_link_from_post_html():
    sample_html = '''
    <html>
      <body>
        <div class="entry-content">
          <p><a href="https://ouo.io/hHzh1N" class="shortc-button green">Download link: MediaFire</a></p>
        </div>
      </body>
    </html>
    '''
    parser = MisskonParser()
    links = parser.extract_download_links(sample_html)
    assert "https://ouo.io/hHzh1N" in links

def test_extract_gallery_links_lazy_data_src_and_original_size():
    sample_html = '''
    <html>
      <body>
        <header><img data-src="https://misskon.com/img/logo.2026.v5.png"></header>
        <article class="post-listing">
          <img class="lazy" data-src="https://4.bp.blogspot.com/-3xp/abc/s1600/MrCong.com-XIUREN-No.012-Photo-1.jpg">
        </article>
        <aside><img data-src="https://4.bp.blogspot.com/-sid/xyz/s160/Sidebar-thumb.jpg"></aside>
      </body>
    </html>
    '''
    parser = MisskonParser()
    links = parser.extract_gallery_links(sample_html)
    # 헤더 로고/사이드바 썸네일은 제외(article 스코프), blogspot s1600은 s0 원본으로
    assert links == ["https://4.bp.blogspot.com/-3xp/abc/s0/MrCong.com-XIUREN-No.012-Photo-1.jpg"]
