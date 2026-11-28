"""Offline fixtures for the newer official-directory adapters."""

import json

from app.scraping.adapters import (
    ArchStlMassTimesAdapter,
    ArlingtonGmwAdapter,
    BoiseParishWebsiteAdapter,
    BurlingtonSitemapAdapter,
    CharlestonParishSitemapAdapter,
    ChicagoPoloniaMassTimesAdapter,
    HonoluluLiturgyApiAdapter,
    LexingtonW2gmAdapter,
    ManchesterDirectoryAdapter,
    RaleighServicesAdapter,
    SavannahDirectoryAdapter,
    SeattleAosFinderAdapter,
    SiouxFallsPastorateAdapter,
    WheelingCharlestonMassTimesAdapter,
)


class FetcherStub:
    def __init__(self, pages: dict[str, str], posts: dict[str, str] | None = None) -> None:
        self.pages = pages
        self.posts = posts or {}

    def get(self, url: str, headers: dict[str, str] | None = None) -> str:
        return self.pages[url]

    def post(self, url: str, data: dict) -> str:
        return self.posts[url]


def test_archstl_mass_times_adapter():
    html = """<script>
    var results = [{"parish_name":"Test Parish",
      "address_parts":["1 Main St","St. Louis, MO 63103"],
      "url":"https://www.archstl.org/parish/test/",
      "latitude":"38.6","longitude":"-90.2",
      "mass_times":{"Sunday":[{"start_time":"10:00 am","end_time":"",
        "language":"English","location":"Church"}]}}];
    </script>
    """
    adapter = ArchStlMassTimesAdapter(FetcherStub({}), "https://www.archstl.org/join-us/mass-times/")
    adapter.BASE_URL = "https://example.org/mass-times/"
    adapter._rows = lambda _kind_id: json.loads(
        html.split("var results = ", 1)[1].split(";", 1)[0]
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "St. Louis"
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }


def test_raleigh_services_adapter():
    url = "https://dioceseofraleigh.org/services?page=0"
    html = """
    <div class="view-services"><div class="view-grouping">
      <div class="view-grouping-header"><a href="/parish/test">Test Parish</a></div>
      <table class="views-table"><caption>Weekday Mass</caption><tbody><tr>
        <td class="views-field-field-day-of-week">Wednesday</td>
        <td class="views-field-field-start-time">9:00 AM</td>
        <td class="views-field-field-language">English</td>
        <td class="views-field-field-comment">Daily</td>
      </tr></tbody></table>
      <table class="views-table"><caption>Confession</caption><tbody><tr>
        <td class="views-field-field-day-of-week">Saturday</td>
        <td class="views-field-field-start-time">4:00 PM</td>
        <td class="views-field-field-language"></td>
        <td class="views-field-field-comment"></td>
      </tr></tbody></table>
      <table class="views-table"><caption>Adoration</caption><tbody><tr>
        <td class="views-field-field-day-of-week">Friday</td>
        <td class="views-field-field-start-time">6:00 PM</td>
        <td class="views-field-field-language"></td>
        <td class="views-field-field-comment"></td>
      </tr></tbody></table>
    </div></div>
    """
    parishes = RaleighServicesAdapter(FetcherStub({url: html}), url).fetch_parishes()
    assert len(parishes) == 1
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }


def test_manchester_directory_adapter():
    list_url = "https://directory.catholicnh.org/churchsearch"
    detail_url = "https://directory.catholicnh.org/churchsearch/view/1"
    list_html = """
    <ul class="directory-listing"><li class="listing church">
      <a class="title" href="/churchsearch/view/1">Test Parish</a>
      <p class="address">1 Main St, Manchester, NH 03101</p>
    </li></ul>
    """
    detail_html = """
    <div class="directory-detail"><h2>Test Parish</h2>
      <p class="address">1 Main St, Manchester, NH 03101</p>
      <div class="service-listing"><h3>Mass Times</h3>
        <div class="service"><div class="day"><span>Saturday</span></div>
          <div class="details">4:00 pm</div></div></div>
      <div class="service-listing"><h3>Reconciliation Times</h3>
        <div class="service"><div class="day"><span>Saturday</span></div>
          <div class="details">3:00 pm</div></div></div>
      <p><strong>Eucharistic Adoration</strong><br/>Friday 6:00 pm - 7:00 pm</p>
    </div>
    """
    parishes = ManchesterDirectoryAdapter(
        FetcherStub({list_url: list_html, detail_url: detail_html}), list_url
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "Manchester"
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }


def test_charleston_parish_sitemap_adapter():
    sitemap_url = "https://directory.charlestondiocese.org/wp-sitemap-posts-parish-1.xml"
    directory_url = "https://directory.charlestondiocese.org/directories/parish-directory/"
    rest_url = "https://directory.charlestondiocese.org/wp-json/wp/v2/parish?per_page=100&page=1"
    rest_url_2 = "https://directory.charlestondiocese.org/wp-json/wp/v2/parish?per_page=100&page=2"
    detail_url = "https://directory.charlestondiocese.org/parish/test-parish/"
    pages = {
        sitemap_url: f"<urlset><url><loc>{detail_url}</loc></url></urlset>",
        directory_url: (
            "<script>window.FWP_JSON = "
            + json.dumps({
                "preload_data": {
                    "settings": {
                        "map": {
                            "locations": [{
                                "post_id": 1,
                                "position": {"lat": 35.1, "lng": -81.0},
                            }]
                        }
                    }
                }
            })
            + ";</script>"
        ),
        rest_url: '[{"id":1,"slug":"test-parish"}]',
        rest_url_2: "[]",
        detail_url: """<h1>Test Parish</h1>
          <span itemprop="streetAddress">1 Main St</span>
          <span itemprop="addressLocality">Charleston</span>
          <span itemprop="addressRegion">SC</span>
          <span itemprop="postalCode">29401</span>
          <div id="mass-times"><ul><li>Saturday: 5:00 p.m.</li></ul></div>
          <div id="confession-times"><ul><li>Saturday: 3:30 p.m.</li></ul></div>""",
    }
    parishes = CharlestonParishSitemapAdapter(FetcherStub(pages), sitemap_url).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].name == "Test Parish"
    assert parishes[0].latitude == 35.1
    assert {entry["kind"] for entry in parishes[0].entries} == {"mass", "confession"}


def test_arlington_gmw_adapter():
    ajax_url = "https://www.arlingtondiocese.org/wp-admin/admin-ajax.php"
    payload = {
        "results": [{
            "ID": 1,
            "post_title": "Test Parish",
            "lat": "38.8",
            "lng": "-77.1",
            "address": "1 Main St, Arlington, VA 22204",
            "guid": "https://www.arlingtondiocese.org/parish/test/",
        }],
        "html_results": """<div class="gmw-single-item">
          <h4 class="gmw-title"><a>Test Parish</a></h4>
          <div class="gmw-address"><p>1 Main St, Arlington, VA 22204</p></div>
          <div class="gmw-mass-time"><p class="gmw-day"><b class="day">Sat:</b>
            <span><b class="language-en">En</b>
            <span class="time">5:00 PM</span></span></p></div>
          <div class="gmw-confessions"><p class="gmw-day"><b class="day">Sat:</b>
            <span class="time">3:30 PM</span></p></div>
        </div>""",
    }
    adapter = ArlingtonGmwAdapter(FetcherStub({}, {ajax_url: json.dumps(payload)}), "")
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "Arlington"
    mass = next(entry for entry in parishes[0].entries if entry["kind"] == "mass")
    assert mass["start_minutes"] == 1020
    assert mass["language"] == "English"


def test_seattle_aos_finder_adapter():
    api_url = "https://archseattle.org/wp-json/aosFinder/v1/finder"
    detail_url = "https://archseattle.org/parish/test-parish/"
    rows = [{
        "Parish_Id": 1,
        "Parish_Slug": "test-parish",
        "Parish_DisplayName": "Test Parish",
        "Parish_Address": "1 Main St<br/>Puyallup, WA 98371",
        "Parish_Lat": "47.18",
        "Parish_Lng": "-122.29",
        "Parish_Phone": "253-555-0100",
    }]
    detail_html = """<div class="finderParishLiturgies">
      <div class="liturgy-item"><h5>Mass</h5>
        <p class="mb-1">- Sunday 9:00 am, 11:00 am</p></div>
      <div class="liturgy-item"><h5>Reconciliation</h5>
        <p class="mb-1">- Saturday 3:30 pm-4:30 pm</p></div>
      <div class="liturgy-item"><h5>Adoration of the Blessed Sacrament</h5>
        <p class="mb-1">- Tuesday 9:00 am-10:00 am</p></div>
    </div>"""
    adapter = SeattleAosFinderAdapter(
        FetcherStub({detail_url: detail_html}, {api_url: json.dumps(rows)}), ""
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].address == "1 Main St, Puyallup, WA 98371"
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }


def test_burlington_sitemap_adapter():
    sitemap_url = "https://www.vermontcatholic.org/church-sitemap.xml"
    detail_url = "https://www.vermontcatholic.org/church/test-parish/"
    detail_html = """<h1>Test Parish</h1><p>South Burlington, VT 05407</p>
    <div class="service-hours-list"><h2>Services</h2>
      <div class="service-hours-single"><h3>masses</h3>
        <table class="service-hours-table"><tr class="day">
          <td class="day-label">Saturday</td>
          <td class="day-hours"><span class="service">4:00 pm</span></td>
        </tr></table><div class="notes"></div></div>
      <div class="service-hours-single"><h3>reconciliation</h3>
        <table class="service-hours-table"><tr class="day">
          <td class="day-label">Saturday</td>
          <td class="day-hours"><span class="service">3:00 pm</span></td>
        </tr></table><div class="notes"></div></div>
      <div class="service-hours-single"><h3>adoration</h3>
        <table class="service-hours-table"><tr class="day">
          <td class="day-label">Friday</td>
          <td class="day-hours"><span class="service">1:00 pm - 2:00 pm</span></td>
        </tr></table><div class="notes"></div></div>
    </div>"""
    adapter = BurlingtonSitemapAdapter(
        FetcherStub({
            sitemap_url: f"<urlset><loc>{detail_url}</loc></urlset>",
            detail_url: detail_html,
        }),
        sitemap_url,
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }


def test_sioux_falls_pastorate_adapter():
    directory_url = "https://sfcatholic.org/parishes/"
    all_saints = "https://www.allsaintspastorate.org/"
    holy_family = "https://www.holyfamilypastorate.org/"
    holy_angels = "https://holyangelspastorate.com/worship"
    directory = f"""<a href="{all_saints}">St. John the Evangelist</a>
      <a href="{all_saints}">St. Thomas More</a>
      <a href="{all_saints}">Our Lady of Good Counsel</a>
      <a href="{all_saints}">St. Francis de Sales</a>
      <a href="{all_saints}">St. Paul</a>
      <a href="{holy_family}">St. Charles</a>
      <a href="{holy_family}">St. Mary</a>
      <a href="{holy_family}">St. Lawrence</a>
      <a href="{holy_family}">Annunciation</a>
      <a href="{holy_angels}">St. Teresa of Avila</a>
      <a href="{holy_angels}">Good Shepherd</a>
      <a href="{holy_angels}">St. Joseph</a>
      <a href="{holy_angels}">St. Peter</a>
      <a href="{holy_angels}">St. Agnes</a>
      <a href="{holy_angels}">St. Patrick</a>
      <a href="{holy_angels}">St. Teresa of Calcutta</a>"""
    all_saints_html = """<h2>MASS TIMES</h2><p>SUNDAY</p>
      <p>5:00 PM - St. John the Evangelist, Arlington</p>
      <p>8:30 AM - St. Thomas More, Brookings</p>
      <p>10:30 AM - Our Lady of Good Counsel, Elkton</p>
      <p>1:00 PM - St. Francis de Sales, Estelline</p>
      <p>6:30 PM - St. Paul, White</p>"""
    holy_family_html = """<h3>Mass Schedule</h3><p>Sunday</p>
      <p>8:00 am St. Lawrence</p><p>9:00 am St. Mary</p>
      <p>8:00 am St. Charles</p><p>5:30 pm Annunciation, Revillo</p>"""
    holy_angels_html = "<h2>Weekend Masses</h2><li>SATURDAY: 5:00 PM</li>"
    adapter = SiouxFallsPastorateAdapter(
        FetcherStub({
            directory_url: directory,
            all_saints: all_saints_html,
            holy_family: holy_family_html,
            holy_angels: holy_angels_html,
        }),
        directory_url,
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 16
    assert all(parish.entries for parish in parishes)
    assert any(parish.city == "Brookings" for parish in parishes)


def test_boise_parish_website_adapter():
    directory_url = "https://www.dioceseofboise.org/parishes"
    site_url = "https://example.org/parish"
    directory = f"""<div role="listitem"><div class="wixui-repeater__item">
      <h4>Test Parish</h4>
      CITY: Boise PRIEST: Fr. John ADDRESS: 1 Main St MAIL: PO Box 1
      PHONE: 208-555-0100 MAP: https://maps.example.org WEBSITE: {site_url}
    </div></div>"""
    site_html = """<div class="MassTimesModule"><h3>Mass Times</h3>
      <p>Sunday</p><p>9:00 AM</p></div>"""
    parishes = BoiseParishWebsiteAdapter(
        FetcherStub({directory_url: directory, site_url: site_html}), directory_url
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "Boise"
    assert parishes[0].entries[0]["start_minutes"] == 540


def test_chicago_polonia_table_adapter():
    html = """<table id="pol"><tr><th>Parish</th><th>Address</th><th>Times</th></tr>
      <tr><td>St. Test</td><td>110 Lincoln Ave. Round Lake, IL 60073 847.546.3610</td>
        <td>Sunday: 8:30 a.m. Friday: 7 p.m.</td></tr></table>"""
    parishes = ChicagoPoloniaMassTimesAdapter(
        FetcherStub({"https://polonia.archchicago.org/mass-schedules": html}),
        "https://polonia.archchicago.org/mass-schedules",
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "Round Lake"
    assert {entry["day_index"] for entry in parishes[0].entries} == {4, 6}


def test_wheeling_charleston_mass_times_adapter():
    html = """<div class="fusion-panel panel-default">
      <h4 class="panel-title">Test Parish, Charleston</h4>
      <div class="panel-collapse"><div class="panel-body">
        Mass Times<br/>Saturday<br/>5:00 p.m.<br/>Sunday<br/>9:00 a.m.
      </div></div></div>"""
    parishes = WheelingCharlestonMassTimesAdapter(
        FetcherStub({"https://dwc.org/mass-times/": html}),
        "https://dwc.org/mass-times/",
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].city == "Charleston"
    assert {entry["day_index"] for entry in parishes[0].entries} == {5, 6}


def test_honolulu_liturgy_api_adapter():
    url = "https://www.catholichawaii.org/umbraco/surface/liturgy/getLiturgies"
    payload = [{
        "id": 1, "name": "Test Parish", "lat": 21.3, "lng": -157.8,
        "pAddressCity": "Honolulu", "pAddressState": "HI",
        "pAddressStreet": "1 Main St", "pAddressZipCode": "96813",
        "url": "/parish/test", "webAddress": "https://example.org/parish",
        "LiturgyList": [{
            "liturgyStartTime": "9:00 am", "sunday": "1", "monday": "0",
            "language": "English", "notes": "",
        }],
    }]
    parishes = HonoluluLiturgyApiAdapter(
        FetcherStub({url: json.dumps(payload)}), url
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].entries[0]["day_index"] == 6
    assert parishes[0].entries[0]["start_minutes"] == 540


def test_savannah_directory_adapter():
    url = "https://diosav.org/en/parishes"
    detail_url = "https://diosav.org/en/parishes/test-parish"
    card = """<div class="fs-load-more-item" data-search="Test Parish Sunday Mass Schedule:
      Sunday 9:00 AM | Sunday 11:00 AM 31405">
      <a href="/en/parishes/test-parish"><h3>Test Parish</h3></a>
      <span class="el-meta">Savannah</span>
      <div class="fs-grid-text-1">1 Main St</div>
    </div>"""
    parishes = SavannahDirectoryAdapter(
        FetcherStub({
            url: card,
            detail_url: '<script>var map = {"lat":"32.08","lng":"-81.09"};</script>',
        }),
        url,
    ).fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].latitude == 32.08
    assert len(parishes[0].entries) == 2


def test_lexington_w2gm_adapter():
    url = "https://cdlex.org/parish-finder/"
    ajax_url = "https://cdlex.org/wp-admin/admin-ajax.php"
    html = """<article class="w2gm-listing-location" id="post-1" data-location-id="1">
      <h2>Test Parish</h2><address>1 Main St, Lexington, KY 40507</address>
      <a href="#" onclick="w2gm_show_listing(99)">Read more</a>
    </article>"""
    payload = {"listing_html": """<div class="w2gm-field-output-block-10">
      <div class="w2gm-field-content">Sunday 9:00 AM</div></div>
      <div class="w2gm-field-output-block-11">
      <div class="w2gm-field-content">Saturday 3:30 PM</div></div>
      <div class="w2gm-field-output-block-12">
      <div class="w2gm-field-content">Friday 6:00 PM</div></div>"""}
    adapter = LexingtonW2gmAdapter(
        FetcherStub({url: html}, {ajax_url: json.dumps(payload)}), url
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    assert parishes[0].external_id == "1"
    assert {entry["kind"] for entry in parishes[0].entries} == {
        "mass", "confession", "adoration"
    }
