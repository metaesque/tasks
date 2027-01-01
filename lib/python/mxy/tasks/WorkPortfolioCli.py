"""Zero-CWD CLI orchestrator for work backlog splitting, indexing, and waves."""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .WorkBacklogSplitter import WorkBacklogSplitter
from .WorkCardReconciler import WorkCardReconciler
from .WorkIndexCompiler import WorkIndexCompiler


class WorkPortfolioCli:
    """Implements split, index, and next subcommands for mxy work."""

    DEFAULT_SLOTS: int = WorkIndexCompiler.DEFAULT_SLOTS

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind zero-CWD workspace root and optional environment seam."""
        self.projects_root = (
            Path(projects_root).expanduser().resolve()
            if projects_root is not None
            else Path(__file__).resolve().parents[5]
        )
        self._environ = dict(environ) if environ is not None else None

    @classmethod
    def buildParser(cls) -> argparse.ArgumentParser:
        """Build backtick-free argparse parser for mxy work subcommands."""
        parser = argparse.ArgumentParser(
            prog="mxy work",
            description=(
                "Split WORK_BACKLOG.md into active work cards, reconcile "
                "completed cards, compile WORK_INDEX.md, and solve waves."
            ),
        )
        parser.add_argument(
            "--projects-root",
            default=None,
            help="Explicit PROJECTS_ROOT directory override.",
        )
        sub = parser.add_subparsers(dest="subcommand", required=True)
        cls._registerSplitParser(sub)
        cls._registerIndexParser(sub)
        cls._registerNextParser(sub)
        cls._registerReconcileParser(sub)
        return parser

    @classmethod
    def _registerSplitParser(cls, sub: Any) -> None:
        """Register the split subcommand and transactional mode flags."""
        p_split = sub.add_parser(
            "split",
            help="Split WORK_BACKLOG.md Sprint and Work Item sections.",
        )
        mode_grp = p_split.add_mutually_exclusive_group()
        mode_grp.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview planned card writes without mutating disk (default).",
        )
        mode_grp.add_argument(
            "--stage",
            action="store_true",
            help="Write candidate cards and manifest into .staging/.",
        )
        mode_grp.add_argument(
            "--commit",
            action="store_true",
            help="Atomically commit active cards and update .split_state.json.",
        )
        p_split.add_argument(
            "--force",
            action="store_true",
            help="Overwrite newer or hand-edited active cards.",
        )
        p_split.add_argument(
            "--source",
            default=None,
            help="Explicit WORK_BACKLOG.md source file override.",
        )
        p_split.add_argument(
            "--work-dir",
            default=None,
            help="Explicit target work directory override.",
        )
        p_split.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )

    @classmethod
    def _registerIndexParser(cls, sub: Any) -> None:
        """Register the index subcommand for WORK_INDEX.md compilation."""
        p_idx = sub.add_parser(
            "index",
            help="Scan active work cards and compile WORK_INDEX.md.",
        )
        p_idx.add_argument(
            "--work-dir",
            default=None,
            help="Explicit work directory override.",
        )
        p_idx.add_argument(
            "--output",
            default=None,
            help="Explicit WORK_INDEX.md output file path.",
        )
        p_idx.add_argument(
            "--stdout",
            action="store_true",
            help="Print compiled Markdown to stdout without writing disk.",
        )
        p_idx.add_argument(
            "--slots",
            type=int,
            default=cls.DEFAULT_SLOTS,
            help="Wave slot count shown in the index header (default 4).",
        )
        p_idx.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )

    @classmethod
    def _registerNextParser(cls, sub: Any) -> None:
        """Register the next subcommand for N-slot disjoint wave solving."""
        p_next = sub.add_parser(
            "next",
            help="Select up to N mutually lock-disjoint ready work cards.",
        )
        p_next.add_argument(
            "--slots",
            type=int,
            default=cls.DEFAULT_SLOTS,
            help="Maximum number of lock-disjoint cards to select (default 4).",
        )
        p_next.add_argument(
            "--work-dir",
            default=None,
            help="Explicit work directory override.",
        )
        p_next.add_argument(
            "--exclude",
            action="append",
            default=[],
            help="Work card ID(s) to exclude (repeatable or comma-separated).",
        )
        p_next.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )

    @classmethod
    def _registerReconcileParser(cls, sub: Any) -> None:
        """Register the reconcile subcommand for archiving completed cards."""
        p_rec = sub.add_parser(
            "reconcile",
            help="Move completed or superseded active cards to completed/YYYY-MM/.",
        )
        mode_grp = p_rec.add_mutually_exclusive_group()
        mode_grp.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview matched archive moves without mutating disk (default).",
        )
        mode_grp.add_argument(
            "--commit",
            action="store_true",
            help="Atomically archive matched cards into completed/YYYY-MM/.",
        )
        p_rec.add_argument(
            "--complete",
            action="append",
            nargs="+",
            default=[],
            metavar="ID",
            help="Explicit work ID(s) to mark completed (repeatable or comma-separated).",
        )
        p_rec.add_argument(
            "--work-dir",
            default=None,
            help="Explicit work directory override.",
        )
        p_rec.add_argument(
            "--completed-doc",
            default=None,
            help="Explicit WORK_COMPLETED.md file override.",
        )
        p_rec.add_argument(
            "--sprints-dir",
            default=None,
            help="Explicit SprintStateLedger sprints directory override.",
        )
        p_rec.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )

    @staticmethod
    def _parseExcludeIds(raw_items: Sequence[str]) -> List[str]:
        """Expand repeatable or comma-separated --exclude values."""
        out: List[str] = []
        for entry in raw_items or ():
            for token in str(entry or "").split(","):
                clean = token.strip()
                if clean and clean not in out:
                    out.append(clean)
        return out

    @staticmethod
    def _parseCompleteIds(raw_items: Sequence[Any]) -> List[str]:
        """Expand repeatable, multi-arg, or comma-separated --complete values."""
        out: List[str] = []
        for entry in raw_items or ():
            parts = entry if isinstance(entry, (list, tuple)) else [entry]
            for part in parts:
                for token in str(part or "").split(","):
                    clean = token.strip()
                    if clean and clean not in out:
                        out.append(clean)
        return out

    @classmethod
    def formatSplitReport(cls, result: Mapping[str, Any]) -> str:
        """Format a concise ASCII summary for split results."""
        counts = result.get("counts") or {}
        lines: List[str] = [
            f"[OK] Work backlog split ({result.get('mode')})",
            f"  source  : {result.get('source_path')}",
            f"  work_dir: {result.get('work_dir')}",
            (
                "  counts  : "
                f"total={result.get('total', 0)} "
                f"create={counts.get('create', 0)} "
                f"update={counts.get('update', 0)} "
                f"unchanged={counts.get('unchanged', 0)} "
                f"skip_hand_edited={counts.get('skip_hand_edited', 0)}"
            ),
        ]
        for item in result.get("items") or []:
            lines.append(
                f"  - [{item.get('action')}] {item.get('id')} -> "
                f"{item.get('rel_path')} ({item.get('reason')})"
            )
        return "\n".join(lines)

    @classmethod
    def formatIndexReport(cls, result: Mapping[str, Any]) -> str:
        """Format a concise ASCII receipt for index compilation."""
        counts = result.get("counts") or {}
        wave = result.get("wave") or {}
        sel = [c.get("id", "") for c in (wave.get("selected") or [])]
        status = "written" if result.get("written") else "preview"
        lines: List[str] = [
            f"[OK] Compiled WORK_INDEX.md ({status})",
            f"  output  : {result.get('output_path')}",
            (
                "  counts  : "
                f"active={counts.get('active_total', 0)} "
                f"ready={counts.get('ready', 0)} "
                f"blocked={counts.get('blocked', 0)} "
                f"completed={counts.get('completed_total', 0)}"
            ),
            (
                f"  wave    : {', '.join(sel) or 'none'} "
                f"(weight={wave.get('total_weight', 0)})"
            ),
        ]
        return "\n".join(lines)

    @classmethod
    def formatWaveReport(cls, result: Mapping[str, Any]) -> str:
        """Format a single-screen ASCII table for selected wave slots."""
        selected = result.get("selected") or []
        slots = result.get("slots", cls.DEFAULT_SLOTS)
        lines: List[str] = [
            (
                f"[OK] Next Disjoint Wave ({len(selected)}/{slots} slots, "
                f"weight={result.get('total_weight', 0)}, "
                f"solver={result.get('solver')})"
            ),
            f"  work_dir: {result.get('work_dir')}",
        ]
        if not selected:
            lines.append("  (no ready work cards available)")
        for idx, card in enumerate(selected, start=1):
            locks = ",".join(card.get("lock_scopes") or [])
            lines.append(
                f"  {idx}. {card.get('id')} [{card.get('priority')}] "
                f"locks={locks} | {card.get('title')}"
            )
        conflicts = result.get("skipped_lock_conflicts") or []
        if conflicts:
            summary = ", ".join(
                f"{c.get('id')}({','.join(c.get('overlap') or [])})"
                for c in conflicts[:6]
            )
            lines.append(f"  skipped_conflicts: {summary}")
        return "\n".join(lines)

    @classmethod
    def formatReconcileReport(cls, result: Mapping[str, Any]) -> str:
        """Format a concise ASCII summary for completed-card reconciliation."""
        lines: List[str] = [
            f"[OK] Work card reconcile ({result.get('mode')})",
            f"  work_dir: {result.get('work_dir')}",
            (
                "  counts  : "
                f"active_scanned={result.get('active_scanned', 0)} "
                f"matched={result.get('matched_count', 0)} "
                f"moved={result.get('moved_count', 0)}"
            ),
        ]
        for item in result.get("moves") or []:
            lines.append(
                f"  - [{item.get('target_status')}] {item.get('id')} -> "
                f"{item.get('dest_rel')} ({item.get('source')})"
            )
        unmatched = result.get("unmatched_explicit") or []
        if unmatched:
            lines.append(f"  unmatched_explicit: {', '.join(unmatched)}")
        return "\n".join(lines)

    def execute(
        self,
        args: argparse.Namespace,
        stdout: Optional[Any] = None,
        stderr: Optional[Any] = None,
    ) -> int:
        """Dispatch parsed subcommand and emit human or JSON output."""
        out = stdout if stdout is not None else sys.stdout
        err = stderr if stderr is not None else sys.stderr
        try:
            if args.subcommand == "split":
                return self._runSplit(args, out)
            if args.subcommand == "index":
                return self._runIndex(args, out)
            if args.subcommand == "next":
                return self._runNext(args, out)
            if args.subcommand == "reconcile":
                return self._runReconcile(args, out)
            print(f"[ERROR] Unknown subcommand: {args.subcommand}", file=err)
            return 2
        except (FileNotFoundError, OSError, ValueError) as exc:
            if getattr(args, "json", False):
                print(
                    json.dumps({"ok": False, "error": str(exc)}, indent=2),
                    file=out,
                )
            else:
                print(f"[ERROR] {exc}", file=err)
            return 1

    def _runSplit(self, args: argparse.Namespace, out: Any) -> int:
        """Execute split subcommand in dry-run, stage, or commit mode."""
        mode = "commit" if args.commit else ("stage" if args.stage else "dry-run")
        splitter = WorkBacklogSplitter(
            projects_root=self.projects_root,
            source_path=args.source,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        res = splitter.split(mode=mode, force=bool(args.force))
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatSplitReport(res), file=out)
        return 0

    def _runIndex(self, args: argparse.Namespace, out: Any) -> int:
        """Execute index subcommand to compile or preview WORK_INDEX.md."""
        compiler = WorkIndexCompiler(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        should_write = (not bool(args.stdout)) or (args.output is not None)
        res = compiler.compileIndex(
            work_dir=args.work_dir,
            output_path=args.output,
            write=should_write,
            slots=int(args.slots),
        )
        if args.json:
            payload = {k: v for k, v in res.items() if k != "markdown"}
            print(json.dumps(payload, indent=2), file=out)
        elif args.stdout:
            print(res["markdown"].rstrip("\n"), file=out)
        else:
            print(self.formatIndexReport(res), file=out)
        return 0

    def _runNext(self, args: argparse.Namespace, out: Any) -> int:
        """Execute next subcommand to solve top N disjoint ready cards."""
        compiler = WorkIndexCompiler(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        excludes = self._parseExcludeIds(args.exclude)
        res = compiler.selectNextWave(
            slots=int(args.slots),
            work_dir=args.work_dir,
            exclude_ids=excludes,
        )
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatWaveReport(res), file=out)
        return 0

    def _runReconcile(self, args: argparse.Namespace, out: Any) -> int:
        """Execute reconcile subcommand in dry-run or commit mode."""
        mode = "commit" if args.commit else "dry-run"
        reconciler = WorkCardReconciler(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            sprints_dir=args.sprints_dir,
            completed_doc=args.completed_doc,
            environ=self._environ,
        )
        complete_ids = self._parseCompleteIds(args.complete)
        res = reconciler.reconcile(mode=mode, complete_ids=complete_ids)
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatReconcileReport(res), file=out)
        return 0

    @classmethod
    def runCli(
        cls,
        argv: Optional[Sequence[str]] = None,
        stdout: Optional[Any] = None,
        stderr: Optional[Any] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> int:
        """Parse argv and execute mxy work CLI returning POSIX exit code."""
        parser = cls.buildParser()
        args = parser.parse_args(argv)
        cli = cls(projects_root=args.projects_root, environ=environ)
        return cli.execute(args, stdout=stdout, stderr=stderr)
