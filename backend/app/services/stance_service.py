import re


# -----------------------------------------
# POLITICAL STANCE CATEGORIES
# -----------------------------------------

SUPPORT = "Support"
OPPOSE = "Oppose"
NEUTRAL = "Neutral"
NO_POLITICAL_STANCE = "No Political Stance"
UNCERTAIN = "Uncertain"


# -----------------------------------------
# KNOWN TARGET ALIASES
# -----------------------------------------
# One shared alias table and matcher for the
# whole app: app/services/target_matcher.py

from app.services.target_matcher import (  # noqa: E402
    TARGET_ALIASES,
    resolve_target,
    mentions_target as shared_mentions_target,
    mentions_other_target,
    mentioned_targets
)


# -----------------------------------------
# OTHER POLITICAL TERMS
# -----------------------------------------

GENERAL_POLITICAL_TERMS = [
    "government",
    "minister",
    "chief minister",
    "cm",
    "party",
    "election",
    "politics",
    "political",
    "leader",
    "congress",
    "bjp",
    "brs",
    "kcr",
    "revanth",
    "revanth reddy",
    "రాజకీయ",
    "ప్రభుత్వం",
    "ఎన్నికలు",
    "పార్టీ"
]


# -----------------------------------------
# SUPPORT KEYWORDS
# -----------------------------------------

SUPPORT_TERMS = [
    "support",
    "supporting",
    "supports",
    "fully support",
    "i support",
    "good",
    "great",
    "best",
    "excellent",
    "love",
    "like",
    "liked",
    "proud",
    "jai",
    "zindabad",
    "జై",
    "జిందాబాద్",
    "మద్దతు",
    "మంచి",
    "మంచోడు",
    "చాలా మంచి",
    "అభినందనలు",
    "విజయం"
]


# -----------------------------------------
# OPPOSITION KEYWORDS
# -----------------------------------------

OPPOSE_TERMS = [
    "oppose",
    "opposing",
    "opposes",
    "against",
    "i oppose",
    "worst",
    "bad",
    "failed",
    "failure",
    "hate",
    "dislike",
    "useless",
    "waste",
    "cheated",
    "fraud",
    "lie",
    "lies",
    "liar",
    "liars",
    "down down",
    "వ్యతిరేకం",
    "వ్యతిరేకంగా",
    "విఫలమైంది",
    "చెత్త",
    "మోసం",
    "అబద్ధం",
    "అబద్ధాలే"
]


# -----------------------------------------
# NON-POLITICAL / NO-STANCE PHRASES
# -----------------------------------------

NO_STANCE_TERMS = [
    "i don't support any party",
    "i do not support any party",
    "no comments",
    "i don't know",
    "i do not know",
    "not interested in politics"
]


# -----------------------------------------
# NEGATION
# -----------------------------------------
# English negators come BEFORE the keyword:
#   "not good", "never support", "don't like"
ENGLISH_NEGATORS = {
    "not", "no", "never", "nothing", "nobody", "neither", "nor",
    "without", "hardly", "cannot",
    "dont", "doesnt", "didnt", "isnt", "wasnt", "arent", "werent",
    "cant", "couldnt", "wont", "wouldnt", "shouldnt", "aint",
}
ENGLISH_NEGATION_WINDOW = 3

# Telugu / romanized Telugu negators come AFTER the keyword:
#   "మంచిది కాదు", "మద్దతు లేదు", "kcr manchodu kadu", "good kadu"
TELUGU_NEGATORS = {
    "కాదు", "కాదని", "లేదు", "లేడు", "లేరు", "వద్దు",
    "kadu", "kaadu", "kadhu", "kaadhu",
    "ledu", "ledhu", "vaddu", "vadhu",
}
TELUGU_NEGATION_WINDOW = 2
# Negator joined to the word: "మంచిదికాదు", "మద్దతులేదు"
TELUGU_JOINED_NEGATORS = ("కాదు", "లేదు", "లేడు", "లేరు", "వద్దు")


# -----------------------------------------
# TOKEN-AWARE KEYWORD MATCHING
# -----------------------------------------
# English: whole words / whole-word phrases, so "bad" never
# matches "hyderabad", "lie" never matches "believe" and
# "jai" never matches "jail".
# Telugu: word PREFIX, so suffixes still match
# (మంచి -> మంచిది, మంచోడు), except the listed words.

_TOKEN = re.compile(
    r"[a-z0-9]+(?:'[a-z]+)?"            # english words, don't, kcr's
    r"|[\u0C00-\u0C7F\u200c\u200d]+"    # telugu words
    r"|[.,!?;:]"                        # clause breaks (stop negation)
)

# Tokens that end a negation's reach: "No, KCR is great"
# and "not bad but good" do not negate the later keyword.
_NEGATION_BREAKS = {
    ".", ",", "!", "?", ";", ":",
    "but", "however", "whereas", "though", "although", "kani",
    "\u0C15\u0C3E\u0C28\u0C40", "\u0C15\u0C3E\u0C28\u0C3F",
}

_TELUGU = re.compile(r"[\u0C00-\u0C7F]")

# Telugu words that start with a keyword but mean something else.
TELUGU_EXCLUDED_WORDS = (
    "జైలు",                              # jail (starts with జై)
    "మంచినీ",                            # మంచినీళ్ళు / మంచినీరు: drinking water
)

# Telugu keywords too short for prefix matching: they count only
# as a word of their own or joined to a target (జైకేసీఆర్),
# never as the start of జైశంకర్ (Jaishankar) or జైన (Jain).
TELUGU_WHOLE_WORD_TERMS = ("జై",)

# "like" is not support in "looks like", "just like" ...
_LIKE_FILLERS = {
    "look", "looks", "looked", "seem", "seems", "seemed",
    "just", "feel", "feels", "sound", "sounds", "something",
}

# Joined "jai" counts as support only for a known target
# (jaikcr, jaibrs) or Telangana / India: "jail" never.
_JAI_JOINED_EXTRA = ("telangana", "hind", "bharat")

# Clause separators used for comments naming several targets.
_CLAUSE_SPLIT = re.compile(
    r"(?<!\b[a-z])\.+(?=\s|$)"           # sentence end, not k.c.r / k. c. r
    r"|[!?;,]+"
    r"|\s(?:and|but|however|whereas|vs|versus|kani|mariyu|&)\s"
    r"|కానీ|కాని|మరియు"
    r"|\s(?=(?:not|never)\s)"           # "I support KCR not Revanth"
)


def _tokens(text: str) -> list:
    return _TOKEN.findall(text.replace("’", "'"))


def _plain(token: str) -> str:
    # don't -> dont, kcr's -> kcrs
    return token.replace("'", "")


def _compile_terms(terms):
    english, telugu = [], []
    for term in terms:
        if _TELUGU.search(term):
            telugu.append(term)
        else:
            english.append(tuple(_plain(t) for t in _tokens(term)))
    return english, telugu


_SUPPORT = _compile_terms(SUPPORT_TERMS)
_OPPOSE = _compile_terms(OPPOSE_TERMS)
_POLITICAL = _compile_terms(GENERAL_POLITICAL_TERMS)


def _is_negated(words: list, start: int, end: int) -> bool:
    """
    Is the keyword at words[start:end] negated?
    Negation never reaches across a clause break
    (punctuation, but, కానీ ...).
    """

    # English: up to N words BEFORE the keyword
    i = start - 1
    while i >= 0 and start - i <= ENGLISH_NEGATION_WINDOW:
        w = words[i]
        if w in _NEGATION_BREAKS:
            break
        if w in ENGLISH_NEGATORS:
            # "not only X is good" is not a negation: stop the
            # English scan, but still run the Telugu checks below
            # ("not only good kadu" is negated by "kadu").
            if w == "not" and i + 1 < len(words) and words[i + 1] == "only":
                break
            return True
        i -= 1

    # Telugu / romanized Telugu: up to N words AFTER the keyword
    for w in words[end:end + TELUGU_NEGATION_WINDOW]:
        if w in _NEGATION_BREAKS:
            break
        if w in TELUGU_NEGATORS or w.endswith(TELUGU_JOINED_NEGATORS):
            # "మద్దతు లేదు", "మోసం చేయలేదు", "good kadu"
            return True

    last = words[end - 1]
    return any(
        last.endswith(neg) and last != neg
        for neg in TELUGU_JOINED_NEGATORS
    )


def _keyword_hits(words: list, compiled) -> list:
    """
    Every keyword occurrence as (negated: bool).
    `words` are plain tokens (apostrophes removed).
    """

    english, telugu = compiled
    hits = []

    for i, word in enumerate(words):

        # English whole words / phrases
        for phrase in english:
            n = len(phrase)
            if tuple(words[i:i + n]) != phrase:
                continue
            if phrase == ("like",) and i > 0 and words[i - 1] in _LIKE_FILLERS:
                continue
            hits.append(_is_negated(words, i, i + n))

        # Joined jai: jaikcr, jaibrs, jaitelangana (never jail)
        if (
            ("jai",) in english
            and word.startswith("jai")
            and len(word) > 3
            and (
                mentioned_targets(word[3:])
                or word[3:] in _JAI_JOINED_EXTRA
            )
        ):
            hits.append(_is_negated(words, i, i + 1))

        # Telugu word prefixes
        if _TELUGU.search(word):
            if word.startswith(TELUGU_EXCLUDED_WORDS):
                continue
            for term in telugu:
                if term in TELUGU_WHOLE_WORD_TERMS:
                    matched = word == term or (
                        word.startswith(term)
                        and bool(mentioned_targets(word[len(term):]))
                    )
                else:
                    matched = word.startswith(term)
                if matched:
                    hits.append(_is_negated(words, i, i + 1))
                    break

    return hits


def _evidence(text: str):
    """
    (support, oppose) for a piece of text, with negation:
    negated support counts as opposition ("not good");
    negated opposition is ignored ("not bad" is not support).
    """

    words = [_plain(t) for t in _tokens(text)]

    support_hits = _keyword_hits(words, _SUPPORT)
    oppose_hits = _keyword_hits(words, _OPPOSE)

    support = any(not negated for negated in support_hits)
    oppose = (
        any(not negated for negated in oppose_hits)
        or any(negated for negated in support_hits)
    )

    return support, oppose


# Words that may sit next to a name without adding content.
_MENTION_FILLERS = {
    "garu", "gaaru", "sir", "anna", "ji", "sri", "shri", "cm",
    "reddy", "rao", "both", "and", "also", "party",
    "గారు", "రెడ్డి", "అన్న", "సీఎం",
}


def _is_bare_mention(segment: str) -> bool:
    # "KCR", "K.C.R garu", "Revanth Reddy" -- only names / fillers
    return all(
        len(t) == 1
        or t in _MENTION_FILLERS
        or mentioned_targets(t)
        for t in (_plain(w) for w in _tokens(segment))
    )


def _is_excluded_mention(scope: str) -> bool:
    # "not revanth", "never kcr" -- negator + bare name, no opinion
    words = [
        w for w in (_plain(t) for t in _tokens(scope))
        if w not in _NEGATION_BREAKS
    ]
    return (
        len(words) > 1
        and words[0] in ("not", "never")
        and _is_bare_mention(" ".join(words[1:]))
    )


def _target_clauses(normalized: str, target: str) -> str:
    """
    For a comment naming several known targets, the parts
    that talk about `target`. Clauses are split at sentence
    punctuation, commas and joining words (and / but / vs).
    A clause that is only a name ("KCR", "KCR and") is merged
    with the next one, so "KCR and Revanth both failed" and
    "KCR, Revanth, both are liars" apply to both targets.
    """

    segments = [s.strip() for s in _CLAUSE_SPLIT.split(normalized)]
    segments = [s for s in segments if s]

    groups = []
    for segment in segments:
        starts_new = (
            groups
            and mentioned_targets(segment)
            and mentioned_targets(groups[-1])
            and not _is_bare_mention(groups[-1])
        )
        if not groups or starts_new:
            groups.append(segment)
        else:
            groups[-1] = groups[-1] + " " + segment

    return " . ".join(
        group for group in groups
        if mentions_target(group, target)
    )


# -----------------------------------------
# TEXT NORMALIZATION
# -----------------------------------------

def normalize_text(text: str) -> str:

    if not text:
        return ""

    text = text.lower()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


# -----------------------------------------
# GET TARGET ALIASES
# -----------------------------------------

def get_target_terms(target: str):

    key = resolve_target(target)

    if key is None:
        return [normalize_text(target)]

    spec = TARGET_ALIASES[key]

    return (
        spec["acronyms"]
        + spec["words"]
        + spec["substrings"]
    )


# -----------------------------------------
# TARGET DETECTION
# -----------------------------------------
# Shared matcher (app/services/target_matcher.py),
# same rules as the YouTube router.

def mentions_target(
    text: str,
    target: str
) -> bool:

    return shared_mentions_target(text, target)


# -----------------------------------------
# OTHER POLITICAL FIGURE DETECTION
# -----------------------------------------

def mentions_other_politician(
    text: str,
    target: str
) -> bool:

    return mentions_other_target(text, target)


# -----------------------------------------
# NO POLITICAL STANCE DETECTION
# -----------------------------------------

def is_no_political_stance(text: str) -> bool:

    words = " ".join(_plain(t) for t in _tokens(normalize_text(text)))

    for phrase in NO_STANCE_TERMS:

        plain_phrase = " ".join(_plain(t) for t in _tokens(phrase))

        if re.search(
            r"(?<![a-z0-9])" + re.escape(plain_phrase) + r"(?![a-z0-9])",
            words
        ):
            return True

    return False


# -----------------------------------------
# EMOJI / SYMBOL CHECK
# -----------------------------------------

def is_symbol_only(text: str) -> bool:

    if not text or not text.strip():
        return True

    return not re.search(
        r"\w",
        text,
        re.UNICODE
    )


# -----------------------------------------
# KEYWORD DETECTION
# -----------------------------------------

# Token-aware and negation-aware (see _evidence):
# "not good" is opposition, never support.

def contains_support_keyword(text: str) -> bool:

    support, _ = _evidence(normalize_text(text))

    return support


def contains_oppose_keyword(text: str) -> bool:

    _, oppose = _evidence(normalize_text(text))

    return oppose


def contains_political_term(text: str) -> bool:

    words = [_plain(t) for t in _tokens(normalize_text(text))]

    return bool(_keyword_hits(words, _POLITICAL))


# -----------------------------------------
# STANCE ANALYSIS
# -----------------------------------------

def analyze_stance(
    text: str,
    target: str = "Revanth Reddy"
) -> dict:

    # NOTE: the "confidence" values returned below (1.0, 0.95,
    # 0.85, 0.70, 0.60, 0.45, 0.40) are fixed heuristic scores
    # for each rule, NOT calibrated probabilities. They rank how
    # much each keyword rule is trusted relative to the others;
    # do not read 0.85 as "85% likely to be correct".

    # -------------------------------------
    # 1. EMPTY COMMENT
    # -------------------------------------

    if not text or not text.strip():

        return {
            "stance": NO_POLITICAL_STANCE,
            "confidence": 1.0,
            "reason": "Empty comment"
        }


    normalized = normalize_text(text)


    # -------------------------------------
    # 2. EXPLICIT NO-STANCE
    # -------------------------------------

    if is_no_political_stance(normalized):

        return {
            "stance": NO_POLITICAL_STANCE,
            "confidence": 0.95,
            "reason": "Explicitly no political stance"
        }


    # -------------------------------------
    # 3. EMOJI / SYMBOL ONLY
    # -------------------------------------

    if is_symbol_only(normalized):

        return {
            "stance": NO_POLITICAL_STANCE,
            "confidence": 0.95,
            "reason": "Emoji or symbol only"
        }


    # -------------------------------------
    # 4. TARGET MENTION CHECK
    # -------------------------------------

    target_found = mentions_target(
        normalized,
        target
    )


    # -------------------------------------
    # 5. TARGET IS EXPLICITLY MENTIONED
    # -------------------------------------

    if target_found:

        # Comment naming several known targets:
        # judge only the clauses about this target,
        # so "KCR good, Revanth bad" is Support for KCR
        # and Oppose for Revanth.
        scope = normalized

        if len(mentioned_targets(normalized)) > 1:

            scope = _target_clauses(normalized, target)

            # Never fall back to the whole comment: that
            # would hand this target the other targets'
            # opinions.
            if not scope.strip():

                return {
                    "stance": UNCERTAIN,
                    "confidence": 0.40,
                    "reason": (
                        "Several targets mentioned; the part "
                        "about this target could not be isolated"
                    )
                }

            # "I support KCR not Revanth": Revanth is only
            # mentioned as excluded.
            if _is_excluded_mention(scope):

                return {
                    "stance": NEUTRAL,
                    "confidence": 0.60,
                    "reason": (
                        "Target only mentioned as excluded "
                        "(e.g. 'not <target>'); no clear stance"
                    )
                }

        support_found = contains_support_keyword(
            scope
        )

        oppose_found = contains_oppose_keyword(
            scope
        )


        # Conflicting indicators
        if support_found and oppose_found:

            return {
                "stance": UNCERTAIN,
                "confidence": 0.40,
                "reason": (
                    "Conflicting support and "
                    "opposition indicators"
                )
            }


        # Explicit support
        if support_found:

            return {
                "stance": SUPPORT,
                "confidence": 0.85,
                "reason": (
                    "Target explicitly mentioned "
                    "with support indicators"
                )
            }


        # Explicit opposition
        if oppose_found:

            return {
                "stance": OPPOSE,
                "confidence": 0.85,
                "reason": (
                    "Target explicitly mentioned "
                    "with opposition indicators"
                )
            }


        # Target mentioned but no clear opinion
        return {
            "stance": NEUTRAL,
            "confidence": 0.60,
            "reason": (
                "Target mentioned without "
                "clear support or opposition"
            )
        }


    # -------------------------------------
    # 6. ANOTHER POLITICAL TARGET MENTIONED
    # -------------------------------------

    if mentions_other_politician(
        normalized,
        target
    ):

        return {
            "stance": UNCERTAIN,
            "confidence": 0.45,
            "reason": (
                "Another political figure or "
                "party mentioned; target relationship "
                "is uncertain"
            )
        }


    # -------------------------------------
    # 7. GENERAL POLITICAL CONTEXT
    # -------------------------------------

    has_political_term = contains_political_term(
        normalized
    )


    if has_political_term:

        return {
            "stance": UNCERTAIN,
            "confidence": 0.40,
            "reason": (
                "Political context detected but "
                "target stance is unclear"
            )
        }


    # -------------------------------------
    # 8. NO POLITICAL STANCE
    # -------------------------------------

    return {
        "stance": NO_POLITICAL_STANCE,
        "confidence": 0.70,
        "reason": (
            "No clear political stance "
            "toward the target detected"
        )
    }