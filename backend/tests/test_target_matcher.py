"""
Target-mention detection tests.

Run from the backend folder:
    venv\\Scripts\\python -m unittest tests.test_target_matcher -v

Uses only the standard library and does not touch the database,
the YouTube API or the ML models.
"""

import ast
import os
import unittest

from app.services.preprocessing_service import clean_text
from app.services import stance_service
from app.services.target_matcher import (
    is_ambiguous_target,
    mentions_target,
    mentions_other_target,
    resolve_target,
)


TARGETS = ["KCR", "BRS", "Revanth Reddy", "BJP", "Congress"]

# (comment, expected targets) -- the 36 cases from the
# target-detection audit of 2026-12-09.
AUDIT_CASES = [
    # KCR
    ("Jai KCR, Jai Telangana", {"KCR"}),
    ("K C R is great we can't compare anybody with him", {"KCR"}),
    ("K.C.R garu zindabad", {"KCR"}),
    ("kcr's family looted telangana", {"KCR"}),
    ("#KCR #Telangana", {"KCR"}),
    ("Chandrasekhar Rao is a true leader", {"KCR"}),
    ("K Chandrashekar Rao speech", {"KCR"}),
    ("K. Chandrasekhar Rao garu", {"KCR"}),
    ("కేసీఆర్ గారు జిందాబాద్", {"KCR"}),
    # Former known false positive: "kcr" inside an @handle.
    ("Thanks @kcreativestudio for the edit", set()),
    ("KTR speech was superb", set()),
    # BRS
    ("Jai BRS", {"BRS"}),
    ("Bharat Rashtra Samithi will win again", {"BRS"}),
    ("Bharata Rashtra Samithi", {"BRS"}),
    ("B.R.S party is strong", {"BRS"}),
    ("TRS ruled Telangana for 10 years", {"BRS"}),
    ("బీఆర్ఎస్ పార్టీ", {"BRS"}),
    # Revanth Reddy
    ("Revanth Reddy garu is doing well", {"Revanth Reddy"}),
    ("CM Revanth announced new schemes", {"Revanth Reddy"}),
    ("revanthanna we are with you", {"Revanth Reddy"}),
    ("Revant Reddy failed", {"Revanth Reddy"}),
    ("రేవంత్ రెడ్డి గారు", {"Revanth Reddy"}),
    ("రేవంతన్న జై", {"Revanth Reddy"}),
    ("Revanth Reddy and KCR both failed", {"Revanth Reddy", "KCR"}),
    ("Reddy community meeting today", set()),
    # BJP
    ("BJP will win in 2028", {"BJP"}),
    ("B.J.P is growing in Telangana", {"BJP"}),
    ("బీజేపీ కి ఓటు", {"BJP"}),
    ("భారతీయ జనతా పార్టీ", {"BJP"}),
    # Congress
    ("Congress party failed", {"Congress"}),
    ("INC government promises", {"Congress"}),
    ("కాంగ్రెస్ పార్టీ", {"Congress"}),
    ("Since 2014 nothing changed", set()),
    ("Including all schemes, income increased", set()),
    ("Prince of Hyderabad", set()),
    ("Congratulations sir", set()),
]

# Real comments from the database that motivated the rules.
EXTRA_CASES = [
    # joined mentions must keep matching
    ("jaikcr", {"KCR"}),
    ("kcrsir is the best", {"KCR"}),
    ("kcrrrrr", {"KCR"}),
    ("k. c. r garu", {"KCR"}),
    ("k  c r", {"KCR"}),
    # romanized Telugu that contains "inc" -- not Congress
    ("meeru chepina gurinchi", set()),
    ("kcr minchina nayakudu ledu", {"KCR"}),
    ("state meedha entha pattu sadincharu", set()),
    # spelling variants
    ("Bharath Rastra Samiti", {"BRS"}),
    ("Telangana Rashtra Samithi", {"BRS"}),
    ("T.R.S", {"BRS"}),
    ("Kalvakuntla Chandrashekar Rao", {"KCR"}),
    ("K Chandrashekhara Rao", {"KCR"}),
    ("Bharatha Rashtra Samithi", {"BRS"}),
    ("కేసిఆర్ గారు జిందాబాద్", {"KCR"}),
    ("టిఆర్ఎస్ పార్టీ", {"BRS"}),
    ("తెలంగాణ రాష్ట్ర సమితి", {"BRS"}),
    # bare domains / emails are not mentions
    ("subscribe to kcrfans.com", set()),
    ("send to kcr@gmail.com", set()),
    ("grand old party", {"Congress"}),
    ("Indian National Congress", {"Congress"}),
    ("bharatiya janata party", {"BJP"}),
    # an @handle that IS the acronym still counts
    ("@KCR sir", {"KCR"}),
]

# Every alias from the two tables that existed before the
# shared matcher; each must still match its own target.
LEGACY_ALIASES = {
    "Revanth Reddy": [
        "revanth reddy", "revanth", "cm revanth", "revanth anna",
        "రేవంత్ రెడ్డి", "రేవంత్", "సీఎం రేవంత్", "రేవంతన్న",
        "రేవంత్ అన్న",
    ],
    "KCR": [
        "kcr", "k. chandrashekar rao", "k chandrashekar rao",
        "kalvakuntla chandrashekar rao", "chandrashekar rao",
        "chandrasekhar rao", "k chandrasekhar rao", "కేసీఆర్",
        "కెసిఆర్", "జై కేసీఆర్", "చంద్రశేఖర్ రావు",
        "చంద్రశేఖర రావు",
    ],
    "BJP": [
        "bjp", "bharatiya janata party", "bharatiya janata",
        "భాజపా", "బీజేపీ", "భారతీయ జనతా పార్టీ",
    ],
    "BRS": [
        "brs", "bharat rashtra samithi", "bharat rashtra samiti",
        "bharat rastra samithi", "telangana rashtra samithi", "trs",
        "భారత రాష్ట్ర సమితి", "బీఆర్ఎస్", "బిఆర్ఎస్", "టీఆర్ఎస్",
    ],
    "Congress": [
        "congress", "indian national congress", "inc",
        "grand old party", "కాంగ్రెస్",
    ],
}


def detected(match_fn, comment):
    cleaned = clean_text(comment)  # same preprocessing as the router
    return {t for t in TARGETS if match_fn(cleaned, t)}


class SharedMatcherAuditCases(unittest.TestCase):

    def test_audit_cases(self):
        for comment, expected in AUDIT_CASES:
            with self.subTest(comment=comment):
                self.assertEqual(detected(mentions_target, comment), expected)

    def test_extra_cases(self):
        for comment, expected in EXTRA_CASES:
            with self.subTest(comment=comment):
                self.assertEqual(detected(mentions_target, comment), expected)

    def test_legacy_aliases_still_match(self):
        for target, aliases in LEGACY_ALIASES.items():
            for alias in aliases:
                with self.subTest(target=target, alias=alias):
                    self.assertTrue(mentions_target(alias, target))


class StanceServiceUsesSharedMatcher(unittest.TestCase):

    def test_stance_service_agrees_on_audit_cases(self):
        for comment, expected in AUDIT_CASES:
            with self.subTest(comment=comment):
                self.assertEqual(
                    detected(stance_service.mentions_target, comment),
                    expected,
                )

    def test_other_politician_detection(self):
        self.assertTrue(stance_service.mentions_other_politician("Jai KCR", "Revanth Reddy"))
        self.assertFalse(stance_service.mentions_other_politician("Jai KCR", "KCR"))
        self.assertFalse(stance_service.mentions_other_politician("gurinchi", "KCR"))
        self.assertTrue(mentions_other_target("k.c.r", "BJP"))


class RouterUsesSharedMatcher(unittest.TestCase):
    """Checked from source so the test does not load the ML model.

    The analysis (with is_target_mentioned) moved from the router to
    app/services/youtube_analysis.py, shared by the synchronous
    endpoint and the background jobs (Phase 3)."""

    def test_router_delegates_to_shared_matcher(self):
        app_dir = os.path.join(os.path.dirname(__file__), "..", "app")
        for module in (("routers", "youtube_router.py"), ("services", "youtube_analysis.py")):
            with open(os.path.join(app_dir, *module), encoding="utf-8") as f:
                names = {
                    t.id
                    for node in ast.parse(f.read()).body if isinstance(node, ast.Assign)
                    for t in node.targets if isinstance(t, ast.Name)
                }
            self.assertNotIn("TARGET_ALIASES", names, f"{module[1]} must not keep its own alias table")

        with open(os.path.join(app_dir, "services", "youtube_analysis.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())

        func = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "is_target_mentioned"
        )
        calls = {
            n.func.id for n in ast.walk(func)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }
        self.assertIn("mentions_target", calls)


class ResolveTarget(unittest.TestCase):
    """resolve_target() is strict: the whole input must be one target."""

    VALID = {
        # KCR
        "KCR": "kcr",
        "K.C.R": "kcr",
        "K.C.R.": "kcr",
        "k c r": "kcr",
        "KCR garu": "kcr",
        "KCR sir": "kcr",
        "kcrsir": "kcr",
        "Chandrasekhar Rao": "kcr",
        "K Chandrashekar Rao": "kcr",
        "K. Chandrasekhar Rao": "kcr",
        "Kalvakuntla Chandrashekar Rao": "kcr",
        "కేసీఆర్": "kcr",
        "కేసిఆర్": "kcr",
        "కే.సీ.ఆర్": "kcr",
        "కేసీఆర్ గారు": "kcr",
        # Revanth Reddy
        "Revanth Reddy": "revanth reddy",
        "CM Revanth": "revanth reddy",
        "CM Revanth Reddy": "revanth reddy",
        "Revanth Anna": "revanth reddy",
        "revanthanna": "revanth reddy",
        "Anumula Revanth Reddy": "revanth reddy",
        "రేవంత్ రెడ్డి": "revanth reddy",
        "రేవంతన్న": "revanth reddy",
        "సీఎం రేవంత్": "revanth reddy",
        # BRS
        "BRS": "brs",
        "B.R.S": "brs",
        "(BRS)": "brs",
        "BRS party": "brs",
        "TRS": "brs",
        "Telangana Rashtra Samithi": "brs",
        "Bharath Rashtra Samiti": "brs",
        "బీఆర్ఎస్": "brs",
        "టిఆర్ఎస్": "brs",
        # BJP
        "BJP": "bjp",
        "B.J.P": "bjp",
        "BJP party": "bjp",
        "Bharatiya Janata Party": "bjp",
        "బీజేపీ": "bjp",
        "భారతీయ జనతా పార్టీ": "bjp",
        # Congress
        "Congress": "congress",
        "INC": "congress",
        "Congress Party": "congress",
        "Indian National Congress": "congress",
        "Grand Old Party": "congress",
        "కాంగ్రెస్": "congress",
    }

    # Several targets, or a target plus unrelated words.
    AMBIGUOUS = [
        "BRS KCR",
        "KCR BRS",
        "KCR vs Revanth",
        "Revanth Reddy Congress",
        "Congress CM Revanth",
        "BJP vs Congress",
        "Harish Rao BRS",
        "Harish Rao (BRS)",
        "Bandi Sanjay BJP",
        "Kavitha KCR",
        "KCR fans",
        "Congressman",
        "jaikcr",
    ]

    # Unknown targets that mention no known target.
    UNKNOWN = ["Harish", "Harish Rao", "KTR", "Telangana", "Reddy", "Kalvakuntla"]

    def test_valid_targets_resolve(self):
        for target, key in self.VALID.items():
            with self.subTest(target=target):
                self.assertEqual(resolve_target(target), key)

    def test_ambiguous_targets_do_not_resolve(self):
        for target in self.AMBIGUOUS:
            with self.subTest(target=target):
                self.assertIsNone(resolve_target(target))
                self.assertTrue(is_ambiguous_target(target))

    def test_unknown_targets_are_not_ambiguous(self):
        for target in self.UNKNOWN:
            with self.subTest(target=target):
                self.assertIsNone(resolve_target(target))
                self.assertFalse(is_ambiguous_target(target))

    def test_valid_targets_are_not_ambiguous(self):
        for target in list(self.VALID) + ["", "   "]:
            with self.subTest(target=target):
                self.assertFalse(is_ambiguous_target(target))

    def test_frontend_target_buttons_are_valid(self):
        # Values offered by frontend AnalysisConsole.tsx
        for target in ["Revanth Reddy", "KCR", "BJP", "BRS", "Congress"]:
            with self.subTest(target=target):
                self.assertIsNotNone(resolve_target(target))

    def test_unknown_target_falls_back_to_substring(self):
        self.assertTrue(mentions_target("Harish Rao spoke well", "Harish"))
        self.assertFalse(mentions_target("KTR spoke well", "Harish"))

    def test_unknown_target_checks_every_known_target_as_other(self):
        # Same as the stance service before the shared matcher.
        self.assertTrue(mentions_other_target("Jai KCR", "Harish"))
        self.assertTrue(mentions_other_target("BJP will win", "Harish"))
        self.assertFalse(mentions_other_target("since 2014", "Harish"))


class NewAliases(unittest.TestCase):

    KCR = [
        # Telugu vowel-length variants
        "కేసీఆర్", "కెసిఆర్", "కేసిఆర్", "కెసీఆర్",
        # Telugu spaced / dotted
        "కే సీ ఆర్", "కే.సీ.ఆర్", "కె. సి. ఆర్",
        # Telugu Chandrasekhar Rao, joined and spaced
        "చంద్రశేఖర్ రావు", "చంద్రశేఖర రావు", "చంద్రశేఖరరావు", "చంద్రశేఖర్రావు",
        # English spelling variants
        "chandrasekhar rao", "chandrashekar rao", "chandrasekar rao",
        "chandrashekhar rao", "chandrasekhara rao", "chandrashekhara rao",
        "chandra sekhar rao", "chandrasekharrao", "chandrasekharao",
        "chandrashekher rao",
        # Telugu with suffixes attached
        "కేసిఆర్ గారు", "కెసీఆర్కి",
    ]

    BRS = [
        # English spelling variants
        "bharat rashtra samithi", "bharath rashtra samithi",
        "bharata rashtra samithi", "bharatha rashtra samithi",
        "bharat rastra samiti", "bharat raashtra samithi",
        "bharat rashtra samithy", "bharatrashtrasamithi",
        "telangana rashtra samithi", "telangana rastra samiti",
        # Telugu variants
        "బీఆర్ఎస్", "బిఆర్ఎస్", "టీఆర్ఎస్", "టిఆర్ఎస్",
        "బీ ఆర్ ఎస్", "బీ.ఆర్.ఎస్", "టి ఆర్ ఎస్",
        "భారత రాష్ట్ర సమితి", "తెలంగాణ రాష్ట్ర సమితి",
    ]

    NOT_KCR = [
        "chandrasekhar",                # could be someone else
        "chandrasekaran rao",
        "kalvakuntla",                  # family name: KTR, Kavitha
        "KTR anna",
    ]

    NOT_BRS = [
        "bharat rashtra",
        "jaitrs",                       # TRS stays whole-word only
        "trsomething",
    ]

    def test_kcr_variants(self):
        for text in self.KCR:
            with self.subTest(text=text):
                self.assertTrue(mentions_target(text, "KCR"))

    def test_brs_variants(self):
        for text in self.BRS:
            with self.subTest(text=text):
                self.assertTrue(mentions_target(text, "BRS"))

    def test_not_kcr(self):
        for text in self.NOT_KCR:
            with self.subTest(text=text):
                self.assertFalse(mentions_target(text, "KCR"))

    def test_not_brs(self):
        for text in self.NOT_BRS:
            with self.subTest(text=text):
                self.assertFalse(mentions_target(text, "BRS"))

    def test_trs_whole_word_still_matches(self):
        for text in ["TRS", "t r s", "T.R.S", "jai trs", "trs party"]:
            with self.subTest(text=text):
                self.assertTrue(mentions_target(text, "BRS"))


class DomainAndEmailProtection(unittest.TestCase):

    IGNORED = [
        ("visit kcrfans.com", "KCR"),
        ("website.com/kcrfans", "KCR"),
        ("mail kcr@gmail.com", "KCR"),
        ("kcr.official@yahoo.in", "KCR"),
        ("brs.in/news", "BRS"),
        ("news at abrs-news.org", "BRS"),
        ("contact info@bjp.org", "BJP"),
        ("bjp4india.com", "BJP"),
        ("jobs@inc.com", "Congress"),
    ]

    STILL_MATCHED = [
        ("KCR is great, visit kcrfans.com", "KCR"),
        ("mail kcr@gmail.com, jai kcr", "KCR"),
        ("@KCR sir", "KCR"),
        ("k.c.r", "KCR"),
        ("k.c.r. garu", "KCR"),
        ("B.R.S.", "BRS"),
        ("b.j.p.", "BJP"),
        ("jaikcr", "KCR"),
        ("#jaibrs", "BRS"),
    ]

    def test_acronyms_in_domains_and_emails_are_ignored(self):
        for text, target in self.IGNORED:
            with self.subTest(text=text):
                self.assertFalse(mentions_target(clean_text(text), target))

    def test_real_mentions_next_to_domains_still_match(self):
        for text, target in self.STILL_MATCHED:
            with self.subTest(text=text):
                self.assertTrue(mentions_target(clean_text(text), target))

    def test_handles_still_ignored(self):
        self.assertFalse(mentions_target("Thanks @kcreativestudio", "KCR"))
        self.assertFalse(mentions_target("@jaikcr_official", "KCR"))


class RouterRejectsAmbiguousTargets(unittest.TestCase):
    """Checked from source so the test does not load the ML model."""

    def test_router_validates_target(self):
        path = os.path.join(
            os.path.dirname(__file__), "..", "app", "routers", "youtube_router.py"
        )
        with open(path, encoding="utf-8") as f:
            source = f.read()
        tree = ast.parse(source)

        def calls_in(name):
            func = next(
                n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            return {
                n.func.id for n in ast.walk(func)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            }

        # One validation function, used by the synchronous endpoint and
        # by job submission (Phase 3).
        self.assertIn("is_ambiguous_target", calls_in("validate_analysis_request"))
        self.assertIn("validate_analysis_request", calls_in("fetch_comments"))
        self.assertIn("validate_analysis_request", calls_in("submit_analysis_job"))
        self.assertIn("Enter one leader or party", source)


if __name__ == "__main__":
    unittest.main()
