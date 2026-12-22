"""
Leader vs Leader comparison tests (GET /compare).

Run from the backend folder:
    venv\\Scripts\\python -m pytest tests -v

Uses an in-memory SQLite database. PostgreSQL, the YouTube API
and the ML models are never touched, and main.py (which loads
the YouTube service and the models when imported) is never imported.
"""

import os
import unittest
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import Base
from app.routers import comparison_router
from app.services.comparison_service import (
    MAX_TIMELINE_BUCKETS,
    ComparisonError,
    compare_targets,
)


# -----------------------------------------
# FIXTURES
# -----------------------------------------

def make_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)()


class Seeder:

    def __init__(self, db):
        self.db = db
        self.videos = {}
        self.comments = {}

    def video(self, name):
        v = models.Video(youtube_video_id=name, title=name, channel_name="ch")
        self.db.add(v)
        self.db.flush()
        self.videos[name] = v
        return v

    def comment(self, name, text, published, video):
        c = models.Comment(
            video_id=self.videos[video].id,
            comment_id=name,
            comment_text=text,
            published_at=published,
        )
        self.db.add(c)
        self.db.flush()
        self.comments[name] = c
        return c

    def sentiment(self, name, prediction, confidence, analyzed_at,
                  stance_target="KCR", stance=None):
        s = models.Sentiment(
            comment_id=self.comments[name].id,
            prediction=prediction,
            confidence=confidence,
            stance_target=stance_target,
            stance=stance,
            analyzed_at=analyzed_at,
        )
        self.db.add(s)
        self.db.flush()
        return s


T0 = datetime(2026, 3, 1, 12, 0, 0)        # analyzed_at baseline
T1 = datetime(2026, 3, 2, 12, 0, 0)


def seed_main(db):
    """
    c1  "KCR is great"                 2026-01-05 Mon  v1  Positive .90
    c2  "KCR good, Revanth bad"        2026-01-07      v1  Negative(old) -> Positive .60 (latest)
    c3  "Revanth Reddy failed"         2026-01-14      v2  Negative .80 (+ stale stored Support row)
    c4  "I support KCR not Revanth"    2026-02-02      v2  (no sentiment row)
    c5  "Came to Hyderabad since 2014 @kcreativestudio"  2026-01-06  v1  Neutral -- mentions nobody
    c6  "Jai KCR"                      no date         v1  Positive .95
    c7  "Revanth Reddy speech"         2026-01-31 23:59:59  v2  tie on analyzed_at: Negative(id lower) / Neutral .50 (id higher)
    c8  "KCR is not good"              2026-02-03      v2  Negative .70
    """
    s = Seeder(db)
    s.video("v1")
    s.video("v2")

    s.comment("c1", "KCR is great", datetime(2026, 1, 5, 10), "v1")
    s.comment("c2", "KCR good, Revanth bad", datetime(2026, 1, 7, 9), "v1")
    s.comment("c3", "Revanth Reddy failed", datetime(2026, 1, 14, 8), "v2")
    s.comment("c4", "I support KCR not Revanth", datetime(2026, 2, 2, 7), "v2")
    s.comment("c5", "Came to Hyderabad since 2014 @kcreativestudio", datetime(2026, 1, 6, 6), "v1")
    s.comment("c6", "Jai KCR", None, "v1")
    s.comment("c7", "Revanth Reddy speech", datetime(2026, 1, 31, 23, 59, 59), "v2")
    s.comment("c8", "KCR is not good", datetime(2026, 2, 3, 5), "v2")

    s.sentiment("c1", "Positive", 0.90, T0)
    s.sentiment("c2", "Negative", 0.30, T0)               # older
    s.sentiment("c2", "Positive", 0.60, T1)               # latest -> used
    # Stored stance says Support for a comment that opposes:
    # the comparison must compute stance itself.
    s.sentiment("c3", "Negative", 0.80, T0, stance_target="Revanth Reddy", stance="Support")
    s.sentiment("c5", "Neutral", 0.55, T0)
    s.sentiment("c6", "Positive", 0.95, T0)
    s.sentiment("c7", "Negative", 0.99, T0)               # same analyzed_at, lower id
    s.sentiment("c7", "Neutral", 0.50, T0)                # same analyzed_at, higher id -> used
    s.sentiment("c8", "Negative", 0.70, T0)

    db.commit()
    return s


def run(db, a="KCR", b="Revanth Reddy", start=None, end=None, interval="week"):
    return compare_targets(db, a, b, start_date=start, end_date=end, interval=interval)


class QueryCounter:

    def __init__(self, engine):
        self.engine = engine
        self.statements = []

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._record)

    def _record(self, conn, cursor, statement, *args):
        self.statements.append(statement)


# -----------------------------------------
# TESTS
# -----------------------------------------

class ComparisonTestCase(unittest.TestCase):

    def setUp(self):
        self.engine, self.db = make_session()
        self.seed = seed_main(self.db)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()


class OverallComparison(ComparisonTestCase):

    def test_relevant_counts_and_overlap(self):
        r = run(self.db)
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 5)   # c1 c2 c4 c6 c8
        self.assertEqual(r["overall_comparison"]["target_b"]["relevant_comments"], 4)   # c2 c3 c4 c7
        self.assertEqual(
            r["audience_overlap"],
            {"unit": "comments", "both": 2, "only_target_a": 3, "only_target_b": 2},
        )

    def test_target_specific_stance(self):
        r = run(self.db)
        a = r["overall_comparison"]["target_a"]["stance"]
        b = r["overall_comparison"]["target_b"]["stance"]
        self.assertEqual(a, {"support": 4, "oppose": 1, "neutral": 0, "uncertain": 0, "no_political_stance": 0})
        # c2 Oppose, c3 Oppose, c4 Neutral (excluded), c7 Neutral
        self.assertEqual(b, {"support": 0, "oppose": 2, "neutral": 2, "uncertain": 0, "no_political_stance": 0})

    def test_whole_comment_sentiment_uses_latest_row(self):
        r = run(self.db)
        a = r["overall_comparison"]["target_a"]
        b = r["overall_comparison"]["target_b"]
        # c1 Pos .90, c2 Pos .60 (latest), c4 none, c6 Pos .95, c8 Neg .70
        self.assertEqual(a["sentiment"], {"positive": 3, "neutral": 0, "negative": 1, "not_analyzed": 1})
        self.assertEqual(a["average_sentiment_confidence"], round((0.90 + 0.60 + 0.95 + 0.70) / 4, 4))
        # c2 Pos .60, c3 Neg .80, c4 none, c7 Neutral .50 (tie -> higher id)
        self.assertEqual(b["sentiment"], {"positive": 1, "neutral": 1, "negative": 1, "not_analyzed": 1})
        self.assertEqual(b["average_sentiment_confidence"], round((0.60 + 0.80 + 0.50) / 3, 4))

    def test_average_stance_confidence(self):
        r = run(self.db)
        self.assertEqual(r["overall_comparison"]["target_a"]["average_stance_confidence"], 0.85)
        self.assertEqual(
            r["overall_comparison"]["target_b"]["average_stance_confidence"],
            round((0.85 + 0.85 + 0.60 + 0.60) / 4, 4),
        )

    def test_platform_breakdown(self):
        yt = run(self.db)["platform_breakdown"]["youtube"]
        self.assertEqual(yt["target_a"], {"target": "KCR", "relevant_comments": 5, "videos_with_mentions": 2})
        self.assertEqual(yt["target_b"], {"target": "Revanth Reddy", "relevant_comments": 4, "videos_with_mentions": 2})
        self.assertEqual(yt["comments_mentioning_both"], 2)
        self.assertEqual(yt["videos_with_both"], 2)                    # c2 in v1, c4 in v2

    def test_metadata(self):
        m = run(self.db)["comparison_metadata"]
        self.assertEqual(m["target_a"], {"input": "KCR", "resolved": "KCR"})
        self.assertEqual(m["target_b"], {"input": "Revanth Reddy", "resolved": "Revanth Reddy"})
        self.assertEqual(m["interval"], "week")
        self.assertEqual(m["sources"], {"available": ["youtube"], "not_integrated": ["reddit", "news"]})
        self.assertEqual(m["comments_scanned"], 8)
        self.assertEqual(m["comments_without_date"], 1)                # c6
        self.assertEqual(m["relevant_comments_without_date"], {"target_a": 1, "target_b": 0})
        self.assertTrue(m["has_data"])
        self.assertFalse(m["date_range"]["filter_applied"])
        self.assertIn("NOT specific to the target", m["definitions"]["sentiment"])
        self.assertIn("not a calibrated probability", m["definitions"]["confidence"])
        self.assertIn("not per unique commenter", m["definitions"]["audience_overlap"])


class StanceAttribution(ComparisonTestCase):

    def test_stored_stance_rows_are_not_used(self):
        # c3 has a stored "Support" row for Revanth but says "failed".
        r = run(self.db, start="2026-01-14", end="2026-01-14")
        b = r["overall_comparison"]["target_b"]["stance"]
        self.assertEqual(b["oppose"], 1)
        self.assertEqual(b["support"], 0)

    def test_one_targets_stance_never_goes_to_the_other(self):
        # c2 "KCR good, Revanth bad" only
        r = run(self.db, start="2026-01-07", end="2026-01-07")
        self.assertEqual(r["overall_comparison"]["target_a"]["stance"]["support"], 1)
        self.assertEqual(r["overall_comparison"]["target_a"]["stance"]["oppose"], 0)
        self.assertEqual(r["overall_comparison"]["target_b"]["stance"]["oppose"], 1)
        self.assertEqual(r["overall_comparison"]["target_b"]["stance"]["support"], 0)

    def test_excluded_target_gets_no_support(self):
        # c4 "I support KCR not Revanth" only
        r = run(self.db, start="2026-02-02", end="2026-02-02")
        self.assertEqual(r["overall_comparison"]["target_a"]["stance"]["support"], 1)
        self.assertEqual(r["overall_comparison"]["target_b"]["stance"]["support"], 0)
        self.assertEqual(r["overall_comparison"]["target_b"]["stance"]["neutral"], 1)

    def test_sentiment_is_shared_but_stance_is_not(self):
        # c2: one whole-comment sentiment (Positive) for both targets,
        # but opposite stances.
        r = run(self.db, start="2026-01-07", end="2026-01-07")
        self.assertEqual(r["overall_comparison"]["target_a"]["sentiment"]["positive"], 1)
        self.assertEqual(r["overall_comparison"]["target_b"]["sentiment"]["positive"], 1)


class MentionDetection(ComparisonTestCase):

    def test_no_substring_matches(self):
        # c5 contains "Hyderabad", "since" (inc) and "@kcreativestudio" (kcr)
        r = run(self.db, a="Congress", b="KCR", start="2026-01-06", end="2026-01-06")
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 0)
        self.assertEqual(r["overall_comparison"]["target_b"]["relevant_comments"], 0)
        self.assertEqual(r["comparison_metadata"]["comments_scanned"], 1)
        self.assertFalse(r["comparison_metadata"]["has_data"])

    def test_aliases_resolve(self):
        plain = run(self.db)
        aliased = run(self.db, a="k.c.r", b="CM Revanth")
        self.assertEqual(aliased["comparison_metadata"]["target_a"], {"input": "k.c.r", "resolved": "KCR"})
        self.assertEqual(aliased["comparison_metadata"]["target_b"], {"input": "CM Revanth", "resolved": "Revanth Reddy"})
        self.assertEqual(aliased["overall_comparison"], plain["overall_comparison"])

    def test_telugu_and_party_targets(self):
        s = Seeder(self.db)
        s.videos = self.seed.videos
        s.comment("t1", "కేసీఆర్ మంచోడు", datetime(2026, 1, 8), "v1")
        s.comment("t2", "BRS worst party", datetime(2026, 1, 8), "v1")
        self.db.commit()
        r = run(self.db, a="KCR", b="BRS", start="2026-01-08", end="2026-01-08")
        self.assertEqual(r["overall_comparison"]["target_a"]["stance"]["support"], 1)
        self.assertEqual(r["overall_comparison"]["target_b"]["stance"]["oppose"], 1)


class DateFiltering(ComparisonTestCase):

    def test_range_inclusive_and_undated_excluded(self):
        r = run(self.db, start="2026-01-07", end="2026-01-31")
        m = r["comparison_metadata"]
        self.assertEqual(m["comments_scanned"], 3)                     # c2 c3 c7 (23:59:59 included)
        self.assertEqual(m["comments_without_date"], 0)
        self.assertTrue(m["date_range"]["filter_applied"])
        self.assertEqual(m["date_range"]["start_date"], "2026-01-07")
        self.assertEqual(m["date_range"]["end_date"], "2026-01-31")
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 1)
        self.assertEqual(r["overall_comparison"]["target_b"]["relevant_comments"], 3)

    def test_start_only(self):
        r = run(self.db, start="2026-02-01")
        self.assertEqual(r["comparison_metadata"]["comments_scanned"], 2)    # c4 c8
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 2)

    def test_end_only(self):
        r = run(self.db, end="2026-01-06")
        self.assertEqual(r["comparison_metadata"]["comments_scanned"], 2)    # c1 c5
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 1)

    def test_no_filter_counts_undated_comments(self):
        r = run(self.db)
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 5)
        self.assertEqual(r["comparison_metadata"]["comments_without_date"], 1)
        total_in_timeline = sum(row["target_a"]["mentions"] for row in r["timeline"])
        self.assertEqual(total_in_timeline, 4)                             # c6 has no date


class Timeline(ComparisonTestCase):

    def test_week_buckets_zero_filled(self):
        rows = run(self.db)["timeline"]
        self.assertEqual(
            [(row["period_start"], row["period_end"]) for row in rows],
            [
                ("2026-01-05", "2026-01-11"),
                ("2026-01-12", "2026-01-18"),
                ("2026-01-19", "2026-01-25"),
                ("2026-01-26", "2026-02-01"),
                ("2026-02-02", "2026-02-08"),
            ],
        )
        self.assertEqual([row["target_a"]["mentions"] for row in rows], [2, 0, 0, 0, 2])
        self.assertEqual([row["target_b"]["mentions"] for row in rows], [1, 1, 0, 1, 1])
        # stance and sentiment per bucket
        self.assertEqual(rows[0]["target_a"]["stance"]["support"], 2)
        self.assertEqual(rows[0]["target_b"]["stance"]["oppose"], 1)
        self.assertEqual(rows[4]["target_a"]["stance"], {"support": 1, "oppose": 1, "neutral": 0, "uncertain": 0, "no_political_stance": 0})
        self.assertEqual(rows[4]["target_a"]["sentiment"]["not_analyzed"], 1)
        self.assertEqual(rows[2]["target_a"], {"mentions": 0, "stance": {"support": 0, "oppose": 0, "neutral": 0, "uncertain": 0, "no_political_stance": 0}, "sentiment": {"positive": 0, "neutral": 0, "negative": 0, "not_analyzed": 0}})

    def test_month_buckets(self):
        rows = run(self.db, interval="month")["timeline"]
        self.assertEqual([row["period_start"] for row in rows], ["2026-01-01", "2026-02-01"])
        self.assertEqual([row["period_end"] for row in rows], ["2026-01-31", "2026-02-28"])
        self.assertEqual([row["target_a"]["mentions"] for row in rows], [2, 2])
        self.assertEqual([row["target_b"]["mentions"] for row in rows], [3, 1])

    def test_day_buckets_follow_the_date_range(self):
        rows = run(self.db, start="2026-01-05", end="2026-01-07", interval="DAY")["timeline"]
        self.assertEqual([row["period_start"] for row in rows], ["2026-01-05", "2026-01-06", "2026-01-07"])
        self.assertEqual([row["target_a"]["mentions"] for row in rows], [1, 0, 1])

    def test_month_boundary_and_december(self):
        rows = run(self.db, start="2025-12-15", end="2026-01-10", interval="month")["timeline"]
        self.assertEqual([row["period_start"] for row in rows], ["2025-12-01", "2026-01-01"])
        self.assertEqual(rows[0]["period_end"], "2025-12-31")

    def test_bucket_limit(self):
        with self.assertRaises(ComparisonError):
            run(self.db, start="2000-01-01", end="2026-01-01", interval="day")
        # the same span by month is fine
        rows = run(self.db, start="2000-01-01", end="2026-01-01", interval="month")["timeline"]
        self.assertLessEqual(len(rows), MAX_TIMELINE_BUCKETS)


class InvalidInput(ComparisonTestCase):

    def assertRejected(self, message_part, **kwargs):
        with self.assertRaises(ComparisonError) as ctx:
            run(self.db, **kwargs)
        self.assertIn(message_part, str(ctx.exception))

    def test_unknown_targets(self):
        self.assertRejected("Unknown target_a", a="Harish")
        self.assertRejected("Unknown target_b", b="Telangana")

    def test_ambiguous_targets(self):
        self.assertRejected("Enter one leader or party", a="BRS KCR")
        self.assertRejected("Enter one leader or party", b="Harish Rao BRS")

    def test_identical_targets(self):
        self.assertRejected("must be different", a="KCR", b="K.C.R")
        self.assertRejected("must be different", a="TRS", b="BRS")

    def test_empty_targets(self):
        self.assertRejected("target_a is required", a="   ")

    def test_invalid_dates(self):
        self.assertRejected("not a valid date", start="2026-13-01")
        self.assertRejected("not a valid date", end="2026-02-30")
        self.assertRejected("format YYYY-MM-DD", start="01-02-2026")
        self.assertRejected("format YYYY-MM-DD", start="2026-1-5")
        self.assertRejected("format YYYY-MM-DD", end="2026-01-01T00:00:00")
        self.assertRejected("on or before", start="2026-02-01", end="2026-01-01")

    def test_invalid_interval(self):
        self.assertRejected("interval must be one of", interval="year")

    def test_invalid_input_runs_no_query(self):
        with QueryCounter(self.engine) as counter:
            with self.assertRaises(ComparisonError):
                run(self.db, a="Harish")
        self.assertEqual(counter.statements, [])


class EmptyDataset(unittest.TestCase):

    def setUp(self):
        self.engine, self.db = make_session()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_empty_database(self):
        r = run(self.db)
        self.assertFalse(r["comparison_metadata"]["has_data"])
        self.assertEqual(r["comparison_metadata"]["comments_scanned"], 0)
        self.assertEqual(r["timeline"], [])
        for side in ("target_a", "target_b"):
            o = r["overall_comparison"][side]
            self.assertEqual(o["relevant_comments"], 0)
            self.assertIsNone(o["average_sentiment_confidence"])
            self.assertIsNone(o["average_stance_confidence"])
            self.assertEqual(sum(o["stance"].values()), 0)
        self.assertEqual(r["audience_overlap"], {"unit": "comments", "both": 0, "only_target_a": 0, "only_target_b": 0})

    def test_empty_range_is_zero_filled(self):
        rows = run(self.db, start="2026-01-01", end="2026-01-14", interval="week")["timeline"]
        self.assertEqual([row["period_start"] for row in rows], ["2025-12-29", "2026-01-05", "2026-01-12"])
        self.assertTrue(all(row["target_a"]["mentions"] == 0 for row in rows))


class QueryEfficiency(ComparisonTestCase):

    def test_exactly_two_select_queries(self):
        with QueryCounter(self.engine) as counter:
            run(self.db)
        self.assertEqual(len(counter.statements), 2)
        self.assertTrue(all(s.lstrip().upper().startswith("SELECT") for s in counter.statements))

    def test_query_count_does_not_grow_with_data(self):
        s = Seeder(self.db)
        s.videos = self.seed.videos
        for i in range(60):
            s.comment(f"x{i}", f"KCR and Revanth comment {i}", datetime(2026, 1, 20), "v1")
            s.sentiment(f"x{i}", "Neutral", 0.5, T0)
        self.db.commit()
        with QueryCounter(self.engine) as counter:
            r = run(self.db)
        self.assertEqual(len(counter.statements), 2)
        self.assertEqual(r["audience_overlap"]["both"], 62)

    def test_read_only(self):
        before = (
            self.db.query(models.Comment).count(),
            self.db.query(models.Sentiment).count(),
            [(x.id, x.stance, x.stance_target) for x in self.db.query(models.Sentiment).order_by(models.Sentiment.id)],
        )
        with QueryCounter(self.engine) as counter:
            run(self.db)
        after = (
            self.db.query(models.Comment).count(),
            self.db.query(models.Sentiment).count(),
            [(x.id, x.stance, x.stance_target) for x in self.db.query(models.Sentiment).order_by(models.Sentiment.id)],
        )
        self.assertEqual(before, after)
        self.assertFalse(any(
            s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for s in counter.statements
        ))


class Router(ComparisonTestCase):

    def call(self, **overrides):
        params = dict(
            target_a="KCR", target_b="Revanth Reddy",
            start_date=None, end_date=None, interval="week", db=self.db,
        )
        params.update(overrides)
        return comparison_router.compare(**params)

    def test_returns_comparison(self):
        r = self.call()
        self.assertEqual(r["overall_comparison"]["target_a"]["relevant_comments"], 5)

    def test_invalid_input_is_http_400(self):
        for overrides in [
            {"target_a": "Harish"},
            {"target_a": "BRS KCR"},
            {"target_b": "KCR"},
            {"start_date": "2026-13-01"},
            {"start_date": "2026-02-01", "end_date": "2026-01-01"},
            {"interval": "year"},
        ]:
            with self.subTest(**overrides):
                with self.assertRaises(HTTPException) as ctx:
                    self.call(**overrides)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertTrue(ctx.exception.detail)

    def test_route_definition(self):
        routes = {
            (route.path, tuple(sorted(route.methods)))
            for route in comparison_router.router.routes
        }
        self.assertIn(("/compare", ("GET",)), routes)

    def test_registered_in_main(self):
        # Read main.py as text: importing it loads the YouTube
        # service and the sentiment model.
        path = os.path.join(os.path.dirname(__file__), "..", "main.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        self.assertIn(
            "from app.routers.comparison_router import router as comparison_router",
            source,
        )
        self.assertIn("app.include_router(comparison_router)", source)
        # existing routers untouched
        for name in ("youtube_router", "sentiment_router", "dataset_router"):
            self.assertIn(f"app.include_router({name})", source)


if __name__ == "__main__":
    unittest.main()
