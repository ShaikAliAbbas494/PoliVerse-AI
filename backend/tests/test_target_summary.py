"""
Target-summary metrics (Phase 0 dashboard fix: current video only).

Run from the repository root or the backend folder:
    backend\\venv\\Scripts\\python -m pytest

PostgreSQL, the YouTube API and the ML models are never touched;
youtube_router.py (which loads the sentiment model) and the zero-shot
experiment are checked from source only.
"""

import ast
import os
import subprocess
import unittest

from app.routers import sentiment_router
from app.services import target_summary
from app.services.target_summary import SCOPE_VIDEO, summarize_target


BACKEND = os.path.join(os.path.dirname(__file__), "..")


def row(mentioned, sentiment, stance):
    return {"mentioned": mentioned, "sentiment": sentiment, "stance": stance}


# -----------------------------------------
# PURE AGGREGATION (one video)
# -----------------------------------------

class SummarizeTarget(unittest.TestCase):

    def setUp(self):
        # 10 comments in the video, 4 mention the target.
        self.rows = (
            [row(True, "Positive", "Support"),
             row(True, "Negative", "Oppose"),
             row(True, "Neutral", "Uncertain"),
             row(True, "Neutral", "No Political Stance")]
            + [row(False, "Positive", "No Political Stance")] * 6
        )
        self.summary = summarize_target(self.rows, "KCR", "kcr")

    def test_counts(self):
        s = self.summary
        self.assertEqual(s["comments_analyzed"], 10)
        self.assertEqual(s["target_mentions"], 4)
        self.assertEqual(s["scope"], SCOPE_VIDEO)
        self.assertEqual(s["scope"], "video")
        self.assertEqual(s["target"], "KCR")
        self.assertEqual(s["resolved_target"], "kcr")

    def test_distributions_only_cover_mentions(self):
        s = self.summary
        self.assertEqual(s["sentiment"]["positive"], 1)  # not 7
        self.assertEqual(s["stance"]["no_political_stance"], 1)  # not 7

    def test_distributions_add_up_to_mentions(self):
        s = self.summary
        self.assertEqual(sum(s["sentiment"].values()), s["target_mentions"])
        self.assertEqual(sum(s["stance"].values()), s["target_mentions"])

    def test_no_percentage_can_exceed_100(self):
        s = self.summary
        for value in list(s["sentiment"].values()) + list(s["stance"].values()):
            self.assertLessEqual(value / s["target_mentions"], 1.0)

    def test_missing_or_unknown_labels(self):
        s = summarize_target(
            [row(True, None, None), row(True, "Joy", "Maybe")], "BJP"
        )
        self.assertEqual(s["sentiment"]["not_analyzed"], 2)
        self.assertEqual(s["stance"]["not_analyzed"], 2)

    def test_empty_video(self):
        s = summarize_target([], "BJP")
        self.assertEqual(s["comments_analyzed"], 0)
        self.assertEqual(s["target_mentions"], 0)
        self.assertEqual(sum(s["stance"].values()), 0)

    def test_definitions_present(self):
        for key in ("comments_analyzed", "target_mentions", "sentiment", "stance"):
            self.assertIn(key, self.summary["definitions"])


# -----------------------------------------
# CURRENT VIDEO ONLY (no stored-data aggregation)
# -----------------------------------------

class CurrentVideoOnly(unittest.TestCase):

    def test_module_has_no_database_access(self):
        path = os.path.join(BACKEND, "app", "services", "target_summary.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imported = {
            alias.name for n in ast.walk(tree)
            if isinstance(n, (ast.Import, ast.ImportFrom))
            for alias in n.names
        }
        self.assertEqual(imported, set())
        self.assertFalse(hasattr(target_summary, "stored_target_summary"))

    def test_no_stored_data_summary_endpoint(self):
        paths = {route.path for route in sentiment_router.router.routes}
        self.assertNotIn("/sentiment/target-summary", paths)
        # existing endpoints unchanged
        self.assertIn("/sentiment/summary", paths)
        self.assertIn("/sentiment/stance-summary", paths)

    def test_fetch_comments_returns_video_summary(self):
        # Checked from source so the test does not load the ML model.
        # The analysis moved from the router's fetch_comments to the
        # shared app/services/youtube_analysis.py (Phase 3); the router
        # must still call it.
        router_path = os.path.join(BACKEND, "app", "routers", "youtube_router.py")
        with open(router_path, encoding="utf-8") as f:
            router_tree = ast.parse(f.read())
        fetch_comments = next(
            n for n in router_tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "fetch_comments"
        )
        self.assertIn("run_comment_analysis", {
            n.func.id for n in ast.walk(fetch_comments)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        })

        path = os.path.join(BACKEND, "app", "services", "youtube_analysis.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        tree = ast.parse(source)

        func = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "run_comment_analysis"
        )
        calls = {
            n.func.id for n in ast.walk(func)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }
        self.assertIn("summarize_target", calls)
        self.assertIn("resolve_target", calls)

        # the summary is built from this request's analysed comments
        summary_call = next(
            n for n in ast.walk(func)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "summarize_target"
        )
        self.assertIn("analyzed_comments", ast.unparse(summary_call))

        # new keys added, existing keys kept for compatibility
        for key in ('"target_summary"', '"target_summary_unavailable_reason"',
                    '"target_sentiment"', '"target_stance"',
                    '"target_relevant_comments"', '"total_comments"'):
            self.assertIn(key, source)


# -----------------------------------------
# PYTEST COLLECTION SAFETY + STANDALONE EXPERIMENT
# -----------------------------------------

EXPERIMENT = os.path.join(
    BACKEND, "scripts", "experiments", "zero_shot_stance_experiment.py"
)


class CollectionSafety(unittest.TestCase):

    def test_no_test_files_outside_tests_folder(self):
        # A test_*.py file elsewhere in backend/ would be collected by
        # pytest and imported (the old zero-shot experiment loaded a
        # large transformer model this way).
        stray = []
        for root, dirs, files in os.walk(BACKEND):
            dirs[:] = [d for d in dirs if d not in ("venv", ".venv", "tests", "__pycache__")]
            stray += [os.path.join(root, f) for f in files
                      if f.startswith("test_") and f.endswith(".py")]
        self.assertEqual(stray, [])

    def test_experiment_is_a_valid_standalone_script(self):
        # Parsed, never executed: running it downloads a model.
        with open(EXPERIMENT, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        modules = {
            (n.module if isinstance(n, ast.ImportFrom) else alias.name).split(".")[0]
            for n in ast.walk(tree)
            if isinstance(n, (ast.Import, ast.ImportFrom))
            for alias in n.names
        }
        # no project-relative imports that the move could break
        self.assertEqual(modules, {"transformers"})

    def test_experiment_code_unchanged_by_move(self):
        # Same code as the committed backend/test_target_stance.py,
        # apart from the added comment header.
        original = subprocess.run(
            ["git", "show", "HEAD:backend/test_target_stance.py"],
            cwd=BACKEND, capture_output=True, text=True, encoding="utf-8",
        )
        if original.returncode != 0:
            self.skipTest("git history not available")
        with open(EXPERIMENT, encoding="utf-8") as f:
            moved = f.read()
        self.assertEqual(
            ast.dump(ast.parse(moved)), ast.dump(ast.parse(original.stdout))
        )


if __name__ == "__main__":
    unittest.main()
