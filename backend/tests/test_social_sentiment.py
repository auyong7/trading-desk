from ingest.social_sentiment import score_apewisdom


def test_score_positive_ratio():
    row = {"mentions": 10, "upvotes": 50}
    assert score_apewisdom(row) == 0.5


def test_score_negative_ratio():
    row = {"mentions": 2, "upvotes": -5}
    assert score_apewisdom(row) == -0.25


def test_score_negative_ratio_clamped_to_minus_one():
    row = {"mentions": 2, "upvotes": -50}
    assert score_apewisdom(row) == -1.0


def test_score_clamped_to_one():
    row = {"mentions": 33, "upvotes": 3135}
    assert score_apewisdom(row) == 1.0


def test_score_zero_mentions_does_not_divide_by_zero():
    row = {"mentions": 0, "upvotes": 0}
    assert score_apewisdom(row) == 0.0
