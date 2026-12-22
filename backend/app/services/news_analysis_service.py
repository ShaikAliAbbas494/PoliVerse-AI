"""
Target-aware analysis of ONE news article (Phase 2, isolated).

What is analysed: the article's title and description only (the body is
never stored or read). The result describes how the ARTICLE TEXT frames
the target. It is not public opinion, not reader sentiment and not a
poll; it must never be added to YouTube comment counts.

* Target: canonical key from app.services.target_matcher (unknown or
  ambiguous targets are refused, as in news_crud.canonical_target).
* Mention: the shared alias matcher (no substring guessing).
* Sentiment: the existing CardiffNLP RoBERTa model, ENGLISH ONLY. Its
  score is the model's own softmax output for the chosen label.
* Stance: the existing keyword rules (stance_service.analyze_stance),
  which were written for social-media comments; recorded as
  stance_method "keyword_rules_comment_tuned_v1". Their score is a
  fixed rule weight, NOT a probability.
* Languages other than English: sentiment and stance are NOT analysed
  (both stored as NULL with a reason), never guessed and never given an
  invented confidence.
* Script safeguard: the language GNews reports is not trusted on its
  own. Even when it says "en", the text is analysed only if it is
  written in Latin script (script_check below). Telugu or other
  non-Latin text labelled "en" is stored unchanged but NOT analysed.
  Latin-script text in another language (e.g. romanised Telugu or
  French) cannot be recognised this way and is still analysed as
  English: a known limitation.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Callable, Optional

from app.news_crud import canonical_target
from app.services.news_normalizer import normalize_language, normalize_text
from app.services.stance_service import analyze_stance
from app.services.target_matcher import mentions_target

SENTIMENT_MODEL = "cardiffnlp/twitter-roberta-base-sentiment-latest"
STANCE_METHOD = "keyword_rules_comment_tuned_v1"
SUPPORTED_LANGUAGES = frozenset({"en"})
SENTIMENT_LABELS = ("Positive", "Neutral", "Negative")
STANCE_LABELS = ("Support", "Oppose", "Neutral", "Uncertain", "No Political Stance")
MAX_REASON_CHARS = 300

ANALYSIS_SCOPE = (
    "Describes how the article title and description frame the target. "
    "It is not public opinion and is never combined with YouTube comment counts."
)
NOT_ANALYZED_LANGUAGE = "Not analyzed: article language is not supported (English only)."
NOT_ANALYZED_UNKNOWN_LANGUAGE = "Not analyzed: article language is unknown."
NOT_ANALYZED_NO_LATIN_TEXT = "Not analyzed: the article text contains no English (Latin-script) words."
NOT_ANALYZED_SCRIPT = ("Not analyzed: the article text is written partly or wholly in {script} script, "
                       "although the provider reported English. The models read English only.")

# A text is analysed only if at most this share of its script characters
# is non-Latin. Script characters are letters and combining marks
# (Telugu vowel signs are marks, so they count); digits, punctuation,
# symbols, spaces and script-neutral combining accents do not.
# 10 % lets an English headline quote one short non-Latin name or word,
# but refuses a headline with a non-Latin phrase or sentence.
MAX_NON_LATIN_SHARE = 0.10


@dataclass(frozen=True)
class ScriptCheck:
    """Result of script_check(): counts of script characters by script."""

    latin: int
    non_latin: int
    main_non_latin_script: Optional[str]   # e.g. "Telugu", or None

    @property
    def non_latin_share(self) -> float:
        total = self.latin + self.non_latin
        return self.non_latin / total if total else 0.0

    @property
    def reason(self) -> Optional[str]:
        """None if the text may be analysed as English; else why not."""
        if self.non_latin and self.non_latin_share > MAX_NON_LATIN_SHARE:
            return NOT_ANALYZED_SCRIPT.format(script=self.main_non_latin_script)
        if not self.latin:
            return NOT_ANALYZED_NO_LATIN_TEXT
        return None


def _script_of(ch: str) -> Optional[str]:
    """Unicode script of a letter or mark from its character name; None if neutral."""
    # Compatibility forms count as their base letter, for this check only
    # (fullwidth "Ａ" and mathematical bold "𝐀" are Latin A).
    ch = unicodedata.normalize("NFKC", ch)[:1]
    if not ch or not unicodedata.category(ch).startswith(("L", "M")):
        return None
    name = unicodedata.name(ch, "")
    # accents and modifier letters (e.g. the apostrophe-like U+02BC) are shared by all scripts
    if not name or name.startswith(("COMBINING", "MODIFIER")):
        return None
    script = name.split(" ", 1)[0].split("-", 1)[0]  # "TELUGU", "LATIN", "CJK", ...
    return script


def _display_script(script: Optional[str]) -> Optional[str]:
    """'TELUGU' -> 'Telugu'; short acronyms such as 'CJK' stay upper case."""
    if not script:
        return None
    return script if len(script) <= 3 else script.title()


def script_check(text: str) -> ScriptCheck:
    """Count Latin and non-Latin script characters (explainable, no guessing)."""
    counts = Counter(script for script in map(_script_of, text or "") if script)
    latin = counts.pop("LATIN", 0)
    main = max(sorted(counts), key=counts.__getitem__) if counts else None
    return ScriptCheck(latin=latin, non_latin=sum(counts.values()),
                       main_non_latin_script=_display_script(main))


@dataclass(frozen=True)
class NewsAnalysisResult:
    """Keyword arguments for news_crud.save_news_analysis() (plus target)."""

    target: str
    target_mentioned: bool
    sentiment: Optional[str]
    sentiment_confidence: Optional[float]
    stance: Optional[str]
    stance_confidence: Optional[float]
    stance_reason: Optional[str]
    sentiment_model: Optional[str]
    stance_method: Optional[str]

    def as_save_kwargs(self) -> dict:
        return asdict(self)


def _default_sentiment(text: str) -> dict:
    # Imported lazily: loading the transformer model is slow.
    from app.services.sentiment_service import analyze_sentiment
    return analyze_sentiment(text)


def article_text(title, description=None) -> str:
    """The analysed text: normalised title and description."""
    parts = [normalize_text(title), normalize_text(description)]
    return " . ".join(part for part in parts if part)


def _score(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 1.0 else None


def analyze_article(title, description, language, target: str, *,
                    sentiment_fn: Optional[Callable[[str], dict]] = None,
                    stance_fn: Callable[..., dict] = analyze_stance) -> NewsAnalysisResult:
    """Analyse one article for one target. Raises ValueError for a bad target."""
    key = canonical_target(target)
    text = article_text(title, description)
    if not text:
        raise ValueError("An article needs a title to be analysed.")
    mentioned = mentions_target(text, key)
    lang = normalize_language(language)

    if lang not in SUPPORTED_LANGUAGES:
        reason = NOT_ANALYZED_UNKNOWN_LANGUAGE if lang is None else NOT_ANALYZED_LANGUAGE
    else:   # the reported language is not trusted alone: check the script too
        reason = script_check(text).reason
    if reason:
        return NewsAnalysisResult(
            target=key, target_mentioned=mentioned,
            sentiment=None, sentiment_confidence=None,
            stance=None, stance_confidence=None, stance_reason=reason,
            sentiment_model=None, stance_method=None,
        )

    sentiment = (sentiment_fn or _default_sentiment)(text) or {}
    label = sentiment.get("sentiment")
    if label in SENTIMENT_LABELS:
        sentiment_label, sentiment_score, model = label, _score(sentiment.get("confidence")), SENTIMENT_MODEL
    else:  # unknown output: not analysed, never guessed
        sentiment_label, sentiment_score, model = None, None, None

    stance = stance_fn(text, target=key) or {}
    stance_label = stance.get("stance") if stance.get("stance") in STANCE_LABELS else None
    return NewsAnalysisResult(
        target=key,
        target_mentioned=mentioned,
        sentiment=sentiment_label,
        sentiment_confidence=sentiment_score if sentiment_label else None,
        stance=stance_label,
        stance_confidence=_score(stance.get("confidence")) if stance_label else None,
        stance_reason=normalize_text(stance.get("reason"), MAX_REASON_CHARS) if stance_label else None,
        sentiment_model=model,
        stance_method=STANCE_METHOD if stance_label else None,
    )
