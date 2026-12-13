from talent_scout.analysis import skill_stats
from talent_scout.models import PostingSignal
from talent_scout.skills import canonicalise, extract_skills


def test_spelling_variants_merge_to_one_skill():
    text = "We use Postgres, PostgreSQL and psql daily."
    assert extract_skills(text) == ["PostgreSQL"]
    assert canonicalise("postgres") == "PostgreSQL"
    assert canonicalise("k8s") == "Kubernetes"


def test_a_posting_counts_once_per_skill():
    signals = {
        "a": PostingSignal(posting_id="a", skills=["SQL", "sql", "Postgres", "PostgreSQL"]),
        "b": PostingSignal(posting_id="b", skills=["SQL"]),
    }
    stats = {s.skill: s for s in skill_stats(signals, analysed=2)}
    assert stats["SQL"].postings == 2
    assert stats["SQL"].share == 1.0
    assert stats["PostgreSQL"].postings == 1


def test_word_boundaries_do_not_over_match():
    # "Go" must not match "go to market", and "R" must not match "reporting".
    assert extract_skills("Go to market strategy for reporting") == []
