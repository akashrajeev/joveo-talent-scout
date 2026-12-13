from talent_scout.models import Currency, PayPeriod, Posting
from talent_scout.pay import PayMention, parse_pay_text, posting_annual_range, quantile


def test_monthly_pay_is_annualised():
    mention = parse_pay_text("Pay: Rs 45,000 - Rs 65,000 per month.", Currency.INR)
    assert mention is not None
    assert mention.period is PayPeriod.month
    low, high = mention.annual_range(Currency.INR)
    assert low == 45_000 * 12
    assert high == 65_000 * 12


def test_hourly_pay_is_annualised_at_2080_hours():
    mention = parse_pay_text("Contract: $60 - $75 per hour.", Currency.USD)
    assert mention.period is PayPeriod.hour
    low, high = mention.annual_range(Currency.USD)
    assert low == 60 * 2080
    assert high == 75 * 2080


def test_lpa_is_annual_inr():
    mention = parse_pay_text("CTC: 8-12 LPA depending on experience.", Currency.USD)
    assert mention.currency is Currency.INR
    assert mention.period is PayPeriod.year
    assert mention.annual_range(Currency.INR) == (800_000, 1_200_000)


def test_negotiable_is_not_a_number():
    assert parse_pay_text("Compensation: negotiable, discussed at interview.", Currency.INR) is None
    assert parse_pay_text("Compensation: DOE, full benefits from day one.", Currency.USD) is None


def test_currency_conversion_direction():
    """USD -> INR must multiply, not divide."""
    mention = PayMention(low=100_000, high=120_000, period=PayPeriod.year, currency=Currency.USD)
    low, high = mention.annual_range(Currency.INR)
    assert 8_000_000 < low < 8_800_000
    assert 9_600_000 < high < 10_500_000


def test_predicted_salary_is_not_a_disclosure():
    posting = Posting(
        id="x",
        title="Data Analyst",
        company="Acme",
        location="Bangalore",
        salary_min=900_000,
        salary_max=1_100_000,
        salary_currency=Currency.INR,
        salary_period=PayPeriod.year,
        salary_is_predicted=True,
    )
    assert posting_annual_range(posting, Currency.INR) is None


def test_description_pay_is_used_when_fields_are_missing():
    posting = Posting(
        id="y",
        title="Data Analyst",
        company="Acme",
        location="Bangalore",
        description="Pay: Rs 50,000 - Rs 70,000 per month.",
        salary_currency=Currency.INR,
    )
    low, high = posting_annual_range(posting, Currency.INR)
    assert (low, high) == (600_000, 840_000)


def test_quantile_interpolates():
    values = [10.0, 20.0, 30.0, 40.0]
    assert quantile(values, 0.5) == 25.0
    assert quantile(values, 0.0) == 10.0
    assert quantile(values, 1.0) == 40.0
    assert quantile([], 0.5) is None
