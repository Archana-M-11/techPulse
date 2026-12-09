from app.processing.categorize import categorize
from app.processing.dedupe import dedupe, make_dedupe_key, normalize_url, titles_similar
from app.processing.normalize import process
from app.processing.trending import trending_topics
from tests.conftest import make_raw

# ---- URL normalization & dedupe -------------------------------------------


def test_normalize_url_ignores_tracking_scheme_www_and_trailing_slash():
    a = normalize_url("https://www.Example.com/a/?utm_source=x&id=2&fbclid=abc#top")
    b = normalize_url("http://example.com/a?id=2")
    assert a == b


def test_normalize_url_keeps_meaningful_query_params():
    assert normalize_url("https://example.com/p?id=1") != normalize_url(
        "https://example.com/p?id=2"
    )


def test_dedupe_key_falls_back_to_source_id_without_url():
    article = make_raw(1, url=None, source="hackernews", source_id="42")
    assert make_dedupe_key(article) == "hackernews:42"


def test_titles_similar():
    assert titles_similar("OpenAI releases GPT-5!", "OpenAI Releases GPT-5")
    assert titles_similar(
        "Google announces new Gemini model for developers",
        "Google announces a new Gemini model for developers",
    )
    assert not titles_similar("Rust 2.0 released", "Python 4.0 released")
    assert not titles_similar("", "anything")


def test_dedupe_removes_same_url_and_keeps_highest_score():
    low = process(make_raw(1, url="https://example.com/a?utm_source=x", score=5))
    high = process(make_raw(2, url="https://www.example.com/a", score=500))
    kept, removed = dedupe([low, high])
    assert removed == 1
    assert kept[0].score == 500


def test_dedupe_removes_same_story_with_different_urls():
    a = process(make_raw(1, title="Apple unveils new M5 chip lineup", url="https://a.com/1"))
    b = process(make_raw(2, title="Apple unveils new M5 chip lineup!", url="https://b.com/2"))
    other = process(
        make_raw(3, title="Totally different headline about Rust", url="https://c.com/3")
    )
    kept, removed = dedupe([a, b, other])
    assert removed == 1
    assert len(kept) == 2


def test_dedupe_against_existing_titles_but_keeps_same_key_for_updates():
    fresh = process(make_raw(1, title="Big news about Kubernetes", url="https://a.com/k"))
    same_key = {fresh.dedupe_key: "Big news about Kubernetes"}
    kept, removed = dedupe([fresh], existing_titles=same_key)
    assert (len(kept), removed) == (1, 0)  # same article: let the DB update its score

    other_key = {"another.com/x": "Big news about Kubernetes"}
    kept, removed = dedupe([fresh], existing_titles=other_key)
    assert (len(kept), removed) == (0, 1)  # same story under another URL: drop


# ---- categorization ---------------------------------------------------------


def test_categorize_by_keywords():
    cases = {
        "OpenAI launches new ChatGPT agent": "AI",
        "New ransomware attack hits hospital, CVE-2026 exploited": "Cybersecurity",
        "Django 6.0 released with async improvements": "Python",
        "Startup raises $20M Series A": "Startups",
        "Kubernetes 1.40 and Terraform changes on AWS": "Cloud",
        "React and TypeScript tips for CSS layouts": "Web Development",
        "PyTorch adds faster training for neural networks": "Machine Learning",
    }
    for title, expected in cases.items():
        assert categorize(make_raw(1, title=title)) == expected, title


def test_categorize_uses_hint_then_other():
    assert categorize(make_raw(1, title="Quarterly report", category_hint="Cloud")) == "Cloud"
    assert categorize(make_raw(1, title="Quarterly report")) == "Other"


def test_categorize_does_not_match_inside_words():
    # "ai" must not match inside "said", "uv" not inside "luvs"
    assert categorize(make_raw(1, title="He said the mailbox was empty")) == "Other"


# ---- normalize ----------------------------------------------------------------


def test_process_cleans_html_sets_publisher_and_category():
    raw = make_raw(
        1,
        title="  Show   HN: a Python   tool ",
        text="<p>Hello <b>world</b></p>",
        url="https://www.cool-site.dev/x",
    )
    processed = process(raw)
    assert processed.title == "Show HN: a Python tool"
    assert processed.text == "Hello world"
    assert processed.publisher == "cool-site.dev"
    assert processed.category == "Python"
    assert processed.dedupe_key == "cool-site.dev/x"


def test_process_publisher_fallback_for_text_posts():
    assert process(make_raw(1, url=None)).publisher == "Hacker News"


# ---- trending --------------------------------------------------------------------


def test_trending_topics_ranks_repeated_terms_and_ignores_stopwords():
    titles = [
        ("OpenAI releases new model", 300),
        ("OpenAI model beats benchmark", 120),
        ("Why Rust is great", 10),
        ("The OpenAI API gets cheaper", 50),
    ]
    topics = trending_topics(titles, limit=5)
    names = [t.topic for t in topics]
    assert "openai" in names
    assert "the" not in names and "new" not in names
    top = next(t for t in topics if t.topic == "openai")
    assert top.mentions == 3


def test_trending_requires_two_mentions():
    assert trending_topics([("Singular unique words only", 5)]) == []
