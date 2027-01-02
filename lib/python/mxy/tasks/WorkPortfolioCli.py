"""Zero-CWD CLI orchestrator for work backlog splitting, indexing, and waves."""

"""Zero-CWD CLI orchestrator for work backlog splitting, indexing, and waves."""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .WorkBacklogSplitter import WorkBacklogSplitter
from .WorkCardCatalog import WorkCardCatalog
from .WorkCardLauncher import WorkCardLauncher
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
        from .WorkExecShell import WorkExecShell
        from .WorkspaceMultiRepoCommitter import WorkspaceMultiRepoCommitter

        parser = argparse.ArgumentParser(
            prog="mxy work",
            description=(
                "Split WORK_BACKLOG.md into active work cards, inspect or add "
                "cards, reconcile completed cards, compile WORK_INDEX.md, "
                "solve waves, launch cards, run exec shell, and commit repos."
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
        cls._registerShowParser(sub)
        cls._registerAddParser(sub)
        cls._registerLaunchParser(sub)
        WorkExecShell.registerParser(sub)
        WorkspaceMultiRepoCommitter.registerParser(sub)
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
            "--work-dir", default=None, help="Explicit work directory override."
        )
        p_next.add_argument(
            "--projects",
            "--project",
            dest="projects",
            action="append",
            default=[],
            help="Prioritize ready cards for project(s), then backfill slots.",
        )
        p_next.add_argument(
            "--exclude-projects",
            "--exclude-project",
            dest="exclude_projects",
            action="append",
            default=[],
            help="Project slug(s) to exclude (repeatable or comma-separated).",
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

    @classmethod
    def _registerShowParser(cls, sub: Any) -> None:
        """Register the show subcommand for full work-card inspection."""
        p_show = sub.add_parser(
            "show",
            help="Inspect full metadata, lock scopes, blockers, and body prose.",
        )
        p_show.add_argument("work_id", help="Work card identifier to inspect.")
        p_show.add_argument(
            "--work-dir",
            default=None,
            help="Explicit work directory override.",
        )
        p_show.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )

    @classmethod
    def _registerAddParser(cls, sub: Any) -> None:
        """Register the add subcommand for validated active work-card creation."""
        p_add = sub.add_parser(
            "add",
            help="Create a validated active work card and recompile WORK_INDEX.md.",
        )
        p_add.add_argument("work_id", help="Work card identifier to create.")
        p_add.add_argument(
            "title", nargs="?", default=None, help="Concise work card title."
        )
        p_add.add_argument(
            "--title", dest="title_opt", default=None, help="Title override."
        )
        p_add.add_argument(
            "--project", "--projects", dest="projects", action="append",
            default=[], help="Target project slug(s) (repeatable or CSV).",
        )
        p_add.add_argument(
            "--priority", default="P2", help="Priority label P0..P4 (default P2)."
        )
        p_add.add_argument(
            "--modality", default="sprint", help="Execution modality."
        )
        p_add.add_argument(
            "--status", default="ready", help="Initial card status."
        )
        p_add.add_argument(
            "--after", action="append", default=[], help="Prerequisite work ID(s)."
        )
        p_add.add_argument(
            "--goal", default="", help="Optional one-line Goal bullet."
        )
        p_add.add_argument(
            "--body", default="", help="Optional explicit Markdown body text."
        )
        p_add.add_argument(
            "--overwrite", action="store_true", help="Overwrite existing card."
        )
        p_add.add_argument(
            "--no-index", action="store_true", help="Skip WORK_INDEX.md build."
        )
        p_add.add_argument(
            "--work-dir", default=None, help="Explicit work directory override."
        )
        p_add.add_argument(
            "--json", action="store_true", help="Emit JSON output."
        )

    @classmethod
    def _registerLaunchParser(cls, sub: Any) -> None:
        """Register the launch subcommand for multi-lane work-card dispatch."""
        p_launch = sub.add_parser(
            "launch",
            help="Launch a work card via sprint, agy, or local_farm.",
        )
        p_launch.add_argument("work_id", help="Work card identifier to launch.")
        p_launch.add_argument(
            "--via",
            choices=WorkCardLauncher.VALID_LANES,
            default="sprint",
            help="Execution lane: sprint, agy, or local_farm (default sprint).",
        )
        p_launch.add_argument(
            "--same-window",
            "--tab",
            dest="same_window",
            action="store_true",
            help="Open sprint chat in a same-window tab instead of right window.",
        )
        p_launch.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview MVIP pack or harness command without dispatching.",
        )
        p_launch.add_argument(
            "--bridge-url",
            default=WorkCardLauncher.DEFAULT_BRIDGE_URL,
            help="Companion bridge base URL (default http://127.0.0.1:8766).",
        )
        p_launch.add_argument(
            "--work-dir",
            default=None,
            help="Explicit work directory override.",
        )
        p_launch.add_argument(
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
            modality = str(card.get("modality") or "sprint").strip() or "sprint"
            rel_path = str(card.get("rel_path") or "").strip()
            path_part = f" path={rel_path}" if rel_path else ""
            lines.append(
                f"  {idx}. {card.get('id')} [{card.get('priority')}] "
                f"[{modality}] locks={locks}{path_part} | {card.get('title')}"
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

    @classmethod
    def formatShowReport(cls, detail: Mapping[str, Any]) -> str:
        """Format full card inspection report without backticks."""
        return WorkCardCatalog.formatShowReport(detail)

    @classmethod
    def formatAddReport(cls, result: Mapping[str, Any]) -> str:
        """Format concise ASCII receipt for a newly created work card."""
        return WorkCardCatalog.formatAddReport(result)

    @classmethod
    def formatLaunchReport(cls, result: Mapping[str, Any]) -> str:
        """Format concise ASCII receipt or dry-run preview for card launch."""
        return WorkCardLauncher.formatLaunchReport(result)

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
            if args.subcommand == "show":
                return self._runShow(args, out)
            if args.subcommand == "add":
                return self._runAdd(args, out)
            if args.subcommand == "launch":
                return self._runLaunch(args, out)
            if args.subcommand in ("shell", "sh"):
                return self._runShell(args, out, err)
            if args.subcommand == "commit":
                return self._runCommit(args, out)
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
        incl_projs = self._parseExcludeIds(getattr(args, "projects", ()))
        excl_projs = self._parseExcludeIds(
            getattr(args, "exclude_projects", ())
        )
        res = compiler.selectNextWave(
            slots=int(args.slots),
            work_dir=args.work_dir,
            exclude_ids=excludes,
            include_projects=incl_projs,
            exclude_projects=excl_projs,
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

    def _runShow(self, args: argparse.Namespace, out: Any) -> int:
        """Execute show subcommand for a single work card."""
        catalog = WorkCardCatalog(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        res = catalog.showCard(args.work_id, work_dir=args.work_dir)
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatShowReport(res), file=out)
        return 0

    def _runAdd(self, args: argparse.Namespace, out: Any) -> int:
        """Execute add subcommand to mint a validated active work card."""
        title = args.title_opt if args.title_opt is not None else args.title
        if not str(title or "").strip():
            raise ValueError("title is required (positional or --title)")
        catalog = WorkCardCatalog(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        res = catalog.addCard(
            args.work_id,
            str(title),
            target_projects=self._parseExcludeIds(args.projects),
            priority=args.priority,
            modality=args.modality,
            status=args.status,
            after=self._parseExcludeIds(args.after),
            body=args.body,
            goal=args.goal,
            overwrite=bool(args.overwrite),
            work_dir=args.work_dir,
            recompile_index=not bool(args.no_index),
        )
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatAddReport(res), file=out)
        return 0

    def _runLaunch(self, args: argparse.Namespace, out: Any) -> int:
        """Execute launch subcommand across sprint, agy, or local_farm."""
        launcher = WorkCardLauncher(
            projects_root=self.projects_root,
            work_dir=args.work_dir,
            environ=self._environ,
        )
        res = launcher.launch(
            args.work_id,
            via=args.via,
            dry_run=bool(args.dry_run),
            same_window=bool(getattr(args, "same_window", False)),
            bridge_url=args.bridge_url,
            work_dir=args.work_dir,
        )
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(self.formatLaunchReport(res), file=out)
        return 0 if res.get("ok") else 1

    def _runShell(
        self, args: argparse.Namespace, out: Any, err: Any
    ) -> int:
        """Execute shell or sh interactive /exec-queue bridge REPL."""
        from .WorkExecShell import WorkExecShell

        shell = WorkExecShell(
            projects_root=self.projects_root,
            bridge_url=args.bridge_url,
            local_mode=bool(args.local),
        )
        return shell.runShell(
            stdout=out,
            stderr=err,
            once=bool(args.once),
            include_terminal=bool(args.include_terminal),
            as_json=bool(args.json),
        )

    def _runCommit(self, args: argparse.Namespace, out: Any) -> int:
        """Execute hygiene-gated topological multi-repo commit."""
        from .WorkspaceMultiRepoCommitter import WorkspaceMultiRepoCommitter

        committer = WorkspaceMultiRepoCommitter(
            projects_root=self.projects_root
        )
        res = committer.commitAll(
            message=args.message,
            projects=args.projects,
            dry_run=bool(args.dry_run),
            push=bool(args.push),
        )
        if args.json:
            print(json.dumps(res, indent=2), file=out)
        else:
            print(committer.formatCommitReport(res), file=out)
        return 0 if res.get("ok") else 1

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
