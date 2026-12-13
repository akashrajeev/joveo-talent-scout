from talent_scout import offline
from talent_scout.models import Currency, HiringRequest, QA


def test_clear_request_asks_nothing():
    result = offline.parse_request("Data Analyst, Bangalore")
    assert result.request.is_clear
    assert result.questions == []
    assert result.request.country_code == "in"
    assert result.request.currency is Currency.INR


def test_generic_role_and_region_both_get_questions():
    result = offline.parse_request("Engineer, Texas")
    assert not result.request.is_clear
    ids = [q.id for q in result.questions]
    assert ids == ["role_discipline", "location_scope"]
    assert len(result.questions) <= 3


def test_qualified_title_is_not_ambiguous():
    result = offline.parse_request("Software Engineer, Texas")
    assert [q.id for q in result.questions] == ["location_scope"]


def test_answers_are_merged_into_the_request():
    parsed = offline.parse_request("Engineer, Texas")
    answers = [
        QA(id="role_discipline", question="q", answer="Software engineer"),
        QA(id="location_scope", question="q", answer="Austin"),
    ]
    updated = offline.apply_answers(parsed.request, answers, parsed.questions)
    assert updated.role_title == "Software Engineer"
    assert updated.location == "Austin, Texas, United States"
    assert updated.country_code == "us"
    assert updated.currency is Currency.USD
    assert updated.is_clear


def test_vague_answer_falls_back_to_default_and_records_it():
    parsed = offline.parse_request("Engineer, Texas")
    answers = [
        QA(id="role_discipline", question="q", answer="not sure"),
        QA(id="location_scope", question="q", answer="whatever"),
    ]
    updated = offline.apply_answers(parsed.request, answers, parsed.questions)
    assert updated.role_title == "Software Engineer"
    assert updated.is_clear
    assert any("vague" in note for note in updated.ambiguity_notes)


def test_remembered_location_fills_a_missing_one():
    parsed = offline.parse_request("Data Analyst", {"default_location": "Bangalore"})
    assert parsed.request.location == "Bangalore"
    assert any("remembered" in note for note in parsed.request.ambiguity_notes)


def test_location_currency_beats_remembered_currency():
    parsed = offline.parse_request("Data Analyst, Austin", {"currency": "INR"})
    assert parsed.request.currency is Currency.USD


def test_broaden_levels_widen_window_and_geography():
    request = HiringRequest(role_title="Data Analyst", location="Bangalore, Karnataka, India", country_code="in")
    level0 = offline.plan(request, 0)
    level1 = offline.plan(request, 1)
    level2 = offline.plan(request, 2)
    assert level0.days_back == 30 and level1.days_back == 60 and level2.days_back == 90
    assert level2.location == "Karnataka, India"
    assert len(level1.titles) > 1
