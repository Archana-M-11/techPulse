"""Trending topics = the words and word-pairs that show up most in recent titles.

Higher-scoring stories count for more, so a topic in one 500-point story can
beat a topic in three 1-point stories (but not by a huge margin: log scale).
"""

import math
import re
from collections import Counter

from app.schemas.article import TrendingTopic

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9.+#-]*[A-Za-z0-9+#]|[A-Za-z]")

_STOPWORDS = set(
    """
    a an the and or but if then than so of to in on at by for with without from into over under
    about after before between through during up down out off again further once here there when
    where why how all any both each few more most other some such no nor not only own same too very
    can will just don should now is are was were be been being have has had do does did this that
    these those it its it's i you he she we they them his her our your their what which who whom
    as via vs says say said new use using used get gets got make makes made one two first
    show hn ask launch launches launched introduces introducing announces announced
    why's what's who's top best latest news week today year years day days
    """.split()
)


def _tokens(title: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(title)]


def trending_topics(
    titles_with_scores: list[tuple[str, int]], limit: int = 10, min_mentions: int = 2
) -> list[TrendingTopic]:
    weights: Counter[str] = Counter()
    mentions: Counter[str] = Counter()

    for title, score in titles_with_scores:
        weight = 1 + math.log10(1 + max(score, 0))
        words = _tokens(title)
        candidates: set[str] = set()
        for i, word in enumerate(words):
            if word in _STOPWORDS or len(word) < 2:
                continue
            candidates.add(word)
            if i + 1 < len(words):
                nxt = words[i + 1]
                if nxt not in _STOPWORDS and len(nxt) >= 2:
                    candidates.add(f"{word} {nxt}")
        # A set means a topic counts once per title, however often it repeats.
        for topic in candidates:
            weights[topic] += weight
            mentions[topic] += 1

    ranked = [t for t in weights if mentions[t] >= min_mentions]
    ranked.sort(key=lambda t: (weights[t], mentions[t]), reverse=True)

    # A single word that almost always appears inside one specific word-pair
    # is redundant: keep "rust compiler", drop "compiler" (and "rust") if the
    # pair covers at least 80% of their mentions.
    pairs = [t for t in ranked if " " in t]
    chosen = [
        t
        for t in ranked
        if " " in t or not any(t in p.split() and mentions[p] >= 0.8 * mentions[t] for p in pairs)
    ]

    return [TrendingTopic(topic=t, mentions=mentions[t]) for t in chosen[:limit]]
