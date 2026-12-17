"""币安 U 本位永续账户持仓模式与保证金模式设置测试。"""

import pytest

from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter


def _make_adapter(handler) -> BinanceFuturesAdapter:
    ad = BinanceFuturesAdapter("crypto_key", "crypto_secret")
    ad._signed_request = handler
    return ad


def test_single_side_already_active_skips_position_side_post():
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": False}
        if (method, path) == ("GET", "/fapi/v1/multiAssetsMargin"):
            return {"multiAssetsMargin": False}
        return {}

    ad = _make_adapter(handler)
    ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="CROSSED")

    assert ("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"}) not in calls
    assert calls == [
        ("GET", "/fapi/v1/positionSide/dual", None),
        ("GET", "/fapi/v2/positionRisk", {"symbol": "SOLUSDT"}),
        ("GET", "/fapi/v1/multiAssetsMargin", None),
        ("POST", "/fapi/v1/marginType", {"symbol": "SOLUSDT", "marginType": "CROSSED"}),
        ("POST", "/fapi/v1/leverage", {"symbol": "SOLUSDT", "leverage": 5}),
    ]


@pytest.mark.parametrize("post_side_effect", [None, BinanceAPIError(-4059, "No need to change position side.")])
def test_dual_side_switches_to_one_way_or_allows_4059(post_side_effect):
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": True}
        if (method, path) == ("POST", "/fapi/v1/positionSide/dual"):
            if post_side_effect is not None:
                raise post_side_effect
            return {}
        if (method, path) == ("GET", "/fapi/v1/multiAssetsMargin"):
            return {"multiAssetsMargin": False}
        return {}

    ad = _make_adapter(handler)
    ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="CROSSED")

    assert ("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"}) in calls
    assert ("POST", "/fapi/v1/leverage", {"symbol": "SOLUSDT", "leverage": 5}) in calls


def test_dual_side_4067_blocks_entry():
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": True}
        if (method, path) == ("POST", "/fapi/v1/positionSide/dual"):
            raise BinanceAPIError(-4067, "Position side cannot be changed if there exists open orders.")
        return {}

    ad = _make_adapter(handler)
    with pytest.raises(BinanceAPIError, match="-4067"):
        ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="CROSSED")

    assert calls == [
        ("GET", "/fapi/v1/positionSide/dual", None),
        ("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"}),
    ]


@pytest.mark.parametrize("payload", [{}, None, {"dualSidePosition": "false"}, {"dualSidePosition": 0}])
def test_invalid_dual_side_response_fails_closed(payload):
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        return payload

    ad = _make_adapter(handler)
    with pytest.raises(ValueError, match="持仓模式响应异常"):
        ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="CROSSED")

    assert calls == [("GET", "/fapi/v1/positionSide/dual", None)]


def test_multi_assets_margin_crossed_skips_margin_type_post():
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": False}
        if (method, path) == ("GET", "/fapi/v1/multiAssetsMargin"):
            return {"multiAssetsMargin": True}
        return {}

    ad = _make_adapter(handler)
    ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="crossed")

    assert calls == [
        ("GET", "/fapi/v1/positionSide/dual", None),
        ("GET", "/fapi/v2/positionRisk", {"symbol": "SOLUSDT"}),
        ("GET", "/fapi/v1/multiAssetsMargin", None),
        ("POST", "/fapi/v1/leverage", {"symbol": "SOLUSDT", "leverage": 5}),
    ]


@pytest.mark.parametrize("multi_error", [True, False])
@pytest.mark.parametrize("err_code", [-4046, -4168])
def test_margin_type_allows_4046_and_crossed_4168(multi_error, err_code):
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": False}
        if (method, path) == ("GET", "/fapi/v1/multiAssetsMargin"):
            if multi_error:
                raise RuntimeError("network timeout")
            return {"multiAssetsMargin": False}
        if (method, path) == ("POST", "/fapi/v1/marginType"):
            raise BinanceAPIError(err_code, "margin type notice")
        return {}

    ad = _make_adapter(handler)
    ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type="CROSSED")

    assert ("POST", "/fapi/v1/leverage", {"symbol": "SOLUSDT", "leverage": 5}) in calls


@pytest.mark.parametrize("margin_type,err_code", [("ISOLATED", -4168), ("CROSSED", -4047)])
def test_margin_type_unexpected_errors_raise(margin_type, err_code):
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v1/positionSide/dual"):
            return {"dualSidePosition": False}
        if (method, path) == ("GET", "/fapi/v1/multiAssetsMargin"):
            return {"multiAssetsMargin": False}
        if (method, path) == ("POST", "/fapi/v1/marginType"):
            raise BinanceAPIError(err_code, "margin error")
        return {}

    ad = _make_adapter(handler)
    with pytest.raises(BinanceAPIError) as exc_info:
        ad.ensure_account_settings("SOLUSDT", leverage=5, margin_type=margin_type)
    assert exc_info.value.code == err_code
    assert not any(c[1] == "/fapi/v1/leverage" for c in calls)


@pytest.mark.parametrize("margin,target,leverage,posts", [
    ("cross", "CROSSED", "5", []),
    ("isolated", "ISOLATED", 5, []),
    ("cross", "ISOLATED", "3", ["marginType", "leverage"]),
    ("isolated", "CROSSED", "5", ["marginType"]),
    ("cross", "CROSSED", "3", ["leverage"]),
])
def test_settings_only_write_differences(margin, target, leverage, posts):
    writes = []

    def handler(method, path, params=None):
        if method == "POST":
            writes.append(path.rsplit("/", 1)[1])
        elif path.endswith("positionRisk"):
            assert params == {"symbol": "SOLUSDT"}
            return [dict(symbol="SOLUSDT", marginType=margin, leverage=leverage)]
        return {"dualSidePosition": False, "multiAssetsMargin": False}

    _make_adapter(handler).ensure_account_settings("SOLUSDT", 5, target)
    assert writes == posts


def test_position_risk_timeout_falls_back_to_both_writes():
    calls = []

    def handler(method, path, params=None):
        calls.append((method, path, params))
        if (method, path) == ("GET", "/fapi/v2/positionRisk"):
            raise TimeoutError("预检超时")
        return {"dualSidePosition": False, "multiAssetsMargin": False}

    _make_adapter(handler).ensure_account_settings("SOLUSDT", 5, "CROSSED")
    assert calls.count(("GET", "/fapi/v2/positionRisk", {"symbol": "SOLUSDT"})) == 1
    assert [call for call in calls if call[0] == "POST"] == [
        ("POST", "/fapi/v1/marginType", {"symbol": "SOLUSDT", "marginType": "CROSSED"}),
        ("POST", "/fapi/v1/leverage", {"symbol": "SOLUSDT", "leverage": 5}),
    ]
