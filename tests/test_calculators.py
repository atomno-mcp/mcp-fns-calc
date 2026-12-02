"""Тесты калькуляторов — сверенные значения (НК РФ, снапшот 2025/2026)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from mcp_fns_calc import calculators as c


class TestVat:
    def test_add_20(self) -> None:
        r = c.calc_vat(1000, 20, "add")
        assert r["net"] == 1000.0 and r["vat"] == 200.0 and r["gross"] == 1200.0

    def test_extract_20(self) -> None:
        r = c.calc_vat(1200, 20, "extract")
        assert r["net"] == 1000.0 and r["vat"] == 200.0 and r["gross"] == 1200.0

    @pytest.mark.parametrize("rate", [0, 5, 7, 10, 20, 22])
    @pytest.mark.parametrize("mode", ["add", "extract"])
    def test_explicit_rates_and_modes(self, rate: int, mode: str) -> None:
        net = 100_000
        vat = rate * 1_000
        gross = net + vat
        result = c.calc_vat(net if mode == "add" else gross, rate, mode)
        assert (result["net"], result["vat"], result["gross"]) == (net, vat, gross)
        assert result["rate"] == rate and result["mode"] == mode

    def test_extract_22_formula_and_source(self) -> None:
        result = c.calc_vat(122_000, 22, "extract")
        assert "22/122" in result["formula"]
        assert "https://www.nalog.gov.ru/new2026/" in result["source"]
        assert "2025" not in result["source"]

    @pytest.mark.parametrize(
        ("amount", "rate", "mode", "expected", "formula"),
        [
            (0.03, 20, "extract", (0.02, 0.01, 0.03), "0.03 − 0.01 = 0.02"),
            (0.03, 20, "add", (0.03, 0.01, 0.04), "0.03 + 0.01 = 0.04"),
            (1.03, 22, "extract", (0.84, 0.19, 1.03), "1.03 − 0.19 = 0.84"),
            (1.03, 22, "add", (1.03, 0.23, 1.26), "1.03 + 0.23 = 1.26"),
        ],
    )
    def test_rounding_preserves_the_total(self, amount, rate, mode, expected, formula) -> None:
        result = c.calc_vat(amount, rate, mode)
        net, vat, gross = (result[key] for key in ("net", "vat", "gross"))
        assert (net, vat, gross) == expected
        assert Decimal(str(net)) + Decimal(str(vat)) == Decimal(str(gross))
        assert formula in result["formula"]

    @pytest.mark.parametrize(
        ("parameters", "prompt"),
        [
            ({}, ("ставку НДС", "включает ли сумма")),
            ({"mode": "extract"}, ("ставку НДС", "дату")),
            ({"rate": 22}, ("включает ли сумма", "extract", "add")),
        ],
    )
    def test_ambiguous_request_requires_clarification(self, parameters, prompt) -> None:
        result = c.calc_vat(122_000, **parameters)
        assert result["error"] == "validation"
        assert all(text in result["message_ru"] for text in prompt)
        assert not result.keys() & {"net", "vat", "gross"}

    def test_amount_must_be_finite(self) -> None:
        assert c.calc_vat(float("inf"), 22, "extract")["error"] == "validation"

    def test_bad_rate(self) -> None:
        assert c.calc_vat(1000, 13, "add")["error"] == "validation"

    def test_bad_mode(self) -> None:
        assert c.calc_vat(1000, 20, "sideways")["error"] == "validation"

    def test_has_disclaimer(self) -> None:
        assert "disclaimer" in c.calc_vat(1000, 20, "add")


class TestUsn:
    def test_income_6_reduced_by_contributions(self) -> None:
        r = c.calc_usn(2_400_000, "income", contributions_paid=53_658)
        assert r["tax_before_reduction"] == 144_000.0
        assert r["to_pay"] == 90_342.0

    def test_income_employees_cap_50pct(self) -> None:
        r = c.calc_usn(1_000_000, "income", contributions_paid=100_000, has_employees=True)
        # налог 60000, вычет максимум 30000
        assert r["tax_after_reduction"] == 30_000.0

    def test_profit_15(self) -> None:
        r = c.calc_usn(3_000_000, "income_minus_expense", expenses=1_800_000)
        assert r["tax_calculated"] == 180_000.0
        assert r["min_tax"] == 30_000.0
        assert r["min_tax_applies"] is False
        assert r["to_pay"] == 180_000.0

    def test_min_tax_applies(self) -> None:
        r = c.calc_usn(1_000_000, "income_minus_expense", expenses=990_000)
        assert r["min_tax_applies"] is True
        assert r["to_pay"] == 10_000.0

    def test_bad_object(self) -> None:
        assert c.calc_usn(100, "nonsense")["error"] == "validation"


class TestInsuranceIp:
    def test_2025_full_year(self) -> None:
        r = c.calc_insurance_ip(2_400_000, 2025)
        assert r["fixed_part"] == 53_658.0
        assert r["additional_1pct"] == 21_000.0
        assert r["total"] == 74_658.0

    def test_2026_partial(self) -> None:
        r = c.calc_insurance_ip(200_000, 2026, months=6)
        assert r["fixed_part"] == 28_695.0
        assert r["additional_1pct"] == 0.0

    def test_cap_applies(self) -> None:
        # огромный доход → доп. взнос упирается в потолок 300888 (2025)
        r = c.calc_insurance_ip(100_000_000, 2025)
        assert r["additional_1pct"] == 300_888.0
        assert r["additional_capped"] is True

    def test_bad_months(self) -> None:
        assert c.calc_insurance_ip(100, 2025, months=13)["error"] == "validation"


class TestNdfl:
    def test_6m(self) -> None:
        r = c.calc_ndfl(6_000_000)
        assert r["tax"] == 882_000.0  # 312000 + 390000 + 180000

    def test_full_scale_60m(self) -> None:
        r = c.calc_ndfl(60_000_000)
        assert r["tax"] == 11_602_000.0
        assert len(r["breakdown"]) == 5

    def test_flat_13_below_first_bracket(self) -> None:
        r = c.calc_ndfl(2_000_000)
        assert r["tax"] == 260_000.0
        assert r["effective_rate"] == 13.0

    def test_deductions(self) -> None:
        r = c.calc_ndfl(2_400_000, deductions=400_000)
        assert r["tax_base"] == 2_000_000.0
        assert r["tax"] == 260_000.0


class TestPatent:
    def test_full_year(self) -> None:
        assert c.calc_patent(1_000_000, 12)["to_pay"] == 60_000.0

    def test_half_year(self) -> None:
        assert c.calc_patent(1_000_000, 6)["cost_before_reduction"] == 30_000.0


class TestPenalty:
    def test_org_over_30_days(self) -> None:
        r = c.calc_penalty(100_000, 40, 21, "org")
        # 100000*21%/300*30 + 100000*21%/150*10 = 2100 + 1400
        assert r["penalty"] == 3_500.0

    def test_ip_flat_1_300(self) -> None:
        r = c.calc_penalty(100_000, 40, 21, "ip")
        assert r["penalty"] == 2_800.0

    def test_missing_rate_requests_input(self) -> None:
        r = c.calc_penalty(100_000, 10, payer="ip")
        assert r["error"] == "validation"
        assert "key_rate" in r["message_ru"]
        assert "https://www.cbr.ru/hd_base/KeyRate/" in r["message_ru"]
        assert "penalty" not in r

    def test_bad_payer(self) -> None:
        assert c.calc_penalty(100_000, 10, 21, "alien")["error"] == "validation"

    @pytest.mark.parametrize(
        ("days", "expected", "last_denominator"),
        [(30, 2250, 300), (31, 2400, 150), (90, 11250, 150), (91, 11325, 300)],
    )
    def test_org_day_thresholds(self, days, expected, last_denominator) -> None:
        result = c.calc_penalty(150_000, days, 15, "org", year=2025)
        assert result["penalty"] == expected
        assert result["breakdown"][-1]["day_to"] == days
        assert result["breakdown"][-1]["denominator"] == last_denominator

    def test_org_2026_120_day_breakdown(self) -> None:
        result = c.calc_penalty(150_000, 120, 15, "org", year=2026)
        assert result["penalty"] == 13_500
        assert result["year"] == 2026 and result["key_rate_source"] == "input"
        assert result["rule_period"] == {"start_date": "2025-01-01", "end_date": "2026-12-31"}
        assert "16600688" in result["source"]
        assert "История ставок не загружалась" in " ".join(result["assumptions_ru"])
        fields = ("day_from", "day_to", "days", "denominator", "penalty")
        assert [tuple(part[field] for field in fields) for part in result["breakdown"]] == [
            (1, 30, 30, 300, 2250),
            (31, 90, 60, 150, 9000),
            (91, 120, 30, 300, 2250),
        ]

    @pytest.mark.parametrize("payer", ["ip", "individual"])
    def test_natural_person_with_120_days_on_single_band(self, payer) -> None:
        result = c.calc_penalty(150_000, 120, 15, payer, year=2026)
        assert result["penalty"] == 9000
        assert result["breakdown"] == [
            {"day_from": 1, "day_to": 120, "days": 120, "denominator": 300, "penalty": 9000}
        ]

    def test_org_cross_year_keeps_continuous_day_index(self) -> None:
        result = c.calc_penalty(
            150_000, key_rate=15, payer="org", start_date="2025-12-15", end_date="2026-04-13",
        )
        assert result["days"] == 120 and result["penalty"] == 13_500
        assert [(part["start_date"], part["end_date"]) for part in result["breakdown"]] == [
            ("2025-12-15", "2026-01-13"),
            ("2026-01-14", "2026-03-14"),
            ("2026-03-15", "2026-04-13"),
        ]
        assert result["year"] is None

    def test_same_day_is_one_day_and_rounds_half_up(self) -> None:
        result = c.calc_penalty(
            10, 1, 15, "ip", start_date="2026-02-01", end_date="2026-02-01",
        )
        assert result["days"] == 1
        assert result["penalty"] == 0.01
        assert result["breakdown"][0]["penalty"] == 0.01

    def test_interval_rounding_preserves_the_final_kopeck(self) -> None:
        result = c.calc_penalty(0.07, 91, 15, "org", year=2026)
        assert result["penalty"] == 0.01
        assert sum(part["penalty"] for part in result["breakdown"]) == 0.01

    def test_explicit_hypothesis_without_dates_or_payer(self) -> None:
        result = c.calc_penalty(100_000, 30, 15)
        assert result["payer"] == "ip" and result["penalty"] == 1500
        assert "условно" in " ".join(result["assumptions_ru"])
        assert result["year"] is None and result["start_date"] is None

    def test_no_delay_does_not_need_a_rate(self) -> None:
        result = c.calc_penalty(100_000, 0, payer="org", year=2026)
        assert result["penalty"] == 0 and not result["breakdown"]
        assert result["key_rate"] is None and result["key_rate_source"] == "not_needed"

    @pytest.mark.parametrize(
        ("period", "message"),
        [
            ({}, "Укажите days или обе даты"),
            ({"days": -1}, "целое неотрицательное"),
            ({"days": 366, "year": 2026}, "не помещается"),
            ({"days": 731}, "не помещается"),
            ({"days": 30, "year": 2027}, "целиком в 2025–2026"),
            ({"start_date": "2026-01-05"}, "обе даты"),
            ({"start_date": "2026-02-29", "end_date": "2026-03-01"}, "существующие даты"),
            ({"start_date": "20260105", "end_date": "2026-01-06"}, "ГГГГ-ММ-ДД"),
            ({"start_date": "2026-01-05", "end_date": "2026-01-04"}, "раньше"),
            ({"start_date": "2024-12-31", "end_date": "2025-01-01"}, "целиком в 2025–2026"),
            ({"start_date": "2026-12-31", "end_date": "2027-01-01"}, "целиком в 2025–2026"),
            ({"start_date": "2026-01-05", "end_date": "2026-01-06", "days": 1}, "расходится"),
            ({"start_date": "2026-01-05", "end_date": "2026-01-06", "year": 2026}, "year не нужен"),
        ],
    )
    def test_invalid_or_unsupported_period_has_no_amount(self, period, message) -> None:
        result = c.calc_penalty(100_000, key_rate=15, payer="org", **period)
        assert result["error"] == "validation"
        assert message in result["message_ru"]
        assert "penalty" not in result

    @pytest.mark.parametrize(
        ("amount", "rate", "field"),
        [
            (-1, 15, "amount"),
            (float("inf"), 15, "amount"),
            (10 ** 30, 15, "amount"),
            (100, -1, "key_rate"),
            (100, 101, "key_rate"),
            (100, float("nan"), "key_rate"),
        ],
    )
    def test_numeric_inputs_must_allow_a_finite_penalty(self, amount, rate, field) -> None:
        result = c.calc_penalty(amount, 4, rate, "org", year=2026)
        assert result["error"] == "validation" and field in result["message_ru"]
