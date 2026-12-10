"""
Shared political target alias table and matcher.

Used by both the YouTube router (target relevance counts)
and the stance service (target mention check), so the two
can never disagree about whether a comment mentions a target.

Matching rules depend on the kind of alias:

- acronyms   e.g. kcr, brs, bjp
    * whole word, also spaced / dotted:  k c r, k.c.r, k. c. r
    * also matched INSIDE joined words (jaikcr, kcrsir, kcrrr),
      except inside @social-media handles (@kcreativestudio)
- words      e.g. inc, trs
    * whole word only (spaced / dotted allowed for trs),
      so "inc" never matches since / including / gurinchi
      and "trs" never matches inside joined words
- patterns   regex phrases with spelling variants
    * e.g. bharat / bharath / bharata / bharatha rashtra /
      rastra samithi / samiti, and Telugu vowel-length variants
- substrings names and Telugu aliases
    * plain substring, so "revanthanna" and Telugu words with
      attached suffixes (కేసీఆర్ గారు, బీజేపీ కి) still match

Bare domains (kcrfans.com) and email addresses (kcr@gmail.com)
are removed before matching, so an acronym inside them never
counts as a mention.

User-entered targets are resolved strictly (resolve_target):
the whole input must be one known leader or party, optionally
with a title such as CM / garu / party.
"""

import re
from functools import lru_cache


# -----------------------------------------
# ALIAS TABLE
# -----------------------------------------

TARGET_ALIASES = {

    "revanth reddy": {
        "acronyms": [],
        "words": [],
        "patterns": [
            r"revanth?\s+reddy",          # revanth reddy, revant reddy
        ],
        "substrings": [
            "revanth",                    # revanth, cm revanth, revanthanna
            "రేవంత్ రెడ్డి",
            "రేవంత్",
            "రేవంతన్న",
            "రేవంత్ అన్న",
            "సీఎం రేవంత్",
        ],
    },

    "kcr": {
        "acronyms": ["kcr"],
        "words": [],
        "patterns": [
            # chandrasekhar / chandrashekar / chandrasekar /
            # chandrashekhar / chandrashekher / chandrasekhara
            # + rao, also joined: chandrasekharrao, chandrasekharao
            r"chandra\s*s(?:h)?e(?:kh|k)[ae]?r(?:a)?(?:\s*rao|ao)",
            # కేసీఆర్ / కెసిఆర్ / కేసిఆర్ / కెసీఆర్,
            # also spaced / dotted: కే సీ ఆర్, కే.సీ.ఆర్
            r"క[ేె][\s.]*స[ీి][\s.]*ఆర్",
            # చంద్రశేఖర్ రావు / చంద్రశేఖర రావు / చంద్రశేఖరరావు
            r"చంద్రశేఖర్?\s*రావు",
        ],
        "substrings": [
            "కేసీఆర్",
            "కెసిఆర్",
            "కేసిఆర్",
            "కెసీఆర్",
            "చంద్రశేఖర్ రావు",
            "చంద్రశేఖర రావు",
            "చంద్రశేఖరరావు",
        ],
    },

    "bjp": {
        "acronyms": ["bjp"],
        "words": [],
        "patterns": [
            r"bharatiya\s+janata",
        ],
        "substrings": [
            "బీజేపీ",
            "బిజెపి",
            "భాజపా",
            "భారతీయ జనతా",
        ],
    },

    "congress": {
        "acronyms": [],
        "words": ["inc"],
        "patterns": [
            r"grand\s+old\s+party",
            r"indian\s+national\s+congress",
        ],
        "substrings": [
            "congress",                   # also indian national congress
            "కాంగ్రెస్",
        ],
    },

    "brs": {
        "acronyms": ["brs"],
        "words": ["trs"],                 # former name of BRS
        "patterns": [
            # bharat / bharath / bharata / bharatha,
            # rashtra / rastra / raashtra, samithi / samiti /
            # samithy; also telangana rashtra samithi
            r"(?:bharat(?:h|a|ha)?|telangana)\s*raa?s?h?tra\s*samit(?:h)?[iy]",
            # బీఆర్ఎస్ / బిఆర్ఎస్ / టీఆర్ఎస్ / టిఆర్ఎస్,
            # also spaced / dotted: బీ ఆర్ ఎస్
            r"[బట][ీి][\s.]*ఆర్[\s.]*ఎస్",
        ],
        "substrings": [
            "బీఆర్ఎస్",
            "బిఆర్ఎస్",
            "టీఆర్ఎస్",
            "టిఆర్ఎస్",
            "భారత రాష్ట్ర సమితి",
            "తెలంగాణ రాష్ట్ర సమితి",
        ],
    },
}


# Titles and fillers allowed around a user-entered target,
# e.g. "CM Revanth", "KCR garu", "BJP party",
# "Anumula Revanth Reddy", "Kalvakuntla Chandrashekar Rao".
_TARGET_PREFIXES = (
    "cm", "sri", "shri", "mr", "k", "kalvakuntla", "anumula", "సీఎం",
)
_TARGET_SUFFIXES = (
    "garu", "sir", "anna", "ji", "party", "గారు", "పార్టీ",
)
# Also accepted when joined: "revanthanna", "kcrsir", "kcrgaru".
_TARGET_JOINED_SUFFIXES = ("anna", "garu", "sir")


# -----------------------------------------
# HELPERS
# -----------------------------------------

# Letters/digits/underscore that make a match part of a longer word.
_NOT_WORD_BEFORE = r"(?<![a-z0-9_])"
_NOT_WORD_AFTER = r"(?![a-z0-9_])"

# Social-media handle such as @kcreativestudio
_HANDLE = re.compile(r"@[\w.\-]+")

# Email address such as kcr@gmail.com
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")

# Bare domain such as kcrfans.com or www-less site.in/kcr
_DOMAIN = re.compile(
    r"(?<![\w@.])(?:[a-z0-9][\w\-]*\.)+"
    r"(?:com|in|org|net|co|io|me|tv|ly|be|gl|info|app|xyz|online|site|live)"
    r"(?![a-z0-9_])(?:/\S*)?"
)

# Punctuation allowed around a user-entered target: "(BRS)", "K.C.R."
_EDGE_PUNCT = " \t\n.,!?;:'\"()[]{}-"


def normalize_text(text: str) -> str:

    if not text:
        return ""

    return re.sub(r"\s+", " ", text.lower()).strip()


def _scrub(normalized: str) -> str:
    # Remove emails first (they contain @), then bare domains.
    text = _EMAIL.sub(" ", normalized)
    return _DOMAIN.sub(" ", text)


def _spaced_regex(letters: str) -> str:
    # k c r / k.c.r / k. c. r / kcr  as a whole word
    core = r"[\s.]*".join(re.escape(ch) for ch in letters)
    return _NOT_WORD_BEFORE + core + _NOT_WORD_AFTER


def _compile(spec: dict) -> dict:
    return {
        "acronym_whole": [
            re.compile(_spaced_regex(a)) for a in spec["acronyms"]
        ],
        "acronym_embedded": list(spec["acronyms"]),
        "words": [
            re.compile(_spaced_regex(w)) if w == "trs"
            else re.compile(_NOT_WORD_BEFORE + re.escape(w) + _NOT_WORD_AFTER)
            for w in spec["words"]
        ],
        "patterns": [re.compile(p) for p in spec["patterns"]],
        "substrings": [s.lower() for s in spec["substrings"]],
    }


_COMPILED = {
    key: _compile(spec)
    for key, spec in TARGET_ALIASES.items()
}


def _matches_key(normalized: str, key: str) -> bool:
    """Does the text MENTION the target anywhere (comment rules)?"""

    rules = _COMPILED[key]
    text = _scrub(normalized)

    if any(rx.search(text) for rx in rules["acronym_whole"]):
        return True

    if rules["acronym_embedded"]:
        # Joined mentions (jaikcr, kcrsir) count, but not
        # text inside @handles (@kcreativestudio).
        without_handles = _HANDLE.sub(" ", text)
        if any(a in without_handles for a in rules["acronym_embedded"]):
            return True

    if any(rx.search(text) for rx in rules["words"]):
        return True

    if any(rx.search(text) for rx in rules["patterns"]):
        return True

    return any(s in text for s in rules["substrings"])


def _is_exact_alias(candidate: str, key: str) -> bool:
    """Is the WHOLE candidate one alias of the target (entry rules)?"""

    rules = _COMPILED[key]

    if candidate == key:
        return True

    for rx in rules["acronym_whole"] + rules["words"] + rules["patterns"]:
        if rx.fullmatch(candidate):
            return True

    return candidate in rules["substrings"]


def _target_candidates(normalized: str):
    """The input, then the input with titles / fillers removed."""

    candidate = normalized.strip(_EDGE_PUNCT)
    yield candidate

    changed = True
    while changed and candidate:
        changed = False
        for prefix in _TARGET_PREFIXES:
            for sep in (" ", ". "):
                if candidate.startswith(prefix + sep):
                    candidate = candidate[len(prefix + sep):].strip(_EDGE_PUNCT)
                    changed = True
        for suffix in _TARGET_SUFFIXES:
            if candidate.endswith(" " + suffix):
                candidate = candidate[: -len(suffix) - 1].strip(_EDGE_PUNCT)
                changed = True
        for suffix in _TARGET_JOINED_SUFFIXES:
            if len(candidate) > len(suffix) and candidate.endswith(suffix):
                candidate = candidate[: -len(suffix)].strip(_EDGE_PUNCT)
                changed = True
        if changed and candidate:
            yield candidate


# -----------------------------------------
# PUBLIC API
# -----------------------------------------

@lru_cache(maxsize=256)
def resolve_target(target: str):
    """
    Map a user-entered target to its alias-table key, strictly:
    the whole input must be one accepted alias of ONE known
    leader or party (KCR, K.C.R, CM Revanth, TRS,
    Telangana Rashtra Samithi, BJP party ...).

    Returns None for unknown targets (Harish, KTR), for inputs
    naming several targets (BRS KCR) and for inputs with
    unrelated extra words (Harish Rao BRS).
    """

    normalized = normalize_text(target)

    if not normalized:
        return None

    for candidate in _target_candidates(normalized):
        found = [
            key for key in TARGET_ALIASES
            if _is_exact_alias(candidate, key)
        ]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None

    return None


def mentioned_targets(text: str) -> list:
    """Alias-table keys of every known target the text mentions."""

    normalized = normalize_text(text)

    if not normalized:
        return []

    return [
        key for key in TARGET_ALIASES
        if _matches_key(normalized, key)
    ]


def is_ambiguous_target(target: str) -> bool:
    """
    True when a user-entered target does not resolve to one
    known target but still mentions one or more of them,
    e.g. "BRS KCR", "KCR vs Revanth", "Harish Rao BRS".
    Plain unknown targets such as "Harish" are not ambiguous.
    """

    return resolve_target(target) is None and bool(mentioned_targets(target))


def mentions_target(text: str, target: str) -> bool:
    """
    True when the comment mentions the target.
    Unknown targets fall back to a plain substring match
    on the target text (the previous behaviour).
    """

    normalized = normalize_text(text)

    if not normalized:
        return False

    key = resolve_target(target)

    if key is None:
        normalized_target = normalize_text(target)
        return bool(normalized_target) and normalized_target in normalized

    return _matches_key(normalized, key)


def mentions_other_target(text: str, target: str) -> bool:
    """
    True when the comment mentions any known target
    other than the given one. For an unknown target every
    known target counts as "other" (same as the previous
    stance-service behaviour).
    """

    normalized = normalize_text(text)

    if not normalized:
        return False

    current = resolve_target(target)

    return any(
        _matches_key(normalized, key)
        for key in TARGET_ALIASES
        if key != current
    )
