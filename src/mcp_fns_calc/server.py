"""FastMCP entrypoint для atomno-mcp-fns-calc (тонкий клиент).

Локальные тулзы (без токена, офлайн, детерминированно): calc_vat, calc_usn,
calc_insurance_ip, calc_ndfl, calc_patent, calc_penalty, get_rates (снапшот).
Серверные инструменты по ранее выданному MCP_FNS_CALC_TOKEN: check_selfemployed,
check_ip_status, check_disqualified, check_account_block, check_tax_arrears
и доступ к серверному справочнику через get_rates(fresh=True).
"""

from __future__ import annotations

import argparse
import asyncio
import atexit
import logging
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import Field

from . import __version__, calculators, rates
from .client import FnsCalcClient
from .config import Settings
from .errors import BackendError, FnsCalcError
from .person_notice import attach_disqualified_notice

logger = logging.getLogger("mcp_fns_calc")

mcp: FastMCP = FastMCP(
    name="atomno-mcp-fns-calc",
    version=__version__,
    instructions=(
        "Локальные калькуляторы НДС, УСН, взносов ИП, НДФЛ, патента и пеней "
        "работают без ключа. get_rates(fresh=false) возвращает встроенный "
        f"справочник от {rates.SNAPSHOT_DATE}. Ставки на дату операции "
        "проверяйте по официальным источникам. Для расчёта НДС уточните ставку "
        "и входит ли НДС в исходную сумму, если это неизвестно. "
        "Если вам ранее выдали ключ для серверных проверок фискальных статусов "
        "или серверного справочника, задайте его в MCP_FNS_CALC_TOKEN. "
        "Самостоятельное размещённое подключение к этим проверкам не подтверждено."
    ),
)

_client: FnsCalcClient | None = None
_client_lock = asyncio.Lock()
_settings = Settings.from_env()


async def _get_client() -> FnsCalcClient:
    global _client
    if _client is not None:
        return _client
    async with _client_lock:
        if _client is None:
            _client = FnsCalcClient(_settings)
            atexit.register(_close_client_atexit)
    assert _client is not None
    return _client


def _close_client_atexit() -> None:
    if _client is None:
        return
    try:
        asyncio.run(_client.aclose())
    except RuntimeError:
        pass


def _no_token_hint() -> dict[str, Any]:
    return {
        "error": "missing_token",
        "message_ru": (
            "Серверная проверка или запрос справочника требует действующий ключ. "
            "Если ключ уже выдан для этих методов, задайте его в MCP_FNS_CALC_TOKEN. "
            "Самостоятельное размещённое подключение к этим проверкам не подтверждено. "
            "Без ключа доступны локальные калькуляторы и get_rates(fresh=false), "
            f"встроенный справочник от {rates.SNAPSHOT_DATE}. "
            "Ставки на дату операции проверяйте по официальным источникам."
        ),
        "disclaimer": rates.DISCLAIMER,
    }


async def _hosted_call(name: str, coro_factory) -> dict[str, Any]:
    if not _settings.has_token:
        return _no_token_hint()
    try:
        result = await coro_factory()
        result.setdefault("disclaimer", rates.DISCLAIMER)
        return result
    except BackendError as exc:
        if exc.status_code == 401:
            return _no_token_hint()
        logger.warning("%s backend %s: %s", name, exc.status_code, exc.detail)
        return {"error": "backend_error", "status": exc.status_code, "message": exc.detail}
    except FnsCalcError as exc:
        logger.warning("%s failed: %s", name, exc)
        return {"error": "unavailable", "message": str(exc)}


# ============================ КАЛЬКУЛЯТОРЫ (офлайн) ============================

@mcp.tool(annotations={"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False})
async def calc_vat(
    amount: Annotated[
        float, Field(ge=0, allow_inf_nan=False, description="Сумма в рублях без НДС для add, с НДС для extract.")
    ],
    rate: Annotated[
        float | None,
        Field(
            description="Явная ставка в процентах. Основная с 01.01.2026 — 22%, историческая — 20%, другие — 10, 0, 5 и 7%.",
            examples=[22, 20, 10, 0, 5, 7],
        ),
    ] = None,
    mode: Annotated[
        Literal["add", "extract"] | None,
        Field(description="add начисляет НДС на сумму без налога. extract выделяет его из суммы с НДС."),
    ] = None,
) -> dict[str, Any]:
    """Рассчитать НДС по одной известной ставке и вернуть сумму без налога, НДС и итог.

    Используйте add, если исходная сумма без НДС, и extract, если НДС уже включён.
    Уточните у пользователя ставку и состав суммы, если они не указаны.
    Для выбора применимой ставки учитывайте дату и вид операции. Офлайн get_rates
    показывает переход основной ставки с 20% в 2025 году на 22% с 01.01.2026.

    Пример: amount=122000, rate=22, mode=extract → net=100000, vat=22000.
    Для сумм с разными ставками выполняйте расчёт по каждой части отдельно.
    Инструмент работает офлайн, без ключа и побочных эффектов.
    """
    return calculators.calc_vat(amount, rate, mode)


@mcp.tool
async def calc_usn(
    income: Annotated[float, Field(ge=0, description="Доход за период.")],
    obj: Annotated[str, Field(default="income", description="income (6%) или income_minus_expense (15%).", pattern="^(income|income_minus_expense)$")] = "income",
    expenses: Annotated[float, Field(default=0, ge=0, description="Расходы (для income_minus_expense).")] = 0,
    rate: Annotated[float | None, Field(default=None, description="Региональная ставка, если отличается от базовой.")] = None,
    contributions_paid: Annotated[float, Field(default=0, ge=0, description="Уплаченные страховые взносы (для объекта income).")] = 0,
    has_employees: Annotated[bool, Field(default=False, description="Есть работники (ограничивает вычет взносов 50%).")] = False,
    advances_paid: Annotated[float, Field(default=0, ge=0, description="Ранее уплаченные авансовые платежи.")] = 0,
) -> dict[str, Any]:
    """Calculate simplified tax (USN/УСН): 6% on income or 15% income-minus-expense with minimum tax (NK RF ch. 26.2).

    **When to use**
    - Estimate USN tax for a quarter/year before payment.
    - Object `income` (6%): deduct paid IP contributions (capped at 50% if has_employees).
    - Object `income_minus_expense` (15%): apply minimum tax 1% of income if 15% base is lower.

    **When NOT to use**
    - Exact advance-payment calendar or KKT cash reporting.
    - Taxpayers above USN income limits — check get_rates for limits first.

    **Parameters**: income, obj, expenses, rate (regional override), contributions_paid, has_employees, advances_paid.

    **Returns**: {tax, base, rate, min_tax, contributions_deduction, advances, formula, article, disclaimer}.

    **Limitations**: read-only, offline; regional rates optional; subtracts advances_paid from result.
    """
    return calculators.calc_usn(income, obj, expenses, rate, contributions_paid, has_employees, advances_paid)


@mcp.tool
async def calc_insurance_ip(
    income: Annotated[float, Field(ge=0, description="Годовой доход ИП.")],
    year: Annotated[int, Field(default=2025, ge=2020, le=2030, description="Год расчёта.")] = 2025,
    months: Annotated[int, Field(default=12, ge=1, le=12, description="Полных месяцев деятельности (неполный год).")] = 12,
) -> dict[str, Any]:
    """IP fixed insurance contributions + 1% on income above 300k RUB (NK RF art. 430).

    When to use: annual IP self-contribution estimate; set months<12 for partial year.
    When NOT to use: employee payroll — use payroll tools; amounts for closed years without snapshot check.
    Side effects: read-only, deterministic, offline; rates from bundled snapshot.

    Returns: {fixed, extra_1pct, total, income, year, months, formula, article, disclaimer}.
    """
    return calculators.calc_insurance_ip(income, year, months)


@mcp.tool
async def calc_ndfl(
    income: Annotated[float, Field(ge=0, description="Годовой доход.")],
    deductions: Annotated[float, Field(default=0, ge=0, description="Вычеты.")] = 0,
    year: Annotated[int, Field(default=2025, ge=2025, le=2030, description="Год (прогрессивная шкала с 2025).")] = 2025,
) -> dict[str, Any]:
    """Progressive personal income tax (NDFL/НДФЛ) 2025+ with per-bracket breakdown (NK RF art. 224).

    When to use: estimate annual NDFL on salary or IP income after deductions.
    When NOT to use: monthly withholding by employer — use payroll; non-resident rates not modeled.
    Side effects: read-only, deterministic, offline; no auth or network.

    Returns: {tax_total, taxable_base, brackets[], formula, article, disclaimer, snapshot_date}.
    """
    return calculators.calc_ndfl(income, deductions, year)


@mcp.tool
async def calc_patent(
    potential_income: Annotated[float, Field(ge=0, description="Потенциально возможный годовой доход (закон региона).")],
    months: Annotated[int, Field(default=12, ge=1, le=12, description="Срок патента в месяцах.")] = 12,
    contributions_paid: Annotated[float, Field(default=0, ge=0, description="Уплаченные страховые взносы.")] = 0,
    has_employees: Annotated[bool, Field(default=False, description="Есть работники (вычет взносов макс. 50%).")] = False,
) -> dict[str, Any]:
    """Patent taxation (PSN/ПСН) cost: potential income × 6% × months/12 minus contributions (NK RF ch. 26.5).

    When to use: compare patent cost vs USN for an activity; potential_income from regional law.
    When NOT to use: eligibility/OKVED limits — verify with FNS; employee-heavy cases need manual review.
    Side effects: read-only, deterministic, offline; no auth or network.

    Returns: {patent_cost, before_deduction, contributions_deduction, months, formula, article, disclaimer}.
    """
    return calculators.calc_patent(potential_income, months, contributions_paid, has_employees)


@mcp.tool
async def calc_penalty(
    amount: Annotated[
        float,
        Field(ge=0, strict=True, allow_inf_nan=False, description="Постоянная сумма недоимки в рублях."),
    ],
    days: Annotated[
        int | None,
        Field(ge=0, strict=True, description="Число дней просрочки. Можно опустить при двух датах."),
    ] = None,
    key_rate: Annotated[
        float | None,
        Field(
            ge=0,
            le=100,
            strict=True,
            allow_inf_nan=False,
            description="Одна ставка в процентах годовых для всего периода, например 15 для 15%.",
        ),
    ] = None,
    payer: Annotated[
        Literal["org", "ip", "individual"] | None,
        Field(description="Тип плательщика: org — организация, ip — ИП, individual — физлицо."),
    ] = None,
    year: Annotated[
        int | None, Field(strict=True, description="2025 или 2026. Только для ввода days без точных дат.")
    ] = None,
    start_date: Annotated[
        str | None,
        Field(description="Первый фактический день просрочки, ГГГГ-ММ-ДД. Передайте с end_date."),
    ] = None,
    end_date: Annotated[
        str | None,
        Field(description="Последний день просрочки включительно, ГГГГ-ММ-ДД. Передайте с start_date."),
    ] = None,
) -> dict[str, Any]:
    """Оценить пени за просрочку уплаты налога по ст. 75 НК РФ в 2025–2026 гг.

    Запрос пользователя «Сколько пеней при просрочке налога на 120 дней в 2026 году
    у организации, если недоимка 150 000 рублей, а ставка условно 15%?»
    соответствует amount=150000, days=120, year=2026, key_rate=15, payer="org".

    Передайте days с годом либо первый день просрочки и последний день включительно
    как start_date и end_date. Срок уплаты сам по себе не является первым днём
    просрочки. При смене календарного года порядковый день продолжается.
    Если год и даты не заданы, ответ обозначит допущение о периоде 2025–2026 гг.

    Для организации применяется 1/300 ставки за дни 1–30, 1/150 за 31–90,
    1/300 начиная с 91-го. Для ИП и физических лиц — 1/300 за все дни.
    Уточните тип плательщика, если он влияет на оценку. При days=0 результат нулевой.

    Калькулятор использует переданную ставку и постоянную недоимку. Для ненулевой
    просрочки без ставки запросите у пользователя key_rate. Для расчёта по истории
    ЕНС, изменениям суммы, ставкам по отдельным дням и законным исключениям
    сверяйте начисление с ФНС. Вызов офлайн, без ключа и побочных эффектов.

    В ответе penalty — итог в рублях с округлением до копеек, breakdown — интервалы
    с днями, делителем ставки и суммами, assumptions_ru — допущения,
    rule_period и source — проверенный период действия правил и ссылки на источники.
    """
    return calculators.calc_penalty(
        amount, days, key_rate, payer, year=year, start_date=start_date, end_date=end_date,
    )


@mcp.tool
async def get_rates(
    fresh: Annotated[
        bool,
        Field(
            description=(
                "false — встроенный справочник без ключа. "
                "true — серверный справочник по ранее выданному ключу."
            ),
        ),
    ] = False,
    kinds: Annotated[
        list[str] | None,
        Field(description="Фильтр серверного режима: cbr_key_rate, ip_fixed_contrib, ip_1pct_cap, usn_limits, ndfl_scale."),
    ] = None,
) -> dict[str, Any]:
    """Получить справочные ставки и лимиты перед налоговым расчётом.

    По умолчанию инструмент возвращает встроенный справочник без ключа, включая
    ставки НДС и дату перехода. Дата справочника указана в snapshot_date.
    Для расчёта пеней сверяйте ключевую ставку за период по данным Банка России.

    fresh=true обращается к серверному справочнику по ранее выданному ключу.
    kinds фильтрует серверный ответ. fetched_at отражает время выдачи.
    """
    if fresh:
        return await _hosted_call("get_rates", lambda: _get_rates_fresh(kinds))
    return {
        "mode": "snapshot",
        "snapshot_date": rates.SNAPSHOT_DATE,
        "vat": {
            "standard_rate_2025": int(rates.VAT_STANDARD_2025),
            "standard_rate_since_2026": int(rates.VAT_STANDARD_2026),
            "effective_from": rates.VAT_STANDARD_EFFECTIVE_FROM,
            "reduced_rates": sorted(int(rate) for rate in rates.VAT_REDUCED),
            "usn_special_rates": sorted(int(rate) for rate in rates.VAT_USN_SPECIAL),
            "source_url": rates.VAT_SOURCE_URL,
        },
        "ip_fixed_contrib": {str(y): float(v["fixed"]) for y, v in rates.IP_CONTRIBUTIONS.items()},
        "ip_1pct_cap": {str(y): float(v["cap_1pct"]) for y, v in rates.IP_CONTRIBUTIONS.items()},
        "ndfl_scale_2025": [
            {"up_to": (float(u) if u is not None else None), "rate": float(r)} for u, r in rates.NDFL_SCALE_2025
        ],
        "usn_income_limit": {str(y): float(v) for y, v in rates.USN_INCOME_LIMIT.items()},
        "cbr_key_rate_default": float(rates.CBR_KEY_RATE_DEFAULT),
        "note_ru": "Встроенные сведения. Ставки на дату операции проверяйте по официальным источникам.",
        "disclaimer": rates.DISCLAIMER,
    }


async def _get_rates_fresh(kinds: list[str] | None) -> dict[str, Any]:
    client = await _get_client()
    return await client.get_rates(kinds)


# ============================ ПРОВЕРКИ СТАТУСОВ (hosted) ======================

@mcp.tool
async def check_selfemployed(
    inn: Annotated[str, Field(min_length=10, max_length=12, description="ИНН физлица (10 или 12 цифр).")],
) -> dict[str, Any]:
    """Check self-employed (NPD/НПД) status by taxpayer INN via FNS open data.

    When to use: before paying a sole proprietor as individual — mandatory NPD verification.
    When NOT to use: offline what-if math — use calculators; without token returns missing_token error.
    Side effects: read-only HTTPS to hosted backend; no local data mutation. Needs MCP_FNS_CALC_TOKEN.

    Returns: {is_selfemployed, inn, checked_at, source, disclaimer} or error/missing_token.
    """
    return await _hosted_call("check_selfemployed", lambda: _call(lambda c: c.check_selfemployed(inn)))


@mcp.tool
async def check_ip_status(
    inn: Annotated[str, Field(min_length=12, max_length=12, description="ИНН ИП (12 цифр).")],
) -> dict[str, Any]:
    """IP registration status, OKVED and EGRIP dates by 12-digit INN.

    When to use: confirm counterparty is active IP before contract/payment.
    When NOT to use: full EGRUL extract — use mcp-egrul; offline mode unavailable.
    Side effects: read-only HTTPS; needs MCP_FNS_CALC_TOKEN.

    Returns: {status, inn, okved, registration_date, ... disclaimer} or error.
    """
    return await _hosted_call("check_ip_status", lambda: _call(lambda c: c.check_ip_status(inn)))


@mcp.tool
async def check_disqualified(
    inn: Annotated[str | None, Field(default=None, description="ИНН для поиска в реестре дисквалифицированных.")] = None,
    fio: Annotated[str | None, Field(default=None, description="ФИО для поиска (если нет ИНН).")] = None,
) -> dict[str, Any]:
    """Match against FNS disqualified persons register by INN or FIO.

    When to use: compliance screen before appointing director/signatory; provide inn or fio.
    When NOT to use: sole evidence for legal decisions — result is indicative, verify manually.
    Side effects: read-only HTTPS; needs MCP_FNS_CALC_TOKEN. At least one of inn/fio required.

    Returns: {matches[], query, disclaimer} or validation/error.
    """
    if not inn and not fio:
        return {"error": "validation", "message_ru": "Нужно указать inn или fio."}
    result = await _hosted_call(
        "check_disqualified", lambda: _call(lambda c: c.check_disqualified(inn, fio))
    )
    return attach_disqualified_notice(result)


@mcp.tool
async def check_account_block(
    inn: Annotated[str, Field(min_length=10, max_length=12, description="ИНН организации/ИП.")],
) -> dict[str, Any]:
    """Bank account operation suspension info from FNS (10–12 digit INN).

    When to use: treasury/compliance check before large outbound payment.
    When NOT to use: real-time bank balance — different service; offline unavailable.
    Side effects: read-only HTTPS; needs MCP_FNS_CALC_TOKEN.

    Returns: {suspended, inn, details, disclaimer} or error.
    """
    return await _hosted_call("check_account_block", lambda: _call(lambda c: c.check_account_block(inn)))


@mcp.tool
async def check_tax_arrears(
    inn: Annotated[str, Field(min_length=10, max_length=12, description="ИНН организации/ИП.")],
) -> dict[str, Any]:
    """Tax arrears / debt flags from FNS Transparent Business open data.

    When to use: counterparty due diligence alongside mcp-fns-check; 10–12 digit INN.
    When NOT to use: official debt certificate — request from FNS; offline unavailable.
    Side effects: read-only HTTPS; needs MCP_FNS_CALC_TOKEN.

    Returns: {has_arrears, inn, amounts[], disclaimer} or error.
    """
    return await _hosted_call("check_tax_arrears", lambda: _call(lambda c: c.check_tax_arrears(inn)))


async def _call(fn) -> dict[str, Any]:
    client = await _get_client()
    return await fn(client)


# ============================ CLI ============================================

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="atomno-mcp-fns-calc",
        description="MCP server: Russian tax calculators (offline) + fiscal-status checks (hosted).",
    )
    parser.add_argument("--version", "-V", action="version", version=f"atomno-mcp-fns-calc {__version__}")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "sse", "streamable-http"],
        default="stdio",
        help="MCP transport (default: stdio).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host for http transports (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Port for http transports (default: 8000).")
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging level (default: WARNING).",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level))
    if args.transport in ("http", "sse", "streamable-http"):
        mcp.run(transport=args.transport, host=args.host, port=args.port)
    else:
        mcp.run(transport=args.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
