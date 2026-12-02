"""Smoke-тесты MCP-тулзов server.py (hosted + офлайн ветки)."""

from __future__ import annotations

import pytest
import respx
from httpx import Response

from mcp_fns_calc.config import Settings
from mcp_fns_calc.server import (
    calc_vat,
    check_disqualified,
    check_selfemployed,
    get_rates,
)


@pytest.mark.asyncio
async def test_get_rates_snapshot_offline() -> None:
    result = await get_rates(fresh=False)
    assert result["mode"] == "snapshot"
    assert result["snapshot_date"] == "2026-01-01"
    assert "disclaimer" in result
    assert "cbr_key_rate_default" in result
    assert result["vat"] == {
        "standard_rate_2025": 20,
        "standard_rate_since_2026": 22,
        "effective_from": "2026-01-01",
        "reduced_rates": [0, 10],
        "usn_special_rates": [5, 7],
        "source_url": "https://www.nalog.gov.ru/new2026/",
    }


@pytest.mark.asyncio
async def test_get_rates_fresh_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_fns_calc.server as srv

    monkeypatch.setattr(
        srv,
        "_settings",
        Settings(api_base="https://api.example.test/fns-calc", token=None, timeout=5.0),
    )
    result = await get_rates(fresh=True)
    assert result["error"] == "missing_token"
    assert "get_rates(fresh=false)" in result["message_ru"]
    assert "2026-01-01" in result["message_ru"]


@pytest.mark.asyncio
async def test_check_disqualified_requires_identifier() -> None:
    result = await check_disqualified()
    assert result["error"] == "validation"


@pytest.mark.asyncio
async def test_check_selfemployed_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_fns_calc.server as srv

    monkeypatch.setattr(
        srv,
        "_settings",
        Settings(api_base="https://api.example.test/fns-calc", token=None, timeout=5.0),
    )
    result = await check_selfemployed(inn="525741209968")
    assert result["error"] == "missing_token"
    assert "уже выдан" in result["message_ru"] and "MCP_FNS_CALC_TOKEN" in result["message_ru"]
    assert "Самостоятельное размещённое подключение" in result["message_ru"]
    assert "pricing" not in result["message_ru"] and "купить" not in result["message_ru"]


@pytest.mark.asyncio
async def test_calc_vat_add_mode() -> None:
    result = await calc_vat(amount=1000.0, rate=20, mode="add")
    assert result["vat"] == 200.0


@pytest.mark.asyncio
async def test_calc_vat_does_not_infer_rate_or_mode() -> None:
    result = await calc_vat(amount=122_000)
    assert result["error"] == "validation"
    assert "включает ли сумма НДС" in result["message_ru"]
    assert not result.keys() & {"net", "vat", "gross"}


@pytest.mark.asyncio
@respx.mock
async def test_check_selfemployed_backend_401(monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_fns_calc.server as srv

    base = "https://api.example.test/fns-calc"
    monkeypatch.setattr(
        srv,
        "_settings",
        Settings(api_base=base, token="bad-key", timeout=5.0),
    )
    route = respx.post(f"{base}/v1/status/selfemployed").mock(
        return_value=Response(401, json={"detail": "unauthorized"}),
    )

    result = await check_selfemployed(inn="525741209968")
    assert result["error"] == "missing_token"
    assert route.calls.last.request.headers["X-API-Key"] == "bad-key"
    assert "get_rates(fresh=false)" in result["message_ru"]
