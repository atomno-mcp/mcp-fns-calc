"""Налоговые калькуляторы РФ — чистая детерминированная логика.

Без внешних зависимостей (только stdlib + rates.py) — легко тестируется и
работает офлайн. Все денежные значения считаются через Decimal и округляются
до копеек (2 знака) в конце. Каждая функция возвращает dict с полями расчёта,
формулой, ссылкой на норму НК РФ, а также disclaimer/source/snapshot_date.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Any

from . import rates

_CENTS = Decimal("0.01")


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(_CENTS, rounding=ROUND_HALF_UP)


def _money(value: Decimal) -> float:
    """Округлить до копеек и вернуть float (для JSON-сериализации в MCP-ответе)."""
    return float(_round_money(value))


def _dec(value: float | int | str | Decimal) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _envelope(payload: dict[str, Any], *, article: str, source: str) -> dict[str, Any]:
    payload["article"] = article
    payload["disclaimer"] = rates.DISCLAIMER
    payload["source"] = source
    payload["snapshot_date"] = rates.SNAPSHOT_DATE
    return payload


# --- НДС ---------------------------------------------------------------------

def calc_vat(amount: float, rate: float | None = None, mode: str | None = None) -> dict[str, Any]:
    """Рассчитать НДС по заданной ставке и составу исходной суммы."""
    if rate is None or mode is None:
        clarification = []
        if rate is None:
            clarification.append(
                "Уточните применимую ставку НДС. Для обычной реализации с 01.01.2026 "
                "основная ставка составляет 22%. Если ставка неизвестна, уточните дату "
                "и вид операции."
            )
        if mode is None:
            clarification.append(
                "Уточните, включает ли сумма НДС. Передайте mode='extract' для суммы с НДС "
                "или mode='add' для суммы без НДС."
            )
        return {"error": "validation", "message_ru": " ".join(clarification)}
    r = _dec(rate)
    if r not in rates.VAT_RATES | rates.VAT_USN_SPECIAL:
        return {"error": "validation", "message_ru": "Укажите ставку НДС 22, 20, 10, 0, 5 или 7%."}
    a = _dec(amount)
    if not a.is_finite() or a < 0:
        return {"error": "validation", "message_ru": "Укажите конечную неотрицательную сумму."}
    percent = int(r)
    if mode == "add":
        net = _round_money(a)
        vat = _round_money(a * r / Decimal("100"))
        gross = net + vat
        formula = (
            f"НДС = {amount} × {percent}% = {vat}. "
            f"Итого = {net} + {vat} = {gross}"
        )
    elif mode == "extract":
        gross = _round_money(a)
        vat = _round_money(a * r / (Decimal("100") + r))
        net = gross - vat
        formula = (
            f"НДС = {amount} × {percent}/{100 + percent} = {vat}. "
            f"Без НДС = {gross} − {vat} = {net}"
        )
    else:
        return {"error": "validation", "message_ru": "mode должен быть 'add' или 'extract'."}
    return _envelope(
        {
            "net": float(net),
            "vat": float(vat),
            "gross": float(gross),
            "rate": float(r),
            "mode": mode,
            "formula": formula,
        },
        article="ст. 164, 168 НК РФ",
        source=(
            "Расчёт по ставке из запроса. Для выбора ставки учитывайте дату и вид операции. "
            f"Разъяснения ФНС о переходе на 22% с 01.01.2026 — {rates.VAT_SOURCE_URL}"
        ),
    )


# --- УСН ---------------------------------------------------------------------

def calc_usn(
    income: float,
    obj: str = "income",
    expenses: float = 0.0,
    rate: float | None = None,
    contributions_paid: float = 0.0,
    has_employees: bool = False,
    advances_paid: float = 0.0,
) -> dict[str, Any]:
    """УСН: объект 'income' (6%) или 'income_minus_expense' (15%).

    rate — региональная ставка (если не задана, берётся базовая 6/15).
    contributions_paid — уплаченные страховые взносы (уменьшают налог по 'income'
    полностью для ИП без работников, максимум на 50% при наличии работников).
    advances_paid — ранее уплаченные авансовые платежи (вычитаются из итога).
    """
    inc = _dec(income)
    if inc < 0:
        return {"error": "validation", "message_ru": "Доход не может быть отрицательным."}
    adv = _dec(advances_paid)

    if obj == "income":
        r = _dec(rate) if rate is not None else rates.USN_INCOME_RATE
        tax = inc * r / Decimal("100")
        contrib = _dec(contributions_paid)
        max_reduction = tax / Decimal("2") if has_employees else tax
        reduction = min(contrib, max_reduction)
        tax_after = tax - reduction
        to_pay = max(Decimal("0"), tax_after - adv)
        return _envelope(
            {
                "object": "income",
                "rate": float(r),
                "tax_before_reduction": _money(tax),
                "contributions_reduction": _money(reduction),
                "tax_after_reduction": _money(tax_after),
                "advances_paid": _money(adv),
                "to_pay": _money(to_pay),
                "formula": (
                    f"налог = {income} × {float(r)}% = {_money(tax)}; "
                    f"− взносы {_money(reduction)} "
                    f"({'макс. 50%' if has_employees else 'без ограничения (ИП без работников)'}); "
                    f"− авансы {_money(adv)} = {_money(to_pay)}"
                ),
            },
            source=rates.source_note(2025),
            article="ст. 346.20, 346.21 НК РФ",
        )

    if obj == "income_minus_expense":
        r = _dec(rate) if rate is not None else rates.USN_PROFIT_RATE
        exp = _dec(expenses)
        base = inc - exp
        tax = max(Decimal("0"), base) * r / Decimal("100")
        min_tax = inc * rates.USN_MIN_TAX_RATE / Decimal("100")
        payable = max(tax, min_tax)
        to_pay = max(Decimal("0"), payable - adv)
        return _envelope(
            {
                "object": "income_minus_expense",
                "rate": float(r),
                "tax_base": _money(base),
                "tax_calculated": _money(tax),
                "min_tax": _money(min_tax),
                "min_tax_applies": bool(min_tax > tax),
                "advances_paid": _money(adv),
                "to_pay": _money(to_pay),
                "formula": (
                    f"база = {income} − {expenses} = {_money(base)}; "
                    f"налог = {_money(tax)}; мин.налог 1% = {_money(min_tax)}; "
                    f"к уплате max(налог, мин) − авансы = {_money(to_pay)}"
                ),
            },
            source=rates.source_note(2025),
            article="ст. 346.18, 346.20, 346.21 НК РФ",
        )

    return {"error": "validation", "message_ru": "obj должен быть 'income' или 'income_minus_expense'."}


# --- Страховые взносы ИП «за себя» -------------------------------------------

def calc_insurance_ip(income: float, year: int = 2025, months: int = 12) -> dict[str, Any]:
    """Взносы ИП «за себя»: фикс. часть (пропорц. месяцам) + 1% с дохода > 300 000 ₽.

    months — количество полных месяцев ведения деятельности в году (1–12) для
    неполного года. Дополнительный взнос ограничен предельным размером года.
    """
    if not (1 <= months <= 12):
        return {"error": "validation", "message_ru": "months должен быть от 1 до 12."}
    data = rates.ip_contributions_for(year)
    fixed_full = data["fixed"]
    cap = data["cap_1pct"]
    fixed = fixed_full * Decimal(months) / Decimal("12")
    inc = _dec(income)
    over = max(Decimal("0"), inc - rates.IP_CONTRIB_THRESHOLD)
    additional = min(over * Decimal("1") / Decimal("100"), cap)
    total = fixed + additional
    return _envelope(
        {
            "year": year,
            "months": months,
            "fixed_part": _money(fixed),
            "fixed_full_year": _money(fixed_full),
            "additional_1pct": _money(additional),
            "additional_capped": bool(over / Decimal("100") > cap),
            "total": _money(total),
            "formula": (
                f"фикс = {_money(fixed_full)} × {months}/12 = {_money(fixed)}; "
                f"доп = 1% × ({income} − 300000) = {_money(additional)} "
                f"(потолок {_money(cap)}); итого = {_money(total)}"
            ),
        },
        source=rates.source_note(year),
        article="ст. 430 НК РФ",
    )


# --- НДФЛ (прогрессивная шкала 2025+) ----------------------------------------

def calc_ndfl(income: float, deductions: float = 0.0, year: int = 2025) -> dict[str, Any]:
    """НДФЛ по прогрессивной шкале 2025+ (13/15/18/20/22%). deductions — вычеты."""
    inc = _dec(income)
    ded = _dec(deductions)
    base = max(Decimal("0"), inc - ded)
    scale = rates.NDFL_SCALE_2025
    tax = Decimal("0")
    prev = Decimal("0")
    breakdown: list[dict[str, Any]] = []
    for upper, rate in scale:
        cap = upper if upper is not None else base
        if base <= prev:
            break
        taxable = min(base, cap) - prev
        if taxable <= 0:
            prev = cap
            continue
        part = taxable * rate / Decimal("100")
        tax += part
        breakdown.append(
            {
                "from": _money(prev),
                "to": _money(min(base, cap)),
                "rate": float(rate),
                "tax": _money(part),
            }
        )
        prev = cap
        if upper is None or base <= upper:
            break
    effective = (tax / base * Decimal("100")) if base > 0 else Decimal("0")
    return _envelope(
        {
            "year": year,
            "tax_base": _money(base),
            "tax": _money(tax),
            "net_income": _money(inc - tax),
            "effective_rate": float(effective.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "breakdown": breakdown,
        },
        source=rates.source_note(year),
        article="п. 1 ст. 224 НК РФ",
    )


# --- ПСН (патент) ------------------------------------------------------------

def calc_patent(
    potential_income: float,
    months: int = 12,
    contributions_paid: float = 0.0,
    has_employees: bool = False,
) -> dict[str, Any]:
    """Стоимость патента: ПВД × 6% × месяцы/12, минус уплаченные взносы.

    potential_income — потенциально возможный годовой доход (из закона региона).
    """
    if not (1 <= months <= 12):
        return {"error": "validation", "message_ru": "months должен быть от 1 до 12."}
    pvd = _dec(potential_income)
    cost = pvd * rates.PSN_RATE / Decimal("100") * Decimal(months) / Decimal("12")
    contrib = _dec(contributions_paid)
    max_reduction = cost / Decimal("2") if has_employees else cost
    reduction = min(contrib, max_reduction)
    to_pay = max(Decimal("0"), cost - reduction)
    return _envelope(
        {
            "months": months,
            "cost_before_reduction": _money(cost),
            "contributions_reduction": _money(reduction),
            "to_pay": _money(to_pay),
            "formula": (
                f"патент = {potential_income} × 6% × {months}/12 = {_money(cost)}; "
                f"− взносы {_money(reduction)} = {_money(to_pay)}"
            ),
        },
        source=rates.source_note(2025),
        article="ст. 346.50, 346.51 НК РФ",
    )


# --- Пени --------------------------------------------------------------------

_PENALTY_RULE_FROM = date(2025, 1, 1)
_PENALTY_RULE_TO = date(2026, 12, 31)
_PENALTY_SOURCE_2025 = "https://www.nalog.gov.ru/rn38/ifns/ifns3852/events/15717525/"
_PENALTY_SOURCE_2026 = "https://www.nalog.gov.ru/rn91/ifns/ifns7/info/16600688/"
_PENALTY_CBR_SOURCE = "https://www.cbr.ru/hd_base/KeyRate/"
# A numeric JSON result retains kopeck precision even over the full supported period.
_PENALTY_MAX_AMOUNT = Decimal("9999999999999.99")
_PENALTY_SCOPE_ERROR = (
    "Поддерживается непрерывная просрочка целиком в 2025–2026 гг. "
    "Для более ранних и поздних дней и переходов за границы этого периода "
    "проверьте начисление в ФНС с учётом даты возникновения недоимки и правил того периода."
)


def calc_penalty(
    amount: float,
    days: int | None = None,
    key_rate: float | None = None,
    payer: str | None = None,
    *,
    year: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Оценка налоговых пеней 2025–2026 при постоянной недоимке и ключевой ставке."""
    try:
        amt = _dec(amount)
        if not amt.is_finite() or not 0 <= amt <= _PENALTY_MAX_AMOUNT:
            raise ValueError(f"Укажите amount от 0 до {_PENALTY_MAX_AMOUNT:f} рублей.")
        if payer not in (None, "org", "ip", "individual"):
            raise ValueError("Укажите payer: org (организация), ip (ИП) или individual (физлицо).")
        if days is not None and (type(days) is not int or days < 0):
            raise ValueError("Укажите days как целое неотрицательное число.")

        start, end, days = _penalty_period(days, year, start_date, end_date)
        rate = _dec(key_rate) if key_rate is not None else None
        if rate is None and days:
            raise ValueError(
                "Укажите key_rate в процентах годовых для всего периода или явную "
                f"условную ставку для оценки. История ключевой ставки: {_PENALTY_CBR_SOURCE}"
            )
        if rate is not None and (not rate.is_finite() or not 0 <= rate <= 100):
            raise ValueError("Укажите key_rate от 0 до 100 в процентах годовых, например 15.")
    except InvalidOperation:
        return {"error": "validation", "message_ru": "Укажите числовые amount и key_rate."}
    except ValueError as exc:
        return {"error": "validation", "message_ru": str(exc)}

    assumptions = ["Недоимка постоянна. Платежи, сальдо ЕНС и исключения не учтены."]
    if start is None:
        if year is None:
            assumptions.append(
                "Год и даты не заданы. Вся просрочка условно отнесена к 2025–2026 гг."
            )
        else:
            assumptions.append(f"Без точных дат вся просрочка отнесена к {year} году.")
    if payer is None:
        assumptions.append("Вид плательщика не указан. По умолчанию применён расчёт для ИП.")
        payer = "ip"
    if rate is not None:
        assumptions.append(
            "Одна ставка из запроса применена ко всем дням. История ставок не загружалась."
        )

    calculation_rate = rate if rate is not None else Decimal(0)
    breakdown, penalty = _penalty_breakdown(amt, calculation_rate, days, payer, start)
    parts = [
        f"{amt:f} × {calculation_rate:f}%/{part['denominator']} × {part['days']} дн."
        for part in breakdown
    ]
    formula = f"{' + '.join(parts)} = {penalty:.2f} ₽" if parts else "0 дней = 0.00 ₽"
    return _envelope(
        {
            "amount": _money(amt),
            "days": days,
            "key_rate": float(rate) if rate is not None else None,
            "payer": payer,
            "year": year,
            "start_date": start.isoformat() if start else None,
            "end_date": end.isoformat() if end else None,
            "penalty": float(penalty),
            "formula": formula,
            "breakdown": breakdown,
            "rule_period": {
                "start_date": _PENALTY_RULE_FROM.isoformat(),
                "end_date": _PENALTY_RULE_TO.isoformat(),
            },
            "key_rate_source": "input" if rate is not None else "not_needed",
            "assumptions_ru": assumptions,
        },
        source=(
            f"Ст. 75 НК РФ. Разъяснения ФНС за 2025 год: {_PENALTY_SOURCE_2025} "
            f"и за 2026 год: {_PENALTY_SOURCE_2026}. "
            f"История ключевой ставки Банка России: {_PENALTY_CBR_SOURCE}"
        ),
        article="ст. 75 НК РФ",
    )


def _penalty_period(
    days: int | None, year: int | None, start_date: str | None, end_date: str | None,
) -> tuple[date | None, date | None, int]:
    if start_date is None and end_date is None:
        if days is None:
            raise ValueError("Укажите days или обе даты: start_date и end_date.")
        if year is not None and (
            type(year) is not int or year not in (_PENALTY_RULE_FROM.year, _PENALTY_RULE_TO.year)
        ):
            raise ValueError(_PENALTY_SCOPE_ERROR)
        max_days = (
            (date(year, 12, 31) - date(year, 1, 1)).days + 1
            if year is not None
            else (_PENALTY_RULE_TO - _PENALTY_RULE_FROM).days + 1
        )
        if days > max_days:
            raise ValueError("Укажите даты: число days не помещается в выбранный период.")
        return None, None, days

    if start_date is None or end_date is None:
        raise ValueError("Передайте обе даты просрочки: start_date и end_date.")
    if year is not None:
        raise ValueError("При точных start_date и end_date параметр year не нужен.")
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if start.isoformat() != start_date or end.isoformat() != end_date:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("Укажите существующие даты в формате ГГГГ-ММ-ДД.") from exc
    if end < start:
        raise ValueError("end_date не может быть раньше start_date.")
    if start < _PENALTY_RULE_FROM or end > _PENALTY_RULE_TO:
        raise ValueError(_PENALTY_SCOPE_ERROR)
    duration = (end - start).days + 1
    if days is not None and days != duration:
        raise ValueError(f"Число days расходится с датами: в интервале {duration} дн. включительно.")
    return start, end, duration


def _penalty_breakdown(
    amount: Decimal, rate: Decimal, days: int, payer: str, start: date | None,
) -> tuple[list[dict[str, Any]], Decimal]:
    bands = ((1, 30, 300), (31, 90, 150), (91, days, 300))
    if payer != "org":
        bands = ((1, days, 300),)
    parts: list[dict[str, Any]] = []
    weighted_days = 0
    total = Decimal(0)
    with localcontext() as context:
        context.prec = 64
        for first, last, denominator in bands:
            last = min(last, days)
            if first > last:
                break
            duration = last - first + 1
            weighted_days += duration * (300 // denominator)
            cumulative = _round_money(amount * rate * weighted_days / Decimal(30000))
            # Allocate each rounded cumulative increment so the displayed rows sum to the total.
            part: dict[str, Any] = {
                "day_from": first,
                "day_to": last,
                "days": duration,
                "denominator": denominator,
                "penalty": float(cumulative - total),
            }
            if start is not None:
                part["start_date"] = (start + timedelta(days=first - 1)).isoformat()
                part["end_date"] = (start + timedelta(days=last - 1)).isoformat()
            parts.append(part)
            total = cumulative
    return parts, total
