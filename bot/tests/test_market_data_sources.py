"""官方行情源（Twelve Data + 美联储 FRED VIXCLS）解析与容灾单元测试。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from bot.data.market_data import DataIntegrityError, MarketDataFetcher


def _mock_resp(status_code: int = 200, json_data=None, text: str = ""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.text = text
    resp.raise_for_status.return_value = None
    return resp


def test_twelvedata_parsing_and_symbol_normalization(tmp_path):
    fetcher = MarketDataFetcher(
        cache_dir=str(tmp_path),
        provider="auto",
        twelvedata_api_key="demo-key",
        twelvedata_rpm=100,
    )
    called_params = {}

    def fake_get(url, params=None, timeout=None):
        called_params.update(params or {})
        return _mock_resp(
            json_data={
                "status": "ok",
                "values": [
                    {"datetime": "2026-12-04", "open": "580", "high": "590", "low": "578", "close": "586.3", "volume": "123456"},
                    {"datetime": "2026-12-03", "open": "575", "high": "582", "low": "570", "close": "580.0", "volume": ""},
                ],
            }
        )

    fetcher.session.get = fake_get
    bars, note = fetcher.fetch_and_validate("BRK-B", "brk-b.us")
    assert called_params["symbol"] == "BRK.B"
    assert note == "TwelveData官方API通过"
    assert len(bars) == 2
    assert bars[0].date_str == "2026-12-03"
    assert bars[0].volume == 0.0
    assert bars[1].date_str == "2026-12-04"
    assert bars[1].close == pytest.approx(586.3)
    assert (tmp_path / "BRK-B_1d.csv").exists()


def test_fred_vix_parsing_and_fallback(tmp_path):
    fetcher = MarketDataFetcher(
        cache_dir=str(tmp_path),
        provider="auto",
        twelvedata_api_key="demo-key",
        twelvedata_rpm=100,
    )
    fred_csv = (
        "observation_date,VIXCLS\n"
        "2026-12-02,15.10\n"
        "2026-12-03,.\n"
        "2026-12-04,14.25\n"
    )

    called_urls = []
    called_headers = []

    def fake_get(url, params=None, headers=None, timeout=None):
        called_urls.append(url)
        called_headers.append(headers or {})
        if "fred.stlouisfed.org" in url:
            return _mock_resp(text=fred_csv)
        raise AssertionError(f"Unexpected URL: {url}")

    fetcher.session.get = fake_get
    bars, note = fetcher.fetch_and_validate("^VIX", "", strict_vix_range=True)
    assert any("cosd=" in u for u in called_urls)
    assert called_headers and called_headers[0].get("User-Agent") == "SOP-US-v4-Bot/1.0"
    assert len(bars) == 2
    assert bars[0].date_str == "2026-12-02"
    assert bars[1].date_str == "2026-12-04"
    assert bars[1].close == pytest.approx(14.25)
    assert "FRED:14.25" in note


def test_twelvedata_error_redacts_api_key(tmp_path):
    secret = "super_secret_td_key_12345"
    fetcher = MarketDataFetcher(
        cache_dir=str(tmp_path),
        provider="auto",
        twelvedata_api_key=secret,
        twelvedata_rpm=100,
    )
    fetcher.session.get = lambda url, params=None, timeout=None: _mock_resp(status_code=404)
    with pytest.raises(RuntimeError) as exc_info:
        fetcher.fetch_twelvedata_daily("VIX")
    assert secret not in str(exc_info.value)
    assert "HTTP 404" in str(exc_info.value)


def test_vix_out_of_range_raises(tmp_path):
    fetcher = MarketDataFetcher(
        cache_dir=str(tmp_path),
        provider="auto",
        twelvedata_api_key="",
    )
    fetcher.session.get = lambda url, params=None, headers=None, timeout=None: _mock_resp(
        text="DATE,VIXCLS\n2026-12-04,2.0\n"
    )
    with pytest.raises(DataIntegrityError):
        fetcher.fetch_and_validate("^VIX", "", strict_vix_range=True)
