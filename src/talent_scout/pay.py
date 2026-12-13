"""Salary parsing and normalisation.

Job data on pay is messy in three specific ways, and each is handled here:

1. Different periods - annual, monthly, daily, hourly. Everything is converted
   to an annual figure so medians are comparable, with the conversion recorded.
2. Different currencies - one currency is chosen per brief and the rest are
   converted with the fixed table below.
3. No pay at all, or a figure the API guessed rather than the employer stating.
   Those are counted separately and never folded into the median.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Currency, PayPeriod, Posting

# Hours/days per year used to annualise: 40h week, 52 weeks, 5-day week.
PERIODS_PER_YEAR: dict[PayPeriod, float] = {
    PayPeriod.year: 1.0,
    PayPeriod.month: 12.0,
    PayPeriod.day: 260.0,
    PayPeriod.hour: 2080.0,
}

# Fixed reference rates, used only to bring mixed-currency postings into one
# currency. Not live FX: a rate that is a few percent out moves a salary band by
# a few percent, which is well inside the noise of posting-level pay data. If
# this ever matters, swap in a rates API here and record the fetch time.
FX_TO_USD: dict[Currency, float] = {
    Currency.USD: 1.0,
    Currency.INR: 1 / 84.0,
    Currency.EUR: 1.08,
    Currency.GBP: 1.27,
    Currency.AED: 0.27,
    Currency.SGD: 0.74,
}

_CURRENCY_TOKENS: tuple[tuple[Currency, str], ...] = (
    (Currency.INR, r"(?:₹|rs\.?|inr|rupees?)"),
    (Currency.USD, r"(?:\$|usd|us\$)"),
    (Currency.GBP, r"(?:£|gbp)"),
    (Currency.EUR, r"(?:€|eur)"),
    (Currency.AED, r"(?:aed|aed\s?\d|dirhams?)"),
    (Currency.SGD, r"(?:sgd|s\$)"),
)

_PERIOD_TOKENS: tuple[tuple[PayPeriod, str], ...] = (
    (PayPeriod.hour, r"(?:per\s*hour|/\s*h(?:r|our)?|hourly|an\s*hour)"),
    (PayPeriod.day, r"(?:per\s*day|/\s*day|daily)"),
    (PayPeriod.month, r"(?:per\s*month|/\s*month|monthly|per\s*month|p\.?m\.?|a\s*month)"),
    (PayPeriod.year, r"(?:per\s*(?:year|annum)|/\s*year|annual(?:ly)?|p\.?a\.?|lpa|lakhs?\s*per\s*annum)"),
)

_NUM = r"(\d[\d,]*(?:\.\d+)?)"


@dataclass(frozen=True)
class PayMention:
    low: float
    high: float
    period: PayPeriod
    currency: Currency

    def annual_range(self, target: Currency) -> tuple[float, float]:
        # source -> USD -> target, then annualise the period.
        factor = PERIODS_PER_YEAR[self.period] * (FX_TO_USD[self.currency] / FX_TO_USD[target])
        return (self.low * factor, self.high * factor)


def _to_float(raw: str) -> float:
    return float(raw.replace(",", ""))


def _detect_currency(text: str, default: Currency) -> Currency:
    lowered = text.lower()
    for currency, token in _CURRENCY_TOKENS:
        if re.search(token, lowered):
            return currency
    return default


def _detect_period(text: str) -> PayPeriod | None:
    lowered = text.lower()
    for period, token in _PERIOD_TOKENS:
        if re.search(token, lowered):
            return period
    return None


def parse_pay_text(text: str, default_currency: Currency = Currency.USD) -> PayMention | None:
    """Pull a pay range out of free text. Returns None when no usable figure is stated.

    Handles the shapes that actually appear in postings: "Rs 45,000 - Rs 65,000
    per month", "$110,000 - $145,000 per year", "12-18 LPA", "Rs 600 per hour".
    "Negotiable" and "as per industry standards" return None on purpose: an
    unstated salary is a data point, not a number to invent.
    """
    if not text:
        return None
    lowered = text.lower()
    if any(word in lowered for word in ("negotiable", "as per industry", "competitive salary", "doe")):
        return None

    # "70k" style shorthand, common on remote boards: expand before parsing.
    text = re.sub(r"(?i)(\d+(?:\.\d+)?)\s*k\b", lambda m: str(int(float(m.group(1)) * 1000)), text)
    lowered = text.lower()

    # Lakhs per annum, the common Indian form: "8-12 LPA", "12 LPA".
    lpa = re.search(rf"{_NUM}\s*(?:-|to)\s*{_NUM}\s*lpa", lowered)
    if lpa:
        low, high = _to_float(lpa.group(1)), _to_float(lpa.group(2))
        return PayMention(low * 100_000, high * 100_000, PayPeriod.year, Currency.INR)
    single_lpa = re.search(rf"{_NUM}\s*lpa", lowered)
    if single_lpa:
        value = _to_float(single_lpa.group(1)) * 100_000
        return PayMention(value, value, PayPeriod.year, Currency.INR)
    lakh = re.search(rf"{_NUM}\s*(?:-|to)\s*{_NUM}\s*(?:l|lakh|lakhs)\b", lowered)
    if lakh:
        low, high = _to_float(lakh.group(1)) * 100_000, _to_float(lakh.group(2)) * 100_000
        return PayMention(low, high, PayPeriod.year, Currency.INR)

    period = _detect_period(lowered)
    currency = _detect_currency(lowered, default_currency)
    if period is None:
        return None

    # Restrict the number search to the sentence that carries the period token.
    currency_token = r"(?:₹|rs\.?|inr|\$|usd|£|gbp|€|eur)?\s*"
    sentences = re.split(r"(?<=[.;])\s+", text)
    for sentence in sentences:
        if _detect_period(sentence.lower()) is not period:
            continue
        pair = re.search(
            rf"{currency_token}{_NUM}\s*(?:-|–|to)\s*{currency_token}{_NUM}", sentence, re.IGNORECASE
        )
        if pair:
            low, high = _to_float(pair.group(1)), _to_float(pair.group(2))
        else:
            single = re.search(_NUM, sentence.replace(",", ""), re.IGNORECASE)
            if not single:
                continue
            low = high = _to_float(single.group(1))
        if low > high:
            low, high = high, low
        return PayMention(low, high, period, currency)
    return None


def posting_annual_range(posting: Posting, target: Currency) -> tuple[float, float] | None:
    """Best available annual range for a posting, in the target currency.

    Order of preference: employer-stated API fields, then pay written in the
    description. API fields flagged as predicted are skipped - an estimate from
    the job board is not a disclosure by the employer.
    """
    if (
        not posting.salary_is_predicted
        and posting.salary_min is not None
        and posting.salary_max is not None
        and posting.salary_period is not None
        and posting.salary_currency is not None
    ):
        mention = PayMention(
            low=posting.salary_min,
            high=posting.salary_max,
            period=posting.salary_period,
            currency=posting.salary_currency,
        )
        return mention.annual_range(target)

    stated_text = posting.salary_text or posting.description
    if stated_text:
        mention = parse_pay_text(stated_text, posting.salary_currency or target)
        if mention:
            return mention.annual_range(target)
    return None


# Below these annual figures a value cannot be a real salary for the currency, so
# it is treated as a parsing or data error rather than quoted. Real boards do
# return figures like "2" for a rupee amount, and a brief must not print them.
MIN_PLAUSIBLE_ANNUAL: dict[Currency, float] = {
    Currency.INR: 150_000,
    Currency.USD: 12_000,
    Currency.EUR: 12_000,
    Currency.GBP: 12_000,
    Currency.AED: 24_000,
    Currency.SGD: 12_000,
}


def is_plausible_annual(amount: float, currency: Currency) -> bool:
    return amount >= MIN_PLAUSIBLE_ANNUAL.get(currency, 10_000)


def quantile(sorted_values: list[float], q: float) -> float | None:
    """Linear-interpolated quantile on an already-sorted list."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def format_money(amount: float | None, currency: Currency) -> str:
    if amount is None:
        return "n/a"
    symbols = {Currency.INR: "₹", Currency.USD: "$", Currency.EUR: "€", Currency.GBP: "£",
               Currency.AED: "AED ", Currency.SGD: "S$"}
    symbol = symbols.get(currency, currency.value + " ")
    if currency == Currency.INR:
        # Indian convention: lakh for large annual figures.
        if amount >= 1_00_000:
            return f"{symbol}{amount / 1_00_000:.1f}L"
        return f"{symbol}{amount:,.0f}"
    if amount >= 1_000:
        return f"{symbol}{amount:,.0f}"
    return f"{symbol}{amount:,.2f}"
