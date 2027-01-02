"""Offline tests for the Vietnam domestic price connector (GOLD_VN / SILVER_VN).

No network: parsers run against captured real fixtures + tiny synthetic snippets
(for exact-value pinning), and the connector uses an injected fetch.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from etl.contracts import FactFamily
from etl.ingestion.config import VnPriceSpec
from etl.sources.market.vn_domestic import (
    VnDomesticPriceSource,
    parse_giatieu_html,
    parse_petrolimex_json,
    parse_phuquy_silver_html,
    parse_pnj_json,
)

_FIX = Path(__file__).resolve().parents[2] / "etl" / "tests" / "fixtures" / "vn"
PNJ_JSON = (_FIX / "pnj_gold.json").read_text(encoding="utf-8")
PHUQUY_HTML = (_FIX / "phuquy_silver.html").read_text(encoding="utf-8")
GIATIEU_HTML = (_FIX / "giatieu_pepper.html").read_text(encoding="utf-8")
PETROLIMEX_JSON = (_FIX / "petrolimex_prices.json").read_text(encoding="utf-8")

GOLD_URL = "https://edge-api.pnj.io/ecom-frontend/v1/get-gold-price"
SILVER_URL = "https://giabac.phuquygroup.vn/PhuQuyPrice/SilverPricePartial"
PEPPER_URL = "https://giatieu.com/gia-tieu-hom-nay/"
FUEL_URL = "https://portals.petrolimex.com.vn/~apis/portals/cms.item/search?x-request=..."
TODAY = date(2026, 6, 29)


# ── parser: PNJ gold JSON ────────────────────────────────────────────────────
def test_pnj_json_exact_value_synthetic() -> None:
    raw = '{"data":[{"masp":"SJC","tensp":"Vàng miếng SJC","giaban":14850,"giamua":14550}]}'
    assert parse_pnj_json(raw, "SJC") == 14850.0
    assert parse_pnj_json(raw, "sjc") == 14850.0  # case-insensitive masp
    assert parse_pnj_json(raw, "N24K") is None  # absent product


def test_pnj_json_real_fixture() -> None:
    for key in ("SJC", "N24K"):
        v = parse_pnj_json(PNJ_JSON, key)
        assert v is not None and v > 0


# ── parser: Phú Quý silver HTML ──────────────────────────────────────────────
def test_phuquy_html_picks_sell_column_synthetic() -> None:
    raw = (
        "<tr><td class='col-product'>BẠC MIẾNG PH&#218; QU&#221; 999 1 LƯỢNG</td>"
        "<td>Vnđ/Lượng</td><td>2,245,000</td><td>2,314,000</td></tr>"
    )
    # GIÁ BÁN RA (sell) is the last numeric cell, NOT the buy price
    assert parse_phuquy_silver_html(raw, "BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG") == 2314000.0


def test_phuquy_html_real_fixture_and_edge_cases() -> None:
    assert parse_phuquy_silver_html(PHUQUY_HTML, "BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG") == 2314000.0
    # the "BẠC 999 (MIẾNG...)" row has a non-numeric '_' sell → no usable price
    assert parse_phuquy_silver_html(PHUQUY_HTML, "BẠC 999 (MIẾNG - THANH - THỎI)") is None
    assert parse_phuquy_silver_html(PHUQUY_HTML, "KHÔNG TỒN TẠI") is None


# ── parser: giá tiêu domestic HTML ───────────────────────────────────────────
def test_giatieu_html_average_and_region_synthetic() -> None:
    raw = (
        "<h1>Giá tiêu hôm nay</h1><p>trung bình <b>139,200</b> VNĐ/kg</p>"
        "<table><tr><td>Đắk Lắk</td><td>140,000</td><td>0</td></tr>"
        "<tr><td>Gia Lai</td><td>138,000</td><td>0</td></tr></table>"
    )
    assert parse_giatieu_html(raw, "TRUNG_BINH") == 139200.0  # headline average (tags stripped)
    assert parse_giatieu_html(raw, "AVG") == 139200.0  # alias
    assert parse_giatieu_html(raw, "Đắk Lắk") == 140000.0  # region label → its price
    assert parse_giatieu_html(raw, "KHÔNG CÓ") is None  # absent key


def test_giatieu_html_real_fixture() -> None:
    assert parse_giatieu_html(GIATIEU_HTML, "TRUNG_BINH") == 139200.0
    assert parse_giatieu_html(GIATIEU_HTML, "Đắk Lắk") == 140000.0
    assert parse_giatieu_html(GIATIEU_HTML, "Đắk Nông") == 141000.0


# ── parser: Petrolimex retail fuel-board JSON ────────────────────────────────
def test_petrolimex_json_exact_value_synthetic() -> None:
    raw = (
        '{"Objects":[{"Title":"DO 0,05S-II","EnglishTitle":"DO 0.05S-II",'
        '"Zone1Price":21740,"Zone2Price":22170}]}'
    )
    assert parse_petrolimex_json(raw, "DO 0,05S-II") == 21740.0  # Zone 1, not Zone 2
    assert parse_petrolimex_json(raw, "do 0,05s-ii") == 21740.0  # case-insensitive title
    assert parse_petrolimex_json(raw, "DO 0.05S-II") == 21740.0  # EnglishTitle also matches
    assert parse_petrolimex_json(raw, "DO 0,001S-V") is None  # absent product
    assert parse_petrolimex_json('{"Objects":[{"Title":"X","Zone1Price":null}]}', "X") is None


def test_petrolimex_json_real_fixture() -> None:
    assert parse_petrolimex_json(PETROLIMEX_JSON, "DO 0,05S-II") == 21740.0
    assert parse_petrolimex_json(PETROLIMEX_JSON, "DO 0,001S-V") == 23840.0
    assert parse_petrolimex_json(PETROLIMEX_JSON, "KHÔNG TỒN TẠI") is None


# ── connector: collect() with injected fetch ─────────────────────────────────
def _specs() -> list[VnPriceSpec]:
    return [
        VnPriceSpec("GOLD_VN", "PNJ_SJC", "PNJ", "pnj_json", GOLD_URL, "SJC", "VND", 0),
        VnPriceSpec("GOLD_VN", "PNJ_NHAN9999", "PNJ", "pnj_json", GOLD_URL, "N24K", "VND", 0),
        VnPriceSpec(
            "SILVER_VN", "PQ_BAC_MIENG999", "PHU_QUY", "phuquy_silver_html", SILVER_URL,
            "BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG", "VND", 0,
        ),
    ]


def _fetch(url: str) -> str:
    return PNJ_JSON if url == GOLD_URL else PHUQUY_HTML


def test_collect_yields_one_record_per_instrument() -> None:
    recs = list(VnDomesticPriceSource(_specs(), today=TODAY, fetch=_fetch).collect())
    assert len(recs) == 3
    by_inst = {r.instrument_code: r for r in recs}
    assert set(by_inst) == {"PNJ_SJC", "PNJ_NHAN9999", "PQ_BAC_MIENG999"}
    silver = by_inst["PQ_BAC_MIENG999"]
    assert silver.commodity_code == "SILVER_VN"
    assert silver.family == FactFamily.price_daily
    assert silver.currency == "VND"
    assert silver.value == 2314000.0
    assert silver.observation_date == TODAY
    assert silver.release_date == TODAY + timedelta(days=0)
    assert silver.data_source_code == "PHU_QUY"
    for r in recs:  # every recorded price is positive
        assert r.value > 0


def test_collect_is_fail_soft_on_fetch_error() -> None:
    def boom(url: str) -> str:
        raise OSError("network down")

    recs = list(VnDomesticPriceSource(_specs(), today=TODAY, fetch=boom).collect())
    assert recs == []  # no crash, no records


def test_collect_rejects_non_finite_prices() -> None:
    """`json.loads` accepts bare NaN/Infinity, and neither compares `<= 0` — a garbled
    feed row must never reach fact_price_daily. A NaN there is unrecoverable in place:
    NaN != NaN makes every later replay of the same payload a false `conflict`, which
    blocks and rolls back the whole write batch."""
    spec = [VnPriceSpec("GOLD_VN", "PNJ_SJC", "PNJ", "pnj_json", GOLD_URL, "SJC", "VND", 0)]
    for token in ("NaN", "Infinity", "-Infinity"):
        garbled = f'{{"data":[{{"masp":"SJC","giaban":{token}}}]}}'
        recs = list(
            VnDomesticPriceSource(spec, today=TODAY, fetch=lambda _u, g=garbled: g).collect()
        )
        assert recs == [], f"{token} leaked into a price record"
    # a healthy payload through the same path still yields its record
    ok = list(VnDomesticPriceSource(spec, today=TODAY, fetch=_fetch).collect())
    assert len(ok) == 1 and ok[0].value > 0


def test_collect_skips_unknown_parser_format() -> None:
    bad = [VnPriceSpec("X_VN", "X", "PNJ", "no_such_format", GOLD_URL, "SJC", "VND", 0)]
    assert list(VnDomesticPriceSource(bad, today=TODAY, fetch=_fetch).collect()) == []


def test_collect_diesel_zone1_prices() -> None:
    specs = [
        VnPriceSpec("DIESEL_VN", "PLX_DO_005S", "PETROLIMEX", "petrolimex_json", FUEL_URL, "DO 0,05S-II", "VND", 0),
        VnPriceSpec("DIESEL_VN", "PLX_DO_0001S", "PETROLIMEX", "petrolimex_json", FUEL_URL, "DO 0,001S-V", "VND", 0),
    ]
    recs = list(VnDomesticPriceSource(specs, today=TODAY, fetch=lambda _u: PETROLIMEX_JSON).collect())
    assert len(recs) == 2
    by_inst = {r.instrument_code: r for r in recs}
    assert by_inst["PLX_DO_005S"].value == 21740.0  # Zone 1 sell price, VNĐ/lít
    assert by_inst["PLX_DO_0001S"].value == 23840.0
    for r in recs:
        assert r.commodity_code == "DIESEL_VN" and r.family == FactFamily.price_daily
        assert r.currency == "VND" and r.observation_date == TODAY
        assert r.data_source_code == "PETROLIMEX"


def test_source_record_id_fits_provenance_column() -> None:
    """A very long endpoint URL (e.g. a base64-encoded API query) must not blow the
    200-char ``source_record_id`` column; short URLs keep the raw-URL format so
    already-written record ids stay stable (idempotent re-runs)."""
    long_url = FUEL_URL[:-3] + "x-request=" + "e" * 500
    specs = [
        VnPriceSpec("DIESEL_VN", "PLX_DO_005S", "PETROLIMEX", "petrolimex_json", long_url, "DO 0,05S-II", "VND", 0),
        VnPriceSpec("GOLD_VN", "PNJ_SJC", "PNJ", "pnj_json", GOLD_URL, "SJC", "VND", 0),
    ]

    def fetch(url: str) -> str:
        return PNJ_JSON if url == GOLD_URL else PETROLIMEX_JSON

    recs = {r.instrument_code: r for r in VnDomesticPriceSource(specs, today=TODAY, fetch=fetch).collect()}
    diesel_id, gold_id = recs["PLX_DO_005S"].source_record_id, recs["PNJ_SJC"].source_record_id
    assert diesel_id is not None and len(diesel_id) <= 200
    assert "sha256:" in diesel_id and long_url not in diesel_id
    # deterministic: same spec ⇒ same id on every run
    rerun = {r.instrument_code: r for r in VnDomesticPriceSource(specs, today=TODAY, fetch=fetch).collect()}
    assert rerun["PLX_DO_005S"].source_record_id == diesel_id
    # short URLs keep the legacy raw-URL origin format
    assert gold_id == f"PNJ:{GOLD_URL}#SJC:{TODAY.isoformat()}"


def test_collect_pepper_domestic_average() -> None:
    spec = [VnPriceSpec("PEPPER_VN", "GIATIEU_TB", "GIATIEU", "giatieu_html", PEPPER_URL, "TRUNG_BINH", "VND", 0)]
    recs = list(VnDomesticPriceSource(spec, today=TODAY, fetch=lambda _u: GIATIEU_HTML).collect())
    assert len(recs) == 1
    r = recs[0]
    assert r.commodity_code == "PEPPER_VN" and r.instrument_code == "GIATIEU_TB"
    assert r.family == FactFamily.price_daily and r.currency == "VND"
    assert r.value == 139200.0  # today's headline average, VNĐ/kg, as published
    assert r.observation_date == TODAY and r.data_source_code == "GIATIEU"


# ── VNAppMob historical SJC source (VN-PRICE-2A) ─────────────────────────────

from etl.ingestion.config import VnHistorySpec  # noqa: E402
from etl.sources.market.vn_domestic import (  # noqa: E402
    VnAppMobGoldSource,
    _day_chunks,
    parse_vnappmob_gold,
)

VNAPPMOB_JSON = (_FIX / "vnappmob_sjc.json").read_text(encoding="utf-8")
KEY_URL = "https://vapi.vnappmob.com/api/request_api_key?scope=gold"
DATA_URL = "https://vapi.vnappmob.com/api/v2/gold/sjc"
_TOKEN = "eyJSECRET.jwt.TOKEN_must_not_leak"  # sentinel; must never appear in output


def _vnappmob_spec() -> VnHistorySpec:
    return VnHistorySpec("GOLD_VN", "VNAPPMOB_SJC_1L", "VNAPPMOB", "vnappmob_gold",
                         KEY_URL, DATA_URL, "sell_1l", "buy_1l", "VND", 1, 300)


def test_vnappmob_parse_sell_buy_and_date() -> None:
    rows = parse_vnappmob_gold(VNAPPMOB_JSON, "sell_1l", "buy_1l")
    assert len(rows) >= 10
    for r in rows:
        assert isinstance(r["date"], date) and r["sell"] > 0 and (r["buy"] is None or r["buy"] > 0)
    # exact-value pin on a tiny synthetic row (unix 1781143207 → 2026-06-11 UTC)
    syn = '{"results":[{"datetime":"1781143207","sell_1l":"136000000.0","buy_1l":"131000000.0"}]}'
    got = parse_vnappmob_gold(syn, "sell_1l", "buy_1l")
    assert got == [{"date": date(2026, 6, 11), "sell": 136000000.0, "buy": 131000000.0}]


def test_vnappmob_parse_fail_soft_empty_and_malformed() -> None:
    assert parse_vnappmob_gold('{"results":[]}', "sell_1l", "buy_1l") == []
    assert parse_vnappmob_gold('{"results":[{"sell_1l":"1"}]}', "sell_1l", "buy_1l") == []  # no datetime → skip
    assert parse_vnappmob_gold('{"results":[{"datetime":"1781143207","sell_1l":"-5"}]}', "sell_1l", "buy_1l") == []
    # bare NaN/Infinity survive json.loads and do NOT compare `<= 0` — must still be dropped
    nan_sell = '{"results":[{"datetime":"1781143207","sell_1l":NaN,"buy_1l":"131000000.0"}]}'
    assert parse_vnappmob_gold(nan_sell, "sell_1l", "buy_1l") == []
    inf_buy = '{"results":[{"datetime":"1781143207","sell_1l":"136000000.0","buy_1l":Infinity}]}'
    assert parse_vnappmob_gold(inf_buy, "sell_1l", "buy_1l") == [
        {"date": date(2026, 6, 11), "sell": 136000000.0, "buy": None}
    ]


def test_day_chunks_builds_bounded_windows() -> None:
    lo, hi = 1_000_000, 1_000_000 + 500 * 86400
    chunks = _day_chunks(lo, hi, 300)
    assert len(chunks) == 2 and chunks[0][0] == lo and chunks[-1][1] == hi
    assert all((b - a) <= 300 * 86400 for a, b in chunks)


def test_vnappmob_collect_maps_records_and_uses_key() -> None:
    seen_key = {}

    def fetch(data_url: str, key: str, ts_from: int, ts_to: int) -> str:
        seen_key["key"] = key  # the key IS used as the header arg…
        return VNAPPMOB_JSON

    recs = list(
        VnAppMobGoldSource([_vnappmob_spec()], date_from=1_000_000, date_to=1_000_000 + 30 * 86400,
                           fetch=fetch, mint_key=lambda url: _TOKEN).collect()
    )
    assert len(recs) >= 10
    r = recs[0]
    assert r.commodity_code == "GOLD_VN" and r.instrument_code == "VNAPPMOB_SJC_1L"
    assert r.data_source_code == "VNAPPMOB" and r.currency == "VND" and r.value > 0
    assert r.family == FactFamily.price_daily and isinstance(r.observation_date, date)
    assert seen_key["key"] == _TOKEN  # key was passed to the fetch header


def test_vnappmob_token_never_leaks_into_records() -> None:
    recs = list(
        VnAppMobGoldSource([_vnappmob_spec()], date_from=1_000_000, date_to=1_000_000 + 30 * 86400,
                           fetch=lambda du, k, a, b: VNAPPMOB_JSON, mint_key=lambda url: _TOKEN).collect()
    )
    blob = "".join(str(vars(r)) for r in recs)  # every field of every record
    assert _TOKEN not in blob and "eyJSECRET" not in blob


def test_vnappmob_fail_closed_on_bad_key() -> None:
    def boom_key(url: str) -> str:
        raise OSError("key endpoint down")

    recs = list(VnAppMobGoldSource([_vnappmob_spec()], date_from=1, date_to=2,
                                   fetch=lambda du, k, a, b: VNAPPMOB_JSON, mint_key=boom_key).collect())
    assert recs == []  # no key ⇒ skip, no crash


# ── regression: sell cell read by position; wrong-shape JSON is fail-soft ────
import pytest  # noqa: E402

_SILVER_KEY = "BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG"


@pytest.mark.parametrize("sell", ["_", "0", "", "-"])
def test_phuquy_blank_sell_never_falls_back_to_buy(sell: str) -> None:
    """A blank sell must yield None — NOT the buy price sitting in the cell before it."""
    raw = f"<tr><td>{_SILVER_KEY}</td><td>Vnđ/Lượng</td><td>2,245,000</td><td>{sell}</td></tr>"
    assert parse_phuquy_silver_html(raw, _SILVER_KEY) is None
    spec = [VnPriceSpec("SILVER_VN", "PQ_BAC_MIENG999", "PHU_QUY", "phuquy_silver_html", SILVER_URL,
                        _SILVER_KEY, "VND", 0)]
    assert list(VnDomesticPriceSource(spec, today=TODAY, fetch=lambda url: raw).collect()) == []


def test_phuquy_row_without_sell_column_is_none() -> None:
    raw = f"<tr><td>{_SILVER_KEY}</td><td>Vnđ/Lượng</td><td>2,245,000</td></tr>"
    assert parse_phuquy_silver_html(raw, _SILVER_KEY) is None


@pytest.mark.parametrize("body", ["[]", "null", '"Service Unavailable"', '{"data":[null]}', '{"data":"x"}'])
def test_collect_wrong_shape_json_does_not_drop_other_endpoints(body: str) -> None:
    """One endpoint answering with valid-but-wrong-shape JSON must cost only ITS price."""

    def fetch(url: str) -> str:
        return body if url == GOLD_URL else PHUQUY_HTML

    recs = list(VnDomesticPriceSource(_specs(), today=TODAY, fetch=fetch).collect())
    assert [r.instrument_code for r in recs] == ["PQ_BAC_MIENG999"]


@pytest.mark.parametrize("body", ["[]", "null", '{"Objects":[null]}', '{"Objects":{"a":1}}'])
def test_collect_wrong_shape_fuel_json_keeps_gold_and_silver(body: str) -> None:
    specs = [*_specs(), VnPriceSpec("DIESEL_VN", "PLX_DO_005S", "PETROLIMEX", "petrolimex_json", FUEL_URL,
                                    "DO 0,05S-II", "VND", 0)]

    def fetch(url: str) -> str:
        return body if url == FUEL_URL else _fetch(url)

    recs = list(VnDomesticPriceSource(specs, today=TODAY, fetch=fetch).collect())
    assert {r.instrument_code for r in recs} == {"PNJ_SJC", "PNJ_NHAN9999", "PQ_BAC_MIENG999"}


@pytest.mark.parametrize("body", ["[]", "null", '"oops"'])
def test_vnappmob_wrong_shape_chunk_is_skipped_not_fatal(body: str) -> None:
    recs = list(
        VnAppMobGoldSource([_vnappmob_spec()], date_from=1_000_000, date_to=1_000_000 + 30 * 86400,
                           fetch=lambda *a: body, mint_key=lambda url: _TOKEN).collect()
    )
    assert recs == []


def test_collect_truncated_body_keeps_other_endpoints() -> None:
    from http.client import IncompleteRead

    specs = _specs()

    def fetch(url: str) -> str:
        if url == specs[0].url:
            raise IncompleteRead(b"{")
        return _fetch(url)

    kept = {r.instrument_code for r in VnDomesticPriceSource(specs, fetch=fetch, today=date(2026, 6, 30)).collect()}
    expected = {s.instrument_code for s in specs if s.url != specs[0].url}
    assert expected and kept == expected
