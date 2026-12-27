"""Unit tests for mxy.tasks.JsonPatchApplier keyed-predicate JSON operations."""

import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.JsonPatchApplier import JsonPatchApplier  # noqa: E402


class TestJsonPatchApplier(unittest.TestCase):
    """Verify set, leaf set->upsert, append, delete, and fail-closed guards."""

    def setUp(self) -> None:
        self.applier = JsonPatchApplier()
        self.base_doc = {
            "schemaVersion": 2,
            "settings": {"maxStreams": 1, "debug": False},
            "targets": [
                {
                    "project": "chatx",
                    "enabled": True,
                    "modules": ["chromex/TabSidePanelRouter.js"],
                    "steps": [{"id": 10, "label": "lint"}, {"id": 20, "label": "test"}],
                },
                {
                    "project": "audio",
                    "enabled": False,
                    "modules": ["chromex/WorkerTimer.js"],
                    "steps": [],
                },
            ],
        }
        self.base_text = json.dumps(self.base_doc, indent=2) + "\n"

    def test_apply_patch_keyed_ops(self) -> None:
        pipe_esc = "\\" + "vert{}"
        patch_payload = (
            "{\n"
            '  "operations": [\n'
            '    {"op": "set", "path": "settings.maxStreams", "value": 2},\n'
            f'    {{"op": "upsert", "path": "settings.modePattern", "value": "HIGH{pipe_esc}MED"}},\n'
            '    {"op": "set", "path": "targets[project=chatx]/steps[id=20]/label", "value": "unit-test"},\n'
            '    {"op": "append", "path": "targets[project=chatx].modules", "value": "markdown/MarkdownFenceCodec.js"},\n'
            '    {"op": "upsert", "path": "targets[project=compactorx]", "value": {"enabled": true, "modules": []}},\n'
            '    {"op": "upsert", "path": "targets[project=audio]", "value": {"project": "audio", "enabled": true, "modules": ["chromex/WorkerTimer.js"], "steps": []}},\n'
            '    {"op": "delete", "path": "targets[project=chatx].steps[id=10]"}\n'
            "  ]\n"
            "}\n"
        )

        out_txt, err = self.applier.apply_patch(self.base_text, patch_payload)
        self.assertIsNone(err)
        assert out_txt is not None
        self.assertTrue(out_txt.endswith("\n"))

        updated = json.loads(out_txt)
        self.assertEqual(updated["settings"]["maxStreams"], 2)
        self.assertEqual(updated["settings"]["modePattern"], "HIGH|MED")

        by_proj = {t["project"]: t for t in updated["targets"]}
        self.assertEqual(
            by_proj["chatx"]["modules"],
            ["chromex/TabSidePanelRouter.js", "markdown/MarkdownFenceCodec.js"],
        )
        self.assertEqual(by_proj["chatx"]["steps"], [{"id": 20, "label": "unit-test"}])
        self.assertTrue(by_proj["audio"]["enabled"])
        self.assertEqual(by_proj["compactorx"], {"project": "compactorx", "enabled": True, "modules": []})

    def test_apply_patch_leaf_set_upserts(self) -> None:
        patch_payload = json.dumps([
            {"op": "set", "path": "newRootKey", "value": "v1.13.19"},
            {"op": "set", "path": "settings.newLeafFlag", "value": True},
            {"op": "set", "path": "targets[project=chatx].owner", "value": "Wade Holst"},
        ])
        out_txt, err = self.applier.apply_patch(self.base_text, patch_payload)
        self.assertIsNone(err)
        assert out_txt is not None
        updated = json.loads(out_txt)
        self.assertEqual(updated["newRootKey"], "v1.13.19")
        self.assertIs(updated["settings"]["newLeafFlag"], True)
        self.assertEqual(updated["targets"][0]["owner"], "Wade Holst")

        # Missing intermediate parent dicts must still fail closed on set
        _, err_missing_parent = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "set", "path": "missingParent.leafKey", "value": 1}]),
        )
        self.assertIsNotNone(err_missing_parent)
        self.assertIn("matched 0 parent objects", err_missing_parent or "")

        _, err_missing_pred_parent = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "set", "path": "targets[project=nobody].leafKey", "value": 1}]),
        )
        self.assertIsNotNone(err_missing_pred_parent)
        self.assertIn("matched 0 parent objects", err_missing_pred_parent or "")

        # Non-dict parent (e.g. list) fails closed when setting a dict leaf key
        _, err_list_parent = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "set", "path": "targets.leafOnArray", "value": 1}]),
        )
        self.assertIsNotNone(err_list_parent)
        self.assertIn("matched 0 parent objects", err_list_parent or "")

    def test_apply_patch_root_dict_set(self) -> None:
        """Verify top-level root dict set works on '.', '/', and '$' and fails closed otherwise."""
        for root_sel in (".", "/", "$"):
            replacement = {"schemaVersion": 3, "meta": {"tag": root_sel}}
            payload = json.dumps([
                {"op": "set", "path": root_sel, "value": replacement},
                {"op": "set", "path": "$.meta.updated", "value": True},
            ])
            out_txt, err = self.applier.apply_patch(self.base_text, payload)
            self.assertIsNone(err, msg=f"Unexpected error for {root_sel}: {err}")
            assert out_txt is not None
            parsed = json.loads(out_txt)
            self.assertEqual(
                parsed,
                {"schemaVersion": 3, "meta": {"tag": root_sel, "updated": True}},
            )

        for bad_op in ("delete", "upsert", "append"):
            op_item = {"op": bad_op, "path": "."}
            if bad_op != "delete":
                op_item["value"] = {"a": 1}
            _, op_err = self.applier.apply_patch(self.base_text, json.dumps([op_item]))
            self.assertIsNotNone(op_err)

        _, non_dict_val_err = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "set", "path": "/", "value": [1, 2, 3]}]),
        )
        self.assertIsNotNone(non_dict_val_err)

        _, list_root_err = self.applier.apply_patch(
            "[1, 2, 3]\n",
            json.dumps([{"op": "set", "path": "$", "value": {"a": 1}}]),
        )
        self.assertIsNotNone(list_root_err)

    def test_apply_patch_fails_closed(self) -> None:
        # 1. delete on missing dict key -> fail closed
        _, err_missing_key_del = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "delete", "path": "settings.nonExistent"}]),
        )
        self.assertIsNotNone(err_missing_key_del)
        self.assertIn("matched 0", err_missing_key_del or "")

        # 2. set or delete on missing predicated array element -> fail closed
        for op_kind in ("set", "delete"):
            payload = {"op": op_kind, "path": "targets[project=nobody]"}
            if op_kind == "set":
                payload["value"] = {"project": "nobody"}
            _, err_pred = self.applier.apply_patch(self.base_text, json.dumps([payload]))
            self.assertIsNotNone(err_pred)
            self.assertIn("matched 0", err_pred or "")

        # 3. set, upsert, or delete matching >1 ambiguous array elements -> fail closed
        dup_doc = json.dumps(
            {
                "items": [
                    {"role": "worker", "val": 1},
                    {"role": "worker", "val": 2},
                ]
            }
        )
        for op_kind in ("set", "upsert", "delete"):
            op_obj = {"op": op_kind, "path": "items[role=worker]"}
            if op_kind != "delete":
                op_obj["value"] = {"role": "worker", "val": 9}
            _, amb_err = self.applier.apply_patch(dup_doc, json.dumps([op_obj]))
            self.assertIsNotNone(amb_err, msg=f"Expected multi-match failure on {op_kind}")

        _, amb_leaf_err = self.applier.apply_patch(
            dup_doc,
            json.dumps([{"op": "set", "path": "items[role=worker].extra", "value": 3}]),
        )
        self.assertIsNotNone(amb_leaf_err)
        self.assertIn("matched 2 parent objects", amb_leaf_err or "")

        # 4. Fragile numeric array indices [0] or .0 are rejected
        for idx_path in ("targets[0].enabled", "targets.0.enabled"):
            _, idx_err = self.applier.apply_patch(
                self.base_text,
                json.dumps([{"op": "set", "path": idx_path, "value": False}]),
            )
            self.assertIsNotNone(idx_err)

        # 5. append on non-list node -> fail closed
        _, app_err = self.applier.apply_patch(
            self.base_text,
            json.dumps([{"op": "append", "path": "settings", "value": "bad"}]),
        )
        self.assertIsNotNone(app_err)
        self.assertIn("expected list", app_err or "")


if __name__ == "__main__":
    unittest.main()
