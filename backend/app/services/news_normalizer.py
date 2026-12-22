"""
Provider article -> the values stored in news_articles (Phase 2, isolated).

* Article URLs: http/https only, a host, no credentials, no control
  characters or spaces, at most 2048 bytes (the database CHECK is in
  bytes). Scheme and host are lower-cased and the #fragment dropped,
  so trivial variants of one URL are stored once.
* Text: Unicode NFC, control characters removed, whitespace collapsed,
  length-capped. Only the title and description are kept; the article
  body is never stored.
* content_hash: SHA-256 (hex) of the case-folded normalised title and
  description, to group the same story under different URLs.
* published_at: timezone-aware UTC datetime, or None when the provider
  gives no time zone (a naive time cannot be placed correctly).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

PROVIDER_GNEWS = "gnews"

MAX_URL_BYTES = 2048
MAX_TITLE_CHARS = 1000
MAX_DESCRIPTION_CHARS = 4000
MAX_SOURCE_NAME_CHARS = 300
MAX_PROVIDER_ID_CHARS = 255

_LANGUAGE = re.compile(r"^[a-z]{2,3}(-[a-z]{2})?$")
_CONTROL = {"Cc", "Cf", "Cs", "Co", "Cn"}
# Zero-width non-joiner / joiner are part of Indic (e.g. Telugu) spelling.
_KEEP_FORMAT = {"‌", "‍"}
_WHITESPACE = re.compile(r"\s+")


class ArticleRejected(ValueError):
    """The provider article cannot be stored safely."""


@dataclass(frozen=True)
class NormalizedArticle:
    """Exactly the columns news_crud.upsert_article() writes (no body)."""

    provider: str
    provider_article_id: Optional[str]
    source_name: Optional[str]
    source_url: Optional[str]
    title: str
    description: Optional[str]
    article_url: str
    language: Optional[str]
    published_at: Optional[datetime]
    content_hash: str
    author: Optional[str] = None


# -----------------------------------------
# TEXT
# -----------------------------------------

def normalize_text(value, max_chars: Optional[int] = None) -> Optional[str]:
    """NFC, no control characters, single spaces, stripped; None if empty."""
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value))
    text = "".join(" " if unicodedata.category(ch) in _CONTROL and not ch.isspace()
                   and ch not in _KEEP_FORMAT else ch for ch in text)
    text = _WHITESPACE.sub(" ", text).strip()
    if max_chars is not None and len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text or None


def content_hash(title, description=None) -> str:
    """SHA-256 hex of the case-folded normalised title and description."""
    parts = [(normalize_text(title) or "").casefold(), (normalize_text(description) or "").casefold()]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


# -----------------------------------------
# URL
# -----------------------------------------

def validate_article_url(value) -> str:
    """A storable http(s) URL, or ArticleRejected."""
    if not isinstance(value, str):
        raise ArticleRejected("URL is not text")
    url = value.strip()
    if not url:
        raise ArticleRejected("URL is empty")
    if any(ch.isspace() or unicodedata.category(ch) in _CONTROL for ch in url):
        raise ArticleRejected("URL contains spaces or control characters")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018  (raises ValueError on a bad port)
    except ValueError:
        raise ArticleRejected("URL cannot be parsed") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ArticleRejected("URL scheme must be http or https")
    if not host:
        raise ArticleRejected("URL has no host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ArticleRejected("URL must not contain credentials")
    netloc = parts.netloc.lower()
    normalized = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
    if len(normalized.encode("utf-8")) > MAX_URL_BYTES:
        raise ArticleRejected(f"URL is longer than {MAX_URL_BYTES} bytes")
    return normalized


def optional_url(value) -> Optional[str]:
    """Like validate_article_url, but an unusable URL becomes None."""
    try:
        return validate_article_url(value)
    except ArticleRejected:
        return None


# -----------------------------------------
# TIME / LANGUAGE
# -----------------------------------------

def parse_published_at(value) -> Optional[datetime]:
    """ISO 8601 with a zone ('Z' or offset) -> aware UTC datetime; else None."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None or moment.utcoffset() is None:
        return None
    return moment.astimezone(timezone.utc)


def normalize_language(value) -> Optional[str]:
    text = (normalize_text(value) or "").lower()
    return text if _LANGUAGE.match(text) and len(text) <= 10 else None


# -----------------------------------------
# GNEWS ARTICLE
# -----------------------------------------

def normalize_gnews_article(article, requested_language: Optional[str] = None) -> NormalizedArticle:
    """
    A validated GNewsArticle (app.services.gnews_client) -> NormalizedArticle.
    Raises ArticleRejected when the title or URL is unusable.
    """
    title = normalize_text(getattr(article, "title", None), MAX_TITLE_CHARS)
    if not title:
        raise ArticleRejected("title is empty")
    description = normalize_text(getattr(article, "description", None), MAX_DESCRIPTION_CHARS)
    article_url = validate_article_url(getattr(article, "url", None))

    source = getattr(article, "source", None)
    provider_id = normalize_text(getattr(article, "id", None))
    if provider_id is not None and len(provider_id) > MAX_PROVIDER_ID_CHARS:
        provider_id = None

    return NormalizedArticle(
        provider=PROVIDER_GNEWS,
        provider_article_id=provider_id,
        source_name=normalize_text(getattr(source, "name", None), MAX_SOURCE_NAME_CHARS),
        source_url=optional_url(getattr(source, "url", None)),
        title=title,
        description=description,
        article_url=article_url,
        language=normalize_language(getattr(article, "lang", None) or requested_language),
        published_at=parse_published_at(getattr(article, "publishedAt", None)),
        content_hash=content_hash(title, description),
    )
