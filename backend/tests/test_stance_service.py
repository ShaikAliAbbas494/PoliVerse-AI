"""
Stance-analysis accuracy tests (token-aware keywords, negation,
several targets in one comment).

Run from the backend folder:
    venv\\Scripts\\python -m pytest tests -v

Rule-based only: no database, no YouTube API, no ML model.
"""

import unittest

from app.services import stance_service
from app.services.stance_service import (
    analyze_stance,
    contains_oppose_keyword,
    contains_support_keyword,
    is_no_political_stance,
    SUPPORT,
    OPPOSE,
    NEUTRAL,
    UNCERTAIN,
    NO_POLITICAL_STANCE,
)


def stance(text, target):
    return analyze_stance(text, target)["stance"]


class KnownFailures(unittest.TestCase):
    """Comments the substring-based rules got wrong."""

    CASES = [
        ("KCR came to Hyderabad today", "KCR", NEUTRAL),       # "bad" in Hyderabad
        ("I believe KCR", "KCR", NEUTRAL),                     # "lie" in believe
        ("KCR is unlike others", "KCR", NEUTRAL),              # "like" in unlike
        ("KCR jail lo undali", "KCR", NEUTRAL),                # "jai" in jail
        ("KCR not good", "KCR", OPPOSE),                       # negation ignored
        ("KCR should go to jail", "KCR", NEUTRAL),
        ("KCR visited Bhadrachalam and Badrinath", "KCR", NEUTRAL),
    ]

    def test_known_failures(self):
        for text, target, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), expected)

    def test_keyword_helpers_ignore_parts_of_words(self):
        for text in ["hyderabad", "believe", "unlike", "jail", "badminton", "wasted"]:
            with self.subTest(text=text):
                self.assertFalse(contains_support_keyword(text))
        for text in ["hyderabad", "believe", "badminton", "unlikely", "earlier"]:
            with self.subTest(text=text):
                self.assertFalse(contains_oppose_keyword(text))


class JaiVersusJail(unittest.TestCase):

    def test_jai_is_support(self):
        for text in ["Jai KCR", "jaikcr", "#JaiKCR", "JAI KCR ❤️", "జై కేసీఆర్ ❤️", "జైకేసీఆర్"]:
            with self.subTest(text=text):
                self.assertEqual(stance(text, "KCR"), SUPPORT)

    def test_jail_is_not_support(self):
        for text in ["KCR jail", "KCR jailed", "కేసీఆర్ జైలుకి వెళ్ళాలి", "కేసీఆర్ జైలు"]:
            with self.subTest(text=text):
                self.assertNotEqual(stance(text, "KCR"), SUPPORT)

    def test_joined_jai_needs_a_target(self):
        self.assertTrue(contains_support_keyword("jaibrs"))
        self.assertTrue(contains_support_keyword("jaitelangana"))
        self.assertFalse(contains_support_keyword("jaipur"))
        self.assertFalse(contains_support_keyword("jailer"))


class EnglishSupportAndOpposition(unittest.TestCase):

    SUPPORT_CASES = [
        ("Revanth Reddy is doing a great job", "Revanth Reddy"),
        ("Great CM Revanth Reddy", "Revanth Reddy"),
        ("I fully support Revanth Reddy", "Revanth Reddy"),
        ("KCR is the best leader", "KCR"),
        ("I like KCR", "KCR"),
        ("KCR zindabad", "KCR"),
        ("Proud of BRS", "BRS"),
        ("No doubt KCR is the best", "KCR"),              # "no" too far from "best"
    ]

    OPPOSE_CASES = [
        ("Revanth Reddy is the worst CM", "Revanth Reddy"),
        ("I strongly oppose Revanth Reddy", "Revanth Reddy"),
        ("Revanth Reddy has failed the people", "Revanth Reddy"),
        ("KCR is a liar", "KCR"),
        ("KCR lies every day", "KCR"),
        ("KCR down down", "KCR"),
        ("Congress cheated farmers", "Congress"),
    ]

    def test_support(self):
        for text, target in self.SUPPORT_CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), SUPPORT)

    def test_oppose(self):
        for text, target in self.OPPOSE_CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), OPPOSE)

    def test_like_as_filler_is_not_support(self):
        self.assertEqual(stance("Looks like KCR will come", "KCR"), NEUTRAL)
        self.assertEqual(stance("Just like KCR said", "KCR"), NEUTRAL)


class EnglishNegation(unittest.TestCase):

    CASES = [
        ("KCR is not good", "KCR", OPPOSE),
        ("I don't support KCR", "KCR", OPPOSE),
        ("I dont like KCR", "KCR", OPPOSE),
        ("I don’t like KCR", "KCR", OPPOSE),                 # curly apostrophe
        ("KCR never did anything good", "KCR", OPPOSE),
        ("BJP is not the best", "BJP", OPPOSE),
        # negated opposition is ignored, never turned into support
        ("KCR is not bad", "KCR", NEUTRAL),
        ("KCR never cheated anyone", "KCR", NEUTRAL),
        ("I am not against Revanth Reddy", "Revanth Reddy", NEUTRAL),
        # a negator far from the keyword does not count
        ("Not today, KCR is great", "KCR", SUPPORT),
    ]

    def test_negation(self):
        for text, target, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), expected)


class TeluguStance(unittest.TestCase):

    CASES = [
        # support (suffixes attached)
        ("రేవంత్ రెడ్డి చాలా మంచి ముఖ్యమంత్రి", "Revanth Reddy", SUPPORT),
        ("రేవంత్ అన్నకు మా పూర్తి మద్దతు", "Revanth Reddy", SUPPORT),
        ("కేసీఆర్ మంచోడు", "KCR", SUPPORT),
        ("కేసీఆర్ జిందాబాద్", "KCR", SUPPORT),
        # opposition
        ("రేవంత్ రెడ్డి ప్రభుత్వం విఫలమైంది", "Revanth Reddy", OPPOSE),
        ("రేవంత్ రెడ్డికి వ్యతిరేకం", "Revanth Reddy", OPPOSE),
        ("కేసీఆర్ చెత్త", "KCR", OPPOSE),
        # negation after the keyword
        ("రేవంత్ రెడ్డి మంచిది కాదు", "Revanth Reddy", OPPOSE),
        ("రేవంత్ రెడ్డి మంచిదికాదు", "Revanth Reddy", OPPOSE),
        ("కేసీఆర్ కు మా మద్దతు లేదు", "KCR", OPPOSE),
        ("కేసీఆర్ కు మద్దతు వద్దు", "KCR", OPPOSE),
        ("కేసీఆర్ మోసం చేయలేదు", "KCR", NEUTRAL),          # did not cheat
        # romanized Telugu negators
        ("KCR good kadu", "KCR", OPPOSE),
        ("KCR ki support ledu", "KCR", OPPOSE),
        ("Revanth worst kaadu", "Revanth Reddy", NEUTRAL),
    ]

    def test_telugu(self):
        for text, target, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), expected)


class SeveralTargets(unittest.TestCase):

    CASES = [
        # opinions split by punctuation / joining words
        ("KCR good, Revanth bad", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("KCR is the best but Revanth failed", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("Jai KCR, down down Revanth", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("Revanth is great. KCR is a liar", {"Revanth Reddy": SUPPORT, "KCR": OPPOSE}),
        ("K.C.R garu is great, revanth worst", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("కేసీఆర్ మంచోడు కానీ రేవంత్ చెత్త", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        # one opinion about both
        ("KCR and Revanth both failed", {"KCR": OPPOSE, "Revanth Reddy": OPPOSE}),
        ("Revanth Reddy and KCR both failed", {"KCR": OPPOSE, "Revanth Reddy": OPPOSE}),
        ("KCR, Revanth, both are liars", {"KCR": OPPOSE, "Revanth Reddy": OPPOSE}),
        # three targets
        (
            "BJP worst, BRS best, Congress okay",
            {"BJP": OPPOSE, "BRS": SUPPORT, "Congress": NEUTRAL},
        ),
        # opinion only about the other target
        ("KCR is here. Revanth worst", {"KCR": NEUTRAL, "Revanth Reddy": OPPOSE}),
        ("Revanth worst, KCR spoke today", {"KCR": NEUTRAL, "Revanth Reddy": OPPOSE}),
        # target not mentioned at all
        ("Jai KCR", {"Revanth Reddy": UNCERTAIN, "BJP": UNCERTAIN}),
    ]

    def test_several_targets(self):
        for text, expected in self.CASES:
            for target, want in expected.items():
                with self.subTest(text=text, target=target):
                    self.assertEqual(stance(text, target), want)


class CrossTargetNegation(unittest.TestCase):
    """A negated target must not inherit the other target's opinion."""

    CASES = [
        ("I support KCR, but not Revanth", {"KCR": SUPPORT, "Revanth Reddy": NEUTRAL}),
        ("I support KCR but not Revanth", {"KCR": SUPPORT, "Revanth Reddy": NEUTRAL}),
        ("I support KCR not Revanth", {"KCR": SUPPORT, "Revanth Reddy": NEUTRAL}),
        ("Jai KCR, never Revanth", {"KCR": SUPPORT, "Revanth Reddy": NEUTRAL}),
        ("I like Revanth not KCR", {"KCR": NEUTRAL, "Revanth Reddy": SUPPORT}),
        ("KCR is good, Revanth is bad", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("Revanth is not good, KCR is great", {"KCR": SUPPORT, "Revanth Reddy": OPPOSE}),
        ("KCR is not good and Revanth is great", {"KCR": OPPOSE, "Revanth Reddy": SUPPORT}),
    ]

    def test_cross_target_negation(self):
        for text, expected in self.CASES:
            for target, want in expected.items():
                with self.subTest(text=text, target=target):
                    self.assertEqual(stance(text, target), want)

    def test_excluded_target_reason(self):
        result = analyze_stance("I support KCR not Revanth", "Revanth Reddy")
        self.assertEqual(result["stance"], NEUTRAL)
        self.assertIn("excluded", result["reason"])


class SharedOpinions(unittest.TestCase):

    CASES = [
        "KCR and Revanth both failed",
        "KCR, Revanth both are liars",
        "KCR, Revanth, both are liars",
        "Revanth Reddy and KCR both failed",
        "KCR & Revanth both cheated",
    ]

    def test_shared_opinion_applies_to_both(self):
        for text in self.CASES:
            for target in ["KCR", "Revanth Reddy"]:
                with self.subTest(text=text, target=target):
                    self.assertEqual(stance(text, target), OPPOSE)


class EmptyTargetScope(unittest.TestCase):

    def test_no_fallback_to_whole_comment(self):
        # Force clause extraction to find nothing for the target:
        # the opinion about KCR must not leak to Revanth.
        original = stance_service._target_clauses
        stance_service._target_clauses = lambda normalized, target: ""
        try:
            result = analyze_stance("KCR is great, Revanth", "Revanth Reddy")
        finally:
            stance_service._target_clauses = original

        self.assertEqual(result["stance"], UNCERTAIN)
        self.assertEqual(result["confidence"], 0.40)
        self.assertIn("could not be isolated", result["reason"])


class NegationScope(unittest.TestCase):

    CASES = [
        # an earlier, unrelated negator must not flip a later keyword
        ("No, KCR is great", "KCR", SUPPORT),
        ("Not today, KCR is great", "KCR", SUPPORT),
        ("Nothing to say. KCR is the best", "KCR", SUPPORT),
        ("No one can stop KCR, he is great", "KCR", SUPPORT),
        ("I did not expect KCR to be this good", "KCR", SUPPORT),
        ("Not only KCR is good, he is great", "KCR", SUPPORT),
        ("Never mind, KCR zindabad", "KCR", SUPPORT),
        ("No doubt KCR is good", "KCR", SUPPORT),
        ("KCR is not bad but Revanth is not good", "Revanth Reddy", OPPOSE),
        # close negation still works
        ("KCR is not good", "KCR", OPPOSE),
        ("KCR is not that good", "KCR", OPPOSE),
        ("KCR: not good", "KCR", OPPOSE),
        # Telugu negation stops at a clause break
        ("కేసీఆర్ మంచోడు, అంతే లేదు", "KCR", SUPPORT),
        ("కేసీఆర్ మంచిది కాదు", "KCR", OPPOSE),
    ]

    def test_negation_scope(self):
        for text, target, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), expected)


class NegationDoesNotCrossClauses(unittest.TestCase):
    """_is_negated() must stop at punctuation and conjunctions."""

    CASES = [
        # English negator in an earlier clause
        ("No, great KCR", {"KCR": SUPPORT}),
        ("Not today, great KCR", {"KCR": SUPPORT}),
        ("Never mind! great KCR", {"KCR": SUPPORT}),
        ("Not bad but great KCR", {"KCR": SUPPORT}),
        # cross-target: negation stays with its own target
        ("KCR is not good, Revanth is great", {"KCR": OPPOSE, "Revanth Reddy": SUPPORT}),
        # Telugu: positive keyword, clause break, unrelated negator
        ("కేసీఆర్ మంచోడు, వర్షం లేదు", {"KCR": SUPPORT}),          # ", no rain"
        ("కేసీఆర్ మంచోడు. డబ్బు లేదు", {"KCR": SUPPORT}),          # ". no money"
        ("కేసీఆర్ మంచోడు కానీ డబ్బు లేదు", {"KCR": SUPPORT}),      # "but no money"
        ("KCR good, rain ledu", {"KCR": SUPPORT}),
        # Telugu: genuine negator in the same clause
        ("కేసీఆర్ మంచోడు కాదు", {"KCR": OPPOSE}),
        ("కేసీఆర్ కు మద్దతు లేదు", {"KCR": OPPOSE}),
        ("కేసీఆర్ మంచోడు కాదు, అంతే", {"KCR": OPPOSE}),
        ("KCR good kadu", {"KCR": OPPOSE}),
        # "not only" stops the English scan but not the Telugu one
        ("Not only good kadu KCR", {"KCR": OPPOSE}),
        ("Not only KCR is good, he is great", {"KCR": SUPPORT}),
    ]

    def test_negation_stops_at_clause_breaks(self):
        for text, expected in self.CASES:
            for target, want in expected.items():
                with self.subTest(text=text, target=target):
                    self.assertEqual(stance(text, target), want)

    def test_is_negated_directly(self):
        neg = stance_service._is_negated
        # words, keyword span, expected
        self.assertFalse(neg(["no", ",", "great", "kcr"], 2, 3))
        self.assertFalse(neg(["not", "today", ",", "great"], 3, 4))
        self.assertTrue(neg(["kcr", "is", "not", "good"], 3, 4))
        self.assertFalse(neg(["good", ",", "ledu"], 0, 1))
        self.assertTrue(neg(["good", "kadu"], 0, 1))
        self.assertFalse(neg(["good", "but", "kadu"], 0, 1))
        self.assertTrue(neg(["not", "only", "good", "kadu"], 2, 3))
        self.assertFalse(neg(["not", "only", "kcr", "good"], 3, 4))
        self.assertTrue(neg(["మంచిదికాదు"], 0, 1))           # joined negator


class TeluguPrefixFalsePositives(unittest.TestCase):

    CASES = [
        # జై (jai) must be a word of its own or joined to a target
        ("బీజేపీ నేత జైశంకర్ మాట్లాడారు", "BJP", NEUTRAL),      # Jaishankar
        ("కేసీఆర్ జైన దేవాలయం సందర్శించారు", "KCR", NEUTRAL),     # Jain temple
        # మంచి (good) is not మంచినీళ్ళు (drinking water)
        ("కేసీఆర్ మంచినీళ్ళు ఇచ్చారు", "KCR", NEUTRAL),
        ("కేసీఆర్ మంచినీరు పథకం", "KCR", NEUTRAL),
        # still matched
        ("జై తెలంగాణ జై కేసీఆర్", "KCR", SUPPORT),
        ("జైకేసీఆర్", "KCR", SUPPORT),
        ("కేసీఆర్ మంచిగా పని చేశారు", "KCR", SUPPORT),
        ("కేసీఆర్ మంచివాడు", "KCR", SUPPORT),
    ]

    def test_telugu_prefix_false_positives(self):
        for text, target, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(stance(text, target), expected)


class CategoriesAndFormat(unittest.TestCase):

    def test_response_format_unchanged(self):
        for text in ["", "Jai KCR", "KCR not good", "hello", "Revanth and KCR both failed"]:
            with self.subTest(text=text):
                result = analyze_stance(text, "KCR")
                self.assertEqual(set(result), {"stance", "confidence", "reason"})
                self.assertIn(
                    result["stance"],
                    {SUPPORT, OPPOSE, NEUTRAL, UNCERTAIN, NO_POLITICAL_STANCE},
                )
                self.assertIsInstance(result["confidence"], float)

    def test_confidence_values_unchanged(self):
        self.assertEqual(analyze_stance("Jai KCR", "KCR")["confidence"], 0.85)
        self.assertEqual(analyze_stance("KCR not good", "KCR")["confidence"], 0.85)
        self.assertEqual(analyze_stance("KCR spoke", "KCR")["confidence"], 0.60)
        self.assertEqual(analyze_stance("", "KCR")["confidence"], 1.0)

    def test_no_political_stance(self):
        for text in ["", "😀😀😀", "I don't support any party", "No comments", "He spoke about development today"]:
            with self.subTest(text=text):
                self.assertEqual(stance(text, "KCR"), NO_POLITICAL_STANCE)
        self.assertTrue(is_no_political_stance("I dont know"))
        self.assertFalse(is_no_political_stance("no commentsection"))

    def test_general_political_terms_are_whole_words(self):
        self.assertEqual(stance("This is a political meeting", "KCR"), UNCERTAIN)
        self.assertEqual(stance("The CM spoke today", "KCR"), UNCERTAIN)
        self.assertEqual(stance("partying tonight", "KCR"), NO_POLITICAL_STANCE)
        self.assertEqual(stance("acme company", "KCR"), NO_POLITICAL_STANCE)

    def test_shared_matcher_still_used(self):
        self.assertTrue(stance_service.mentions_target("K C R garu", "KCR"))
        self.assertFalse(stance_service.mentions_target("since 2014", "Congress"))
        self.assertEqual(stance("Thanks @kcreativestudio, great edit", "KCR"), NO_POLITICAL_STANCE)


if __name__ == "__main__":
    unittest.main()
