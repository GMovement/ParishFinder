from fastapi.testclient import TestClient

from app.config import US_STATES
from app.main import app
from app.scraping.adapters import (
    ArkansasMassTimesAdapter,
    BridgeportApiDirectoryAdapter,
    EcatholicFinderAdapter,
    EmbeddedScheduleDirectoryAdapter,
    StateSeedDirectoryAdapter,
    WichitaDirectoryAdapter,
    split_address,
)
from app.scraping.state_seeds import STATE_SEEDS, StateSeed

client = TestClient(app)


class FakeFetcher:
    def __init__(self, html: str) -> None:
        self.html = html

    def get(self, _url: str) -> str:
        return self.html


class MappingFetcher:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages

    def get(self, url: str) -> str:
        return self.pages[url]


def test_split_address_handles_neighborhood_and_county():
    street, city, state, postal = split_address(
        "470, Westchester Avenue, Crestwood Gardens, City of Yonkers, "
        "Westchester County, New York, 10707, United States"
    )
    assert street == "470 Westchester Avenue"
    assert city == "Yonkers"
    assert state == "NY"
    assert postal == "10707"


def test_embedded_json_directory_adapter():
    html = """
    <div class="pf-item" data-id="42" data-lat="40.97" data-lng="-73.82"
         data-title="Test Parish"
         data-address="1 Main St, City of Yonkers, Westchester County, New York, 10707, United States"
         data-url="/places/test"
         data-schedule='[{"day":"Sunday","times":["9:00 AM","11:00 AM"]}]'></div>
    """
    adapter = EmbeddedScheduleDirectoryAdapter(FakeFetcher(html), "https://archny.org/parish-finder")
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.external_id == "42"
    assert parish.city == "Yonkers"
    assert parish.state == "NY"
    assert len(parish.entries) == 2
    assert parish.entries[0]["day_index"] == 6
    assert parish.entries[0]["start_minutes"] == 540


def test_ecatholic_finder_adapter_parses_vigil_mass():
    html = """
    <ul id="categories"><li class="category"><ul class="sites">
      <li id="99" class="site" data-latitude="32.2" data-longitude="-110.9">
        <div class="siteInfo">
          <div class="title"><div class="name">Test Parish</div>
            <a class="address">1 Main St, Tucson, AZ</a></div>
          <div class="massTimes"><ul>
            <li class="sacramentDay">
              <span class="day massModeSacramentDay SATURDAY_VIGIL">Saturday:</span>
              <span class="sacramentTime"><span class="startTime">5:00 PM</span>
                <span class="language">English</span></span>
            </li>
          </ul></div>
        </div>
      </li>
    </ul></li></ul>
    """
    adapter = EcatholicFinderAdapter(FakeFetcher(html), "https://diocesetucson.org/parishfinder")
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.external_id == "99"
    assert parish.city == "Tucson"
    assert parish.state == "AZ"
    assert len(parish.entries) == 1
    assert parish.entries[0]["kind"] == "mass"
    assert parish.entries[0]["day_index"] == 5  # vigil is grouped with Saturday
    assert parish.entries[0]["start_minutes"] == 1020


def test_wichita_directory_adapter_reads_embedded_coordinates():
    html = """
    <script>var plPlaces = [{"name":"Test Parish","address":"1 Main St, Wichita, Kansas 67202",
      "city":"Wichita","lat":"37.68","lng":"-97.33","id":11,"type":"parish"}];</script>
    <div class="info parish-info" data-id="11" data-city="Wichita">
      <div class="header"><div class="name"><h4>Test Parish</h4></div>
        <div class="address">1 Main St, Wichita, Kansas 67202</div></div>
      <div class="body"><div class="mass-times"><div class="title">Mass Times</div>
        Sunday: 10:00 am<br/>Mon/Tues/Thurs 7:30 am</div></div>
    </div>
    """
    adapter = WichitaDirectoryAdapter(
        FakeFetcher(html), "https://catholicdioceseofwichita.org/parishes/"
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.latitude == 37.68
    assert parish.longitude == -97.33
    assert len(parish.entries) == 4
    assert {entry["day_index"] for entry in parish.entries} == {0, 1, 3, 6}


def test_arkansas_mass_times_adapter_aggregates_day_tables():
    html = """
    <h3>Saturday Vigil</h3>
    <table class="table table-striped"><tr>
      <td><a href="/parishes/test-parish">Test Parish</a></td>
      <td>Little Rock</td><td>4 p.m. (English)</td></tr></table>
    <h3>Sunday</h3>
    <table class="table table-striped"><tr>
      <td><a href="/parishes/test-parish">Test Parish</a></td>
      <td>Little Rock</td><td>8 a.m.; 11 a.m.</td></tr></table>
    """
    adapter = ArkansasMassTimesAdapter(FakeFetcher(html), "https://www.dolr.org/mass-times")
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.external_id == "parishes-test-parish"
    assert parish.city == "Little Rock"
    assert len(parish.entries) == 3
    assert {entry["day_index"] for entry in parish.entries} == {5, 6}


def test_bridgeport_api_adapter_parses_schedule_payload():
    directory_url = "https://www.bridgeportdiocese.org/mass-times/"
    api_url = "https://www.bridgeportdiocese.org/wp-json/custom/v1/mass-times?parish_id=1167"
    html = """
    <a class="view-mass-times" data-id="1167"
       data-parish-name="Test Parish" data-parish-town="Bethel" href="#"></a>
    """
    payload = """{
      "mass_times": {"item-0": {"day": "Sunday", "time": "09:00", "language": "English", "notes": ""}},
      "confession": {"item-0": {"day": "Saturday", "start_time": "15:30", "end_time": "16:30", "notes": ""}},
      "adoration": {"item-0": {"day": "Thursday", "start_time": "17:00", "end_time": "", "notes": ""}}
    }"""
    adapter = BridgeportApiDirectoryAdapter(
        MappingFetcher({directory_url: html, api_url: payload}), directory_url, limit=1
    )
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.city == "Bethel"
    assert parish.latitude > 40
    kinds = {entry["kind"] for entry in parish.entries}
    assert kinds == {"mass", "confession", "adoration"}
    mass = next(entry for entry in parish.entries if entry["kind"] == "mass")
    assert mass["start_minutes"] == 540
    confession = next(entry for entry in parish.entries if entry["kind"] == "confession")
    assert confession["start_minutes"] == 930
    assert confession["end_minutes"] == 990


def test_state_seed_directory_adapter():
    seed = StateSeed(
        state="WY",
        name="St. Mary Cathedral",
        city="Cheyenne",
        address="2107 Capitol Ave, Cheyenne, WY 82001",
        source_url="https://example.org/cathedral",
        latitude=41.1400,
        longitude=-104.8200,
        diocese="Diocese of Cheyenne",
    )
    adapter = StateSeedDirectoryAdapter(FakeFetcher(""), "https://example.org", seeds=(seed,))
    parishes = adapter.fetch_parishes()
    assert len(parishes) == 1
    parish = parishes[0]
    assert parish.external_id == "state-wy"
    assert parish.city == "Cheyenne"
    assert parish.state == "WY"
    assert parish.diocese == "Diocese of Cheyenne"
    assert parish.source_url == "https://example.org/cathedral"


def test_state_seeds_cover_all_fifty_states():
    states = {seed.state for seed in STATE_SEEDS}
    assert set(US_STATES).issubset(states)
    assert len(STATE_SEEDS) == len(states)  # exactly one seed per jurisdiction
    assert "DC" in states  # bonus jurisdiction


def test_coverage_endpoint():
    response = client.get("/api/coverage")
    assert response.status_code == 200
    body = response.json()
    assert body["target_states"] == 50
    assert body["target_per_state"] == 10
    assert 0 <= body["states_covered"] <= 50
    assert 0 <= body["states_meeting_target"] <= 50
    assert isinstance(body["missing_states"], list)
    assert isinstance(body["under_target"], list)


def test_public_sources_and_admin_status():
    sources = client.get("/api/sources")
    assert sources.status_code == 200
    keys = {item["key"] for item in sources.json()}
    assert {"archmil", "archny", "tucson", "state_seed"}.issubset(keys)

    status = client.get("/api/admin/status")
    assert status.status_code == 200
    body = status.json()
    assert body["parish_count"] >= 0
    assert {item["key"] for item in body["sources"]}.issubset(keys)
