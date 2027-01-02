"""Unit tests for mxy.tasks.ComposerSprintSeedNormalizer wave queue normalization."""

from __future__ import annotations

import json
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

import mxy.tasks  # noqa: E402
from mxy.tasks.ComposerSprintSeedNormalizer import (  # noqa: E402
    ComposerSprintSeedNormalizer,
)
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestComposerSprintSeedNormalizer(unittest.TestCase):
    """Verifies pre-seeded [SPRINT] detection, text packing, and Batch-1 /raw-file specs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "audio", "hcip"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        prof = self.root / "config" / "prompts" / "profiles" / "gemini_web.md"
        prof.parent.mkdir(parents=True, exist_ok=True)
        prof.write_text("# Gemini Web Profile\n", encoding="utf-8")
        self.brief = self.root / "audio" / "data" / "m1" / "brief.md"
        self.brief.parent.mkdir(parents=True, exist_ok=True)
        self.brief.write_text("# Meeting Brief\nSpeakers: Wade, Todd\n", encoding="utf-8")
        self.part1 = self.root / "audio" / "data" / "m1" / "part01.m4a"
        self.part2 = self.root / "audio" / "data" / "m1" / "part02.m4a"
        self.part1.write_bytes(b"\x00\x00\x00\x18ftypM4A part01-bytes")
        self.part2.write_bytes(b"\x00\x00\x00\x18ftypM4A part02-bytes")
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extract_preseeded_manifest_variants(self) -> None:
        b5 = "\x60" * 5
        raw_json = '{"sprint_id": "AX-01", "batches": []}'
        fenced = f"[HIGH]\n{b5}text\n[SPRINT]\n{raw_json}\n[/SPRINT]\n{b5}\n"
        self.assertEqual(
            ComposerSprintSeedNormalizer.extract_standalone_sprint_json(fenced),
            raw_json,
        )
        plain = f"[SPRINT]\n{raw_json}\n[/SPRINT]"
        self.assertEqual(
            ComposerSprintSeedNormalizer.extract_standalone_sprint_json(plain),
            raw_json,
        )
        prose = f"Explain this manifest:\n[SPRINT]\n{raw_json}\n[/SPRINT]"
        self.assertIsNone(
            ComposerSprintSeedNormalizer.extract_standalone_sprint_json(prose)
        )

    def test_normalize_enqueue_packs_and_raw_m4a(self) -> None:
        b5 = "\x60" * 5
        manifest = {
            "sprint_id": "AX-W01",
            "title": "AudioX Transcription Wave 01",
            "kind": "corpus",
            "post_batch_hook": "audiox_chunk_tx",
            "target_projects": ["audio"],
            "context_files": [
                "AGENTS.md",
                "config/prompts/profiles/gemini_web.md",
                "audio/data/m1/brief.md",
                "audio/data/m1/part02.m4a",
            ],
            "batches": [
                {
                    "id": "b1-p01",
                    "title": "Transcribe Part 01",
                    "gear": "HIGH",
                    "expected_files": ["audio/data/m1/part01.md"],
                    "input_files": ["audio/data/m1/part01.m4a"],
                    "prompt": "Transcribe attached part01.m4a verbatim.",
                },
                {
                    "id": "b2-p02",
                    "title": "Transcribe Part 02",
                    "gear": "MED",
                    "expected_files": ["audio/data/m1/part02.md"],
                    "input_files": ["audio/data/m1/part02.m4a"],
                    "prompt": "Transcribe attached part02.m4a verbatim.",
                },
            ],
        }
        prompt_in = f"{b5}text\n[SPRINT]\n{json.dumps(manifest)}\n[/SPRINT]\n{b5}"
        res = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths,
            prompt=prompt_in,
            mode="send",
            target="new",
            gear="NONE",
            files=[],
        )
        self.assertEqual(res["gear"], "HIGH")
        self.assertEqual(res["target"], "new")
        self.assertEqual(res["target_selector"], "new_tab")
        self.assertEqual(
            res["prompt"], "[HIGH]\nTranscribe attached part01.m4a verbatim."
        )
        specs = res["file_specs"]
        self.assertEqual(len(specs), 2)
        pack_spec, audio_spec = specs[0], specs[1]
        self.assertEqual(pack_spec["encoding"], "utf-8")
        pack_buf = pack_spec["content"]
        self.assertTrue(
            "Meeting Brief" in pack_buf,
            f"Missing brief in {len(pack_buf)}B pack",
        )
        self.assertFalse("part02.m4a" in pack_buf)
        self.assertTrue(audio_spec["is_binary"])
        self.assertEqual(audio_spec["rel_path"], "audio/data/m1/part01.m4a")
        self.assertEqual(audio_spec["mime_type"], "audio/mp4")
        self.assertEqual(
            audio_spec["raw_url"],
            "/raw-file?rel_path=audio/data/m1/part01.m4a",
        )
        self.assertNotIn("content", audio_spec)

        extra = res["extra_fields"]
        self.assertTrue(extra["is_preseeded_sprint"])
        self.assertEqual(extra["sprint_id"], "AX-W01")
        self.assertEqual(
            extra["sprint_manifest"]["context_files"],
            [
                "AGENTS.md",
                "config/prompts/profiles/gemini_web.md",
                "audio/data/m1/brief.md",
            ],
        )
        seed_state = extra["seed_sprint_state"]
        self.assertEqual(seed_state["currentBatchIndex"], 0)
        self.assertEqual(seed_state["maxDiscoveryTurns"], 0)
        self.assertEqual(seed_state["batchId"], "b1-p01")
        self.assertTrue(seed_state["shouldSend"])
        self.assertEqual(len(seed_state["plan"]["batches"]), 2)
        self.assertEqual(
            seed_state["plan"]["batches"][1]["input_files"],
            ["audio/data/m1/part02.m4a"],
        )

    def test_normalize_enqueue_wave_pack_passthru(self) -> None:
        wave_pack = self.root / "hcip" / "data" / "wave_01_pack.txt"
        wave_pack.write_text("Transcript payload for synthesis\n", encoding="utf-8")
        synth_manifest = {
            "sprint_id": "AX-SYN-1",
            "name": "Synthesis Wave 1",
            "kind": "corpus",
            "target_projects": ["hcip"],
            "context_files": ["AGENTS.md"],
            "batches": [
                {
                    "id": "b1-syn",
                    "name": "Layer A Synthesis",
                    "gear": "MED",
                    "expected_files": ["hcip/data/m1/analysis.md"],
                    "prompt": "Emit Layer-A analysis.md.",
                }
            ],
        }
        res = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths,
            prompt=f"[SPRINT]\n{json.dumps(synth_manifest)}\n[/SPRINT]",
            mode="stage",
            target="new",
            wave_pack_rel="hcip/data/wave_01_pack.txt",
        )
        self.assertEqual(res["gear"], "MED")
        self.assertEqual(len(res["file_specs"]), 1)
        buf = res["file_specs"][0]["content"]
        self.assertTrue("Transcript payload for synthesis" in buf)
        self.assertFalse(res["extra_fields"]["seed_sprint_state"]["shouldSend"])

        non_zero_disc = {
            **synth_manifest,
            "kind": "impl",
            "max_discovery_turns": 1,
        }
        raw_prompt = f"[SPRINT]\n{json.dumps(non_zero_disc)}\n[/SPRINT]"
        passthru = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths, prompt=raw_prompt, mode="stage"
        )
        self.assertEqual(passthru["extra_fields"], {})
        self.assertTrue("[SPRINT]" in passthru["prompt"])

    def test_normalize_enqueue_request_alias(self) -> None:
        """Preserve target_alias selector and warmup_turn1 bool on enqueue items."""
        res = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths,
            prompt="Route to mods chat.",
            mode="send",
            target="current",
            chat_scope="/app/mods_chat",
            target_alias="alias:Mods",
            warmup_turn1=True,
        )
        self.assertEqual(res["target_alias"], "mods")
        self.assertEqual(res["target_selector"], "alias:mods")
        self.assertTrue(res["extra_fields"]["warmup_turn1"])

        with self.assertRaises(ValueError):
            ComposerSprintSeedNormalizer.normalize_enqueue_request(
                self.paths,
                prompt="Bad warmup type",
                warmup_turn1="yes",  # type: ignore[arg-type]
            )

    def test_dedupePromptHeaders_stack(self) -> None:
        """Collapse stacked /model and [GEAR] headers without touching POSIX paths."""
        raw = "/neon med\n[MED]\n/carbon high\n[HIGH]\nRun recon."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(raw, gear="MED"),
            "/neon med\nRun recon.",
        )
        bare_model = "/neon\n[HIGH]\nRun build."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(bare_model, gear="MED"),
            "/neon high\nRun build.",
        )
        stacked_gear = "[HIGH]\n[MED]\nCheck diff."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(stacked_gear, gear="LOW"),
            "[HIGH]\nCheck diff.",
        )
        posix = "/Users/wmh/src/file.py\nInspect."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(posix, gear="HIGH"),
            "[HIGH]\n/Users/wmh/src/file.py\nInspect.",
        )
        norm = ComposerSprintSeedNormalizer.normalize_enqueue_request(
            self.paths,
            prompt="/neon med\n[MED]\n# AUTO-SEAL-SH\n# Sprint AUTO-SEAL-SH: Title\nBody.",
            mode="send",
            target="window",
            gear="MED",
        )
        self.assertEqual(
            norm["prompt"],
            "/neon med\n# Sprint AUTO-SEAL-SH: Title\nBody.",
        )

    def test_dedupePromptHeaders_headings(self) -> None:
        """Remove duplicate # <ID> and redundant bare # <ID> paired with # Sprint <ID>:."""
        paired = "# AUTO-SEAL-SH\n# Sprint AUTO-SEAL-SH: Path Isolation\nDetails."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(paired, gear="NONE"),
            "# Sprint AUTO-SEAL-SH: Path Isolation\nDetails.",
        )
        dup_bare = "# WORK-1\n# WORK-1\nBody."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(dup_bare, gear="NONE"),
            "# WORK-1\nBody.",
        )
        reversed_pair = "# Sprint WORK-2: Demo\n# WORK-2\nBody."
        self.assertEqual(
            ComposerSprintSeedNormalizer.dedupePromptHeaders(reversed_pair, gear="NONE"),
            "# Sprint WORK-2: Demo\nBody.",
        )

    def test_normalize_enqueue_blocks_bad_inputs(self) -> None:
        tok = self.root / "tasks" / "data" / ".exec_auth_token"
        tok.write_text("secret\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            ComposerSprintSeedNormalizer.normalize_enqueue_request(
                self.paths,
                prompt="hi",
                wave_pack_rel="tasks/data/.exec_auth_token",
            )
        missing_audio = {
            "sprint_id": "AX-MISS",
            "title": "Missing Audio",
            "kind": "corpus",
            "target_projects": ["audio"],
            "batches": [
                {
                    "id": "b1",
                    "title": "Missing",
                    "expected_files": ["audio/data/m1/out.md"],
                    "input_files": ["audio/data/m1/does_not_exist.m4a"],
                    "prompt": "Transcribe.",
                }
            ],
        }
        with self.assertRaises(ValueError):
            ComposerSprintSeedNormalizer.normalize_enqueue_request(
                self.paths,
                prompt=f"[SPRINT]\n{json.dumps(missing_audio)}\n[/SPRINT]",
            )

    def test_flow_oo_and_no_import_cycle(self) -> None:
        self.assertIs(
            mxy.tasks.ComposerSprintSeedNormalizer, ComposerSprintSeedNormalizer
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for leaf in (
            "ComposerSprintSeedNormalizer.py",
            "BridgeComposerQueueService.py",
        ):
            rel = f"tasks/lib/python/mxy/tasks/{leaf}"
            src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(verifier.inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
