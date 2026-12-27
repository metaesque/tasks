"""Unit tests for mxy.tasks.GitThreeWayMerger 3-way merges, SHA-256 cache, & checkpoints."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.GitThreeWayMerger import GitThreeWayMerger  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestGitThreeWayMerger(unittest.TestCase):
    """Verifies BASE caching, index-free git merge-file, 409 collisions, and checkpoint refs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.merger = GitThreeWayMerger(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cache_base_text_and_lookup_prefix(self) -> None:
        rel = "tasks/lib/python/mxy/tasks/Sample.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        body = "class Sample:\n    def value(self) -> int:\n        return 1\n"
        abs_p.write_text(body, encoding="utf-8")

        cached_map = self.merger.cache_files([rel], source_route="/pack")
        full_sha = cached_map[rel]
        self.assertTrue(self.merger.has_cached_sha(full_sha))
        self.assertTrue(self.merger.has_cached_sha(full_sha[:12]))

        hit_exact = self.merger.lookup_base_text(full_sha, rel)
        hit_prefix = self.merger.lookup_base_text(full_sha[:12], rel)
        self.assertEqual(hit_exact, (full_sha, body))
        self.assertEqual(hit_prefix, (full_sha, body))

    def test_merge_texts_clean_and_idempotent(self) -> None:
        rel = "tasks/lib/python/mxy/tasks/Mod.py"
        abs_p = self.root / rel
        base = (
            "class Mod:\n"
            "    def run(self) -> tuple:\n"
            "        a = 1\n"
            "        b = 2\n"
            "        c = 3\n"
            "        d = 4\n"
            "        return (a, d)\n"
        )
        ours = base.replace("a = 1", "a = 10")
        theirs = base.replace("d = 4", "d = 40")

        idem = self.merger.merge_texts(rel, abs_p, theirs, base, theirs)
        self.assertTrue(idem["ok"])
        self.assertTrue(idem["idempotent"])
        self.assertFalse(idem["auto_merged"])

        merged = self.merger.merge_texts(rel, abs_p, ours, base, theirs)
        self.assertTrue(merged["ok"])
        self.assertTrue(merged["auto_merged"])
        self.assertIn("a = 10", merged["content"])
        self.assertIn("d = 40", merged["content"])

    def test_merge_texts_line_collision_409(self) -> None:
        rel = "tasks/lib/python/mxy/tasks/Collide.py"
        abs_p = self.root / rel
        base = "class Collide:\n    def v(self) -> int:\n        return 1\n"
        ours = "class Collide:\n    def v(self) -> int:\n        return 2\n"
        theirs = "class Collide:\n    def v(self) -> int:\n        return 3\n"

        res = self.merger.merge_texts(rel, abs_p, ours, base, theirs)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "conflict")
        self.assertEqual(res["status_code"], 409)
        self.assertGreaterEqual(res["conflict_count"], 1)

    def test_merge_file_write_and_patch_write(self) -> None:
        rel = "tasks/lib/python/mxy/tasks/Svc.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        base = (
            "class Svc:\n"
            "    def compute(self) -> int:\n"
            "        top = 1\n"
            "        mid = 2\n"
            "        keep = 3\n"
            "        bot = 4\n"
            "        return top + bot\n"
        )
        base_sha = self.merger.cache_base_text(rel, base, source_route="/read-files")
        ours = base.replace("top = 1", "top = 100")
        abs_p.write_text(ours, encoding="utf-8")

        patch_body = (
            "@@ replace Svc.compute\n"
            "def compute(self) -> int:\n"
            "    top = 1\n"
            "    mid = 2\n"
            "    keep = 3\n"
            "    bot = 400\n"
            "    return top + bot\n"
        )
        p_res = self.merger.merge_patch_write(rel, abs_p, [patch_body], base_sha[:12])
        self.assertTrue(p_res["ok"])
        self.assertTrue(p_res["auto_merged"])
        staged = self.merger.consume_staged_merge(rel, ours)
        self.assertIsNotNone(staged)
        assert staged is not None
        self.assertIn("top = 100", staged)
        self.assertIn("bot = 400", staged)

        f_theirs = base.replace("bot = 4", "bot = 900")
        f_res = self.merger.merge_file_write(rel, abs_p, f_theirs, base_sha[:12], stage_result=False)
        self.assertTrue(f_res["ok"])
        self.assertIn("top = 100", f_res["content"])
        self.assertIn("bot = 900", f_res["content"])

    def test_record_checkpoint_preserves_index(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "Wade Holst",
            "GIT_AUTHOR_EMAIL": "wade@hq.example.com",
            "GIT_COMMITTER_NAME": "Wade Holst",
            "GIT_COMMITTER_EMAIL": "wade@hq.example.com",
        }
        subprocess.run(["git", "init"], cwd=self.root, env=env, check=True, capture_output=True)
        tracked = self.root / "tasks" / "lib" / "Tracked.py"
        tracked.write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "tasks/lib/Tracked.py"], cwd=self.root, env=env, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.root, env=env, check=True, capture_output=True)

        staged_user = self.root / "tasks" / "lib" / "UserStaged.py"
        staged_user.write_text("USER_STAGED = True\n", encoding="utf-8")
        subprocess.run(["git", "add", "tasks/lib/UserStaged.py"], cwd=self.root, env=env, check=True)

        index_path = self.root / ".git" / "index"
        index_bytes_before = index_path.read_bytes()
        head_before = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.root, env=env, check=True, capture_output=True, text=True
        ).stdout.strip()

        tracked.write_text("X = 2\n", encoding="utf-8")
        batch_new = self.root / "tasks" / "lib" / "BatchNew.py"
        batch_new.write_text("BATCH_NEW = 42\n", encoding="utf-8")

        cp = self.merger.record_checkpoint(
            "sprint_p1", "B2", written_files=["tasks/lib/Tracked.py", "tasks/lib/BatchNew.py"]
        )
        self.assertTrue(cp["ok"])
        self.assertEqual(cp["ref"], "refs/metaclaw/checkpoints/sprint_p1/B2")
        self.assertEqual(index_path.read_bytes(), index_bytes_before)

        head_after = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.root, env=env, check=True, capture_output=True, text=True
        ).stdout.strip()
        self.assertEqual(head_after, head_before)

        blob_out = subprocess.run(
            ["git", "show", f"{cp['ref']}:tasks/lib/BatchNew.py"],
            cwd=self.root, env=env, check=True, capture_output=True, text=True,
        ).stdout
        self.assertEqual(blob_out, "BATCH_NEW = 42\n")

    def test_record_checkpoint_non_git_skips(self) -> None:
        cp = self.merger.record_checkpoint("sprint_p1", "B1", written_files=[])
        self.assertFalse(cp["ok"])
        self.assertTrue(cp["skipped"])

    def test_flow_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "GitThreeWayMerger.py"
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
