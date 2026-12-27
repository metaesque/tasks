"""Deep-Module OO granularity verifier and legacy monolith line-count ratchet."""

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier  # noqa: E402
from mxy.tasks.TestMethodAnchorVerifier import TestMethodAnchorVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class OoGranularityVerifier:
    """Enforces Deep-Module bounds, ratchets, and candidate hygiene."""

    DEFAULT_MAX_CLASS_LINES = 750
    DEFAULT_MAX_PUBLIC_METHODS = 16
    MAX_METHOD_LINES = 110
    DEFAULT_MAX_METHOD_LINES = MAX_METHOD_LINES
    MAX_STATEMENTS_PER_LINE = 16
    MAX_CODE_CHARS_PER_LINE = 800
    DEFAULT_MONOLITH_GROWTH_ALLOWANCE = 25
    MAX_PUBLIC_DOCSTRING_CHARS = 80
    _JS_PRIV_CALL_RE = re.compile(r"\b([A-Z][A-Za-z0-9_$]*)\s*(?:\.|\?\.)\s*(_[A-Za-z0-9$]+)\s*\(")

    LEGACY_MONOLITH_BASELINES: Dict[str, int] = dict(
        (tok.split(":")[0], int(tok.split(":")[1]))
        for tok in (
            "audio/ext/sidepanel.js:1759 audio/lib/javascript/mxy/audio/BatchAndRollupRunner.js:805 "
            "audio/lib/javascript/mxy/audio/SingleItemPipelineRunner.js:1096 "
            "audio/lib/python/mxy/audio/ConversationHtmlRenderer.py:2114 "
            "core/lib/javascript/mxy/core/chromex/GeminiPageRuntime.js:325 "
            "core/lib/javascript/mxy/core/chromex/GeminiPickerAndIdentity.js:255 "
            "core/lib/javascript/mxy/core/sprint/SprintPlanReducer.js:455 "
            "core/lib/python/mxy/core/web/BorgWebServer.py:850 "
            "chatx/ext/background.js:1340 "
            "chatx/ext/gemx_bootstrap.js:945 chatx/lib/javascript/mxy/chatx/GemxConfig.js:815 "
            "chatx/lib/javascript/mxy/chatx/GemxHudView.js:3090 "
            "chatx/lib/javascript/mxy/chatx/ProbeCardController.js:1100 "
            "chatx/lib/javascript/mxy/chatx/PromptAttachmentInjector.js:1097 "
            "chatx/lib/javascript/mxy/chatx/SprintController.js:3740 "
            "chatx/lib/javascript/mxy/chatx/SprintHudRenderer.js:1912 "
            "chatx/lib/javascript/mxy/chatx/TurnAndThoughtInspector.js:800 "
            "hcip/lib/python/mxy/hcip/CorpOrgChartGenerator.py:907 "
            "hcip/lib/python/mxy/hcip/CpaWorkbookCompiler.py:1230 "
            "hcip/lib/python/mxy/hcip/FamilyGuideBuilder.py:1225 "
            "hcip/lib/python/mxy/hcip/Site3dExplorerCompiler.py:1621 "
            "hcip/lib/python/mxy/hcip/SiteBlueprintRenderer.py:1130 "
            "hcip/lib/python/mxy/hcip/SiteCadCompiler.py:1605 "
            "hcip/lib/python/mxy/hcip/YoutubeTranscriptFetcher.py:1045 "
            "mail/lib/python/mxy/mail/CallWorkflowManager.py:753 "
            "mail/lib/python/mxy/mail/DraftAndSmtpDispatcher.py:1269 "
            "mail/lib/python/mxy/mail/RfqPackageCatalog.py:1126 mail/lib/python/mxy/mail/RfqStateStore.py:966 "
            "mail/lib/python/mxy/mail/RfqStatusHtmlRenderer.py:874 "
            "mail/lib/python/mxy/mail/RfqStatusReporter.py:1232 tasks/lib/python/mxy/tasks/CaptureParser.py:1240 "
            "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py:610 tasks/lib/python/mxy/tasks/ProbeRunner.py:1430 "
            "tasks/lib/python/mxy/tasks/QuarantineManager.py:1200 "
            "tasks/lib/python/mxy/tasks/SprintStateLedger.py:923 "
            "tasks/lib/python/mxy/tasks/SymbolPatchApplier.py:1130 tasks/lib/python/mxy/tasks/WorkspacePaths.py:763 "
            "tasks/lib/python/mxy/tasks/WorkspaceTreeScanner.py:765"
        ).split()
    )

    LEGACY_SUB750_BY_PREFIX: Dict[str, Tuple[str, ...]] = {
        "audio/ext": ("background.js", "content.js"),
        "audio/lib/javascript/mxy/audio": tuple(
            "AudioxBridgeClient.js AudioxConfig.js AudioxItemInspector.js AudioxProjectCatalog.js "
            "BatchCaptureParser.js ChunkMetadataParser.js GeminiDomRunner.js GeminiTurnCoordinator.js PromptBuilder.js".split()
        ),
        "audio/lib/python/mxy/audio": tuple(
            "AnalysisRollupBundler.py AudioChunkPlanner.py AudioRecordingCleaner.py AudioxBridgeHandler.py "
            "AudioxLayoutMigrator.py AudioxWorkspacePaths.py FfmpegChunkEngine.py MeetingMetaBundler.py "
            "SummaryRollupBundler.py SymlinkMaintainer.py".split()
        ),
        "core/lib/javascript/mxy/core": tuple(
            "chromex/FsHandleStore.js chromex/GeminiPageStateMonitor.js chromex/TabSidePanelRouter.js "
            "chromex/WorkerTimer.js markdown/MarkdownFenceCodec.js".split()
        ),
        "core/lib/python/mxy/core": tuple(
            "archive/CasArchiveStore.py archive/CasProvenanceEntry.py workspace/AtomicFileWriter.py "
            "workspace/BaseWorkspacePaths.py workspace/PromptLoader.py workspace/VendorSyncEngine.py".split()
        ),
        "chatx/ext": ("content.js",),
        "chatx/lib/javascript/mxy/chatx": tuple(
            "AttachCardController.js FailedTurnRecoveryTracker.js HodoBridgeClient.js KvCacheLedger.js "
            "ReadCardController.js SeedHudRenderer.js".split()
        ),
        "hays/lib/python/mxy/hays": ("Hays75WorkspacePaths.py",),
        "hcip/lib/python/mxy/hcip": tuple(
            "AtmbLocationScraper.py DeckHtmlCompiler.py DotGraphRenderer.py GanttChartRenderer.py "
            "HcipWorkspacePaths.py MarkdownChunkSplitter.py SiteDrcValidator.py SiteLegoWallBuilder.py SiteSimBridgeCompiler.py".split()
        ),
        "hcip/lib/javascript/mxy/hcip/sim": tuple(
            "SimBundleCompiler.js SimHtmlNormalizer.js SimKernelAuditor.js SimRuntimeLoader.js SimWorkspacePaths.js".split()
        ),
        "media/lib/python/mxy/media": tuple(
            "cli/CliDispatcher.py extract/BaseSiteExtractor.py extract/ExtractionResult.py "
            "extract/ExtractorRegistry.py extract/HtmlPageParser.py extract/HttpFetcher.py "
            "extract/LiteroticaExtractor.py extract/PornhubExtractor.py extract/RedtubeExtractor.py "
            "extract/StreamVariant.py extract/TubeHtmlExtractor.py extract/XhamsterExtractor.py "
            "extract/Xv" "ideosExtractor.py extract/YtDlpAdapter.py model/MediaDetail.py model/MediaEntity.py "
            "model/MediaGroup.py model/MediaLocation.py model/MediaRepository.py model/SubjectiveEntry.py "
            "query/QueryEngine.py server/AuthService.py server/CloudRunDeployer.py server/FarmDaemonServer.py "
            "server/FarmMediaCache.py server/FarmSigner.py server/MetamediaControlServer.py "
            "server/MetamediaStateEngine.py server/RuntimeProfile.py server/WebShellGenerator.py "
            "storage/CatalogSnapshotStore.py storage/LegacyJsonCodec.py storage/MetamediaPaths.py "
            "storage/MutationJournal.py storage/ObjectBlobBackend.py storage/UserOverlayStore.py".split()
        ),
        "qs/lib/python/mxy/qs": tuple(
            "Stream.py WorkspacePaths.py takeout/HtmlMarkdownConverter.py takeout/MyActivityCell.py "
            "takeout/MyActivityHtmlReader.py takeout/TakeoutAttachment.py takeout/gemini/Chat.py "
            "takeout/gemini/ChatDigestBundler.py takeout/gemini/GeminiActivityParser.py "
            "takeout/gemini/GeminiIntermediaryStore.py takeout/gemini/GeminiStream.py "
            "takeout/gemini/Prompt.py takeout/gemini/Response.py takeout/gemini/Turn.py".split()
        ),
        "mail/lib/python/mxy/mail": tuple(
            "AttachmentExtractor.py BounceAndMailParser.py ContactUpsertManager.py GmailHtmlRenderer.py "
            "ImapHeaderIndexer.py RfqCounterpartyInspector.py RfqProjectConfig.py RfqPromptCatalog.py "
            "RfqWorkspacePaths.py ThreadSummaryStore.py ThreadSyncEngine.py".split()
        ),
        "tasks/lib/python/mxy/tasks": tuple(
            "AddendumNumberer.py AtomicFileStager.py CodeValidator.py GcalSyncer.py GcloudProbeConfigurator.py "
            "InterfaceGenerator.py IssueBundleRecorder.py JsonPatchApplier.py LeaseRegistry.py LedgerApplier.py "
            "ProjectBundler.py SeatbeltTestRunner.py TaskItem.py TodoDagScheduler.py TodoDashboardRenderer.py "
            "TodoIcsWriter.py TracebackSliceExtractor.py WorkspaceSessionBroker.py".split()
        ),
    }

    def __init__(
        self,
        projects_root: Path,
        max_class_lines: int = DEFAULT_MAX_CLASS_LINES,
        max_public_methods: int = DEFAULT_MAX_PUBLIC_METHODS,
        max_method_lines: int = DEFAULT_MAX_METHOD_LINES,
        monolith_growth_allowance: int = DEFAULT_MONOLITH_GROWTH_ALLOWANCE,
        monolith_baselines: Optional[Mapping[str, int]] = None,
        extra_legacy_sub750_files: Optional[Iterable[str]] = None,
    ) -> None:
        """Configure OO bounds, workspace root, and monolith baselines."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self.max_class_lines = int(max_class_lines)
        self.max_public_methods = int(max_public_methods)
        self.max_method_lines = int(max_method_lines)
        self.monolith_growth_allowance = int(monolith_growth_allowance)
        self.monolith_baselines: Dict[str, int] = dict(self.LEGACY_MONOLITH_BASELINES)
        if monolith_baselines:
            self.monolith_baselines.update((str(k), int(v)) for k, v in monolith_baselines.items())
        self.legacy_sub750_files: Set[str] = {
            f"{pfx}/{leaf}" for pfx, leaves in self.LEGACY_SUB750_BY_PREFIX.items() for leaf in leaves
        }
        if extra_legacy_sub750_files:
            self.legacy_sub750_files.update(str(p) for p in extra_legacy_sub750_files)

    @staticmethod
    def _count_lines(source_text: str) -> int:
        """Count LF-normalized lines matching InterfaceGenerator."""
        norm = source_text.replace("\r\n", "\n").replace("\r", "\n")
        return 0 if not norm else (norm.count("\n") if norm.endswith("\n") else norm.count("\n") + 1)

    @staticmethod
    def _is_property_method(fn_node: ast.AST) -> bool:
        """Return True when a Python method carries @property or a setter."""
        if not isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return False
        return any(
            (isinstance(d, ast.Name) and d.id == "property")
            or (isinstance(d, ast.Attribute) and d.attr in ("setter", "deleter"))
            for d in fn_node.decorator_list
        )

    def is_synced_common_copy(self, rel_path: str) -> bool:
        """Return True if rel_path is a synced wmc copy in another project."""
        parts = Path(rel_path).parts
        return len(parts) >= 6 and parts[1] == "lib" and parts[3] == "mxy" and parts[4] != parts[0]

    @staticmethod
    def _make_violation(code: str, rel_path: str, line: int, message: str) -> Dict[str, Any]:
        """Construct a standardized OO granularity violation record."""
        return {"code": code, "rel_path": rel_path, "line": int(line), "message": message}

    def _inspect_py_method_density(
        self, rel_path: str, label: str, fn_node: ast.AST, source_lines: Sequence[str]
    ) -> List[Dict[str, Any]]:
        """Guard Python methods against statement packing and wide lines."""
        stmt_counts: Dict[int, int] = {}
        str_masks: Dict[int, List[Tuple[int, Optional[int]]]] = {}
        for sub in ast.walk(fn_node):
            if sub is fn_node:
                continue
            if isinstance(sub, ast.stmt) and hasattr(sub, "lineno"):
                stmt_counts[sub.lineno] = stmt_counts.get(sub.lineno, 0) + 1
            elif isinstance(sub, ast.Constant) and isinstance(sub.value, str) and hasattr(sub, "lineno"):
                s_ln, e_ln = int(sub.lineno), int(getattr(sub, "end_lineno", sub.lineno) or sub.lineno)
                s_col = int(getattr(sub, "col_offset", 0) or 0)
                e_col = getattr(sub, "end_col_offset", None)
                if s_ln == e_ln:
                    str_masks.setdefault(s_ln, []).append((s_col, int(e_col) if e_col is not None else None))
                else:
                    str_masks.setdefault(s_ln, []).append((s_col, None))
                    for mid_ln in range(s_ln + 1, e_ln):
                        str_masks.setdefault(mid_ln, []).append((0, None))
                    if e_col is not None:
                        str_masks.setdefault(e_ln, []).append((0, int(e_col)))

        m_end = int(getattr(fn_node, "end_lineno", fn_node.lineno) or fn_node.lineno)
        for ln in range(int(fn_node.lineno), min(m_end, len(source_lines)) + 1):
            cnt = stmt_counts.get(ln, 0)
            if cnt > self.MAX_STATEMENTS_PER_LINE:
                msg = f"{label} in {rel_path}:{ln} packs {cnt} statements on one line (max {self.MAX_STATEMENTS_PER_LINE})."
                return [self._make_violation("METHOD_DENSITY_EXCEEDED", rel_path, ln, msg)]
            raw_b = bytearray(source_lines[ln - 1].encode("utf-8"))
            for b_start, b_end in str_masks.get(ln, ()):
                for k in range(max(0, b_start), len(raw_b) if b_end is None else min(len(raw_b), b_end)):
                    raw_b[k] = 32
            compact_len = len("".join(raw_b.decode("utf-8", errors="ignore").split("#", 1)[0].split()))
            if compact_len > self.MAX_CODE_CHARS_PER_LINE:
                msg = f"{label} in {rel_path}:{ln} packs {compact_len} code chars on one line (max {self.MAX_CODE_CHARS_PER_LINE})."
                return [self._make_violation("METHOD_DENSITY_EXCEEDED", rel_path, ln, msg)]
        return []

    def _inspect_js_method_density(
        self, rel_path: str, label: str, sp: Any, tokens: Sequence[Any], start_idx: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Guard JS methods against single-line statement or char packing."""
        n_tok, idx = len(tokens), start_idx
        while idx < n_tok and tokens[idx].line < sp.start_line:
            idx += 1
        next_start = idx
        semi_counts: Dict[int, int] = {}
        after_semi_tok: Dict[int, bool] = {}
        code_chars: Dict[int, int] = {}
        while idx < n_tok and tokens[idx].line <= sp.end_line:
            tok, ln = tokens[idx], tokens[idx].line
            if tok.kind == "punct" and tok.value == ";" and tok.paren_depth == 0:
                semi_counts[ln] = semi_counts.get(ln, 0) + 1
                after_semi_tok[ln] = False
            elif ln in semi_counts and not (tok.kind == "punct" and tok.value == "}"):
                after_semi_tok[ln] = True
            if not (tok.kind == "lit" and tok.value in ("'", '"', "\x60", "/re/")):
                code_chars[ln] = code_chars.get(ln, 0) + max(0, tok.end - tok.start)
            idx += 1

        for ln in range(sp.start_line, sp.end_line + 1):
            eff_stmts = semi_counts.get(ln, 0) + (1 if after_semi_tok.get(ln) else 0)
            if eff_stmts > self.MAX_STATEMENTS_PER_LINE:
                msg = f"Symbol {label} in {rel_path}:{ln} packs {eff_stmts} statements on one line (max {self.MAX_STATEMENTS_PER_LINE})."
                return [self._make_violation("METHOD_DENSITY_EXCEEDED", rel_path, ln, msg)], next_start
            c_len = code_chars.get(ln, 0)
            if c_len > self.MAX_CODE_CHARS_PER_LINE:
                msg = f"Symbol {label} in {rel_path}:{ln} packs {c_len} code chars on one line (max {self.MAX_CODE_CHARS_PER_LINE})."
                return [self._make_violation("METHOD_DENSITY_EXCEEDED", rel_path, ln, msg)], next_start
        return [], next_start

    def _inspect_python_class(
        self, rel_path: str, node: ast.ClassDef, source_lines: Sequence[str] = ()
    ) -> List[Dict[str, Any]]:
        """Check class span, method line/density bounds, and method count."""
        violations: List[Dict[str, Any]] = []
        c_lines = int(getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
        if c_lines > self.max_class_lines:
            msg = f"Class {node.name} in {rel_path} spans {c_lines} lines (max {self.max_class_lines})."
            violations.append(self._make_violation("CLASS_LINE_CEILING_EXCEEDED", rel_path, node.lineno, msg))
        pub_methods = 0
        for item in node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            m_lines = int(getattr(item, "end_lineno", item.lineno) or item.lineno) - item.lineno + 1
            m_label = f"Method {node.name}.{item.name}"
            if m_lines > self.max_method_lines:
                msg = f"{m_label} in {rel_path} spans {m_lines} lines (max {self.max_method_lines})."
                violations.append(self._make_violation("METHOD_LINE_CEILING_EXCEEDED", rel_path, item.lineno, msg))
            if source_lines:
                violations.extend(self._inspect_py_method_density(rel_path, m_label, item, source_lines))
            if not item.name.startswith("_") and not self._is_property_method(item):
                pub_methods += 1
        if pub_methods > self.max_public_methods:
            msg = f"Class {node.name} in {rel_path} exposes {pub_methods} public methods (max {self.max_public_methods})."
            violations.append(self._make_violation("CLASS_METHOD_COUNT_EXCEEDED", rel_path, node.lineno, msg))
        return violations

    def inspect_python_file(self, rel_path: str, source_text: str) -> List[Dict[str, Any]]:
        """Check Deep-Module class, method, and density bounds on .py code."""
        violations: List[Dict[str, Any]] = []
        norm = source_text.replace("\r\n", "\n").replace("\r", "\n")
        n_lines = self._count_lines(norm)
        if n_lines > self.max_class_lines:
            violations.append(self._make_violation("FILE_LINE_CEILING_EXCEEDED", rel_path, 1, f"{rel_path} has {n_lines} lines (max {self.max_class_lines})."))
        try:
            tree = ast.parse(norm, filename=rel_path)
        except SyntaxError as exc:
            return [*violations, self._make_violation("SYNTAX_ERROR", rel_path, int(exc.lineno or 1), f"{rel_path}:{exc.lineno}: {exc.msg}")]

        source_lines = norm.split("\n")
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                violations.extend(self._inspect_python_class(rel_path, node, source_lines))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f_lines = int(getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
                f_label = f"Function {node.name}"
                if f_lines > self.max_method_lines:
                    msg = f"{f_label} in {rel_path} spans {f_lines} lines (max {self.max_method_lines})."
                    violations.append(self._make_violation("METHOD_LINE_CEILING_EXCEEDED", rel_path, node.lineno, msg))
                violations.extend(self._inspect_py_method_density(rel_path, f_label, node, source_lines))
        return violations

    def _inspect_js_spans(
        self, rel_path: str, norm: str, spans: Sequence[Any], js_tokens: Optional[Sequence[Any]] = None
    ) -> List[Dict[str, Any]]:
        """Evaluate indexed JS class and function spans against OO bounds."""
        violations: List[Dict[str, Any]] = []
        pub_counts: Dict[str, int] = {}
        class_lines_map: Dict[str, Tuple[int, int]] = {}
        tok_cursor = 0
        for sp in spans:
            span_lines = sp.end_line - sp.start_line + 1
            if sp.kind == "class":
                class_lines_map[sp.name] = (sp.start_line, span_lines)
                pub_counts.setdefault(sp.name, 0)
                if span_lines > self.max_class_lines:
                    msg = f"Class {sp.name} in {rel_path} spans {span_lines} lines (max {self.max_class_lines})."
                    violations.append(self._make_violation("CLASS_LINE_CEILING_EXCEEDED", rel_path, sp.start_line, msg))
            elif sp.kind in ("method", "function"):
                label = f"{sp.parent_class}.{sp.name}" if sp.parent_class else sp.name
                if span_lines > self.max_method_lines:
                    msg = f"Symbol {label} in {rel_path} spans {span_lines} lines (max {self.max_method_lines})."
                    violations.append(self._make_violation("METHOD_LINE_CEILING_EXCEEDED", rel_path, sp.start_line, msg))
                if js_tokens:
                    d_v, tok_cursor = self._inspect_js_method_density(rel_path, label, sp, js_tokens, tok_cursor)
                    violations.extend(d_v)
                if sp.kind == "method" and sp.parent_class and sp.name != "constructor" and not sp.name.startswith("_"):
                    raw_head = norm[sp.start_char : min(len(norm), sp.start_char + 120)].lstrip()
                    if not raw_head.startswith(("get ", "set ", "static get ", "static set ")):
                        pub_counts[sp.parent_class] = pub_counts.get(sp.parent_class, 0) + 1

        for cls_name, cnt in pub_counts.items():
            if cnt > self.max_public_methods:
                msg = f"Class {cls_name} in {rel_path} exposes {cnt} public methods (max {self.max_public_methods})."
                violations.append(self._make_violation("CLASS_METHOD_COUNT_EXCEEDED", rel_path, class_lines_map.get(cls_name, (1, 0))[0], msg))
        return violations

    def inspect_js_file(self, rel_path: str, source_text: str) -> List[Dict[str, Any]]:
        """Check Deep-Module class, method, and density bounds on .js code."""
        violations: List[Dict[str, Any]] = []
        norm = source_text.replace("\r\n", "\n").replace("\r", "\n")
        n_lines = self._count_lines(norm)
        if n_lines > self.max_class_lines:
            violations.append(self._make_violation("FILE_LINE_CEILING_EXCEEDED", rel_path, 1, f"{rel_path} has {n_lines} lines (max {self.max_class_lines})."))
        spans, idx_err = SymbolPatchApplier.index_symbols(norm, Path(rel_path).suffix.lower())
        if spans is not None and idx_err is None:
            js_tokens, lex_err = SymbolPatchApplier._lex_js_tokens(norm)
            violations.extend(self._inspect_js_spans(rel_path, norm, spans, js_tokens if lex_err is None else None))
        return violations

    def _evaluate_structural_bounds(self, rel_path: str, raw: str) -> List[Dict[str, Any]]:
        """Evaluate monolith ratchets, legacy 750L caps, or new-file OO bounds."""
        n_lines = self._count_lines(raw)
        if rel_path in self.monolith_baselines:
            base_lines = self.monolith_baselines[rel_path]
            ceiling = base_lines + self.monolith_growth_allowance
            if n_lines <= ceiling:
                return []
            msg = (
                f"Legacy monolith {rel_path} grew to {n_lines} lines (baseline {base_lines} + "
                f"{self.monolith_growth_allowance} = max {ceiling}; extract a single-mandate collaborator class instead)."
            )
            return [self._make_violation("MONOLITH_RATCHET_EXCEEDED", rel_path, 1, msg)]
        if rel_path in self.legacy_sub750_files:
            if n_lines <= self.max_class_lines:
                return []
            msg = f"Existing module {rel_path} crossed the {self.max_class_lines}-line monolith ceiling ({n_lines} lines)."
            return [self._make_violation("FILE_LINE_CEILING_EXCEEDED", rel_path, 1, msg)]
        sfx = Path(rel_path).suffix.lower()
        if sfx == ".py":
            return self.inspect_python_file(rel_path, raw)
        return self.inspect_js_file(rel_path, raw) if sfx in (".js", ".mjs", ".cjs") else []

    def verify_file(self, file_path: Path) -> List[Dict[str, Any]]:
        """Verify one .py or .js file against OO bounds or ratchets."""
        resolved = file_path.resolve()
        rel_path = resolved.relative_to(self.projects_root).as_posix()
        if resolved.name == "__init__.py" or resolved.name.startswith(".") or resolved.name.endswith("~"):
            return []
        if self.is_synced_common_copy(rel_path):
            return []
        return self._evaluate_structural_bounds(rel_path, resolved.read_text(encoding="utf-8", errors="replace"))

    def _check_docstring_hygiene(
        self, rel_path: str, label: str, line: int, doc_lines: Optional[Sequence[str]]
    ) -> List[Dict[str, Any]]:
        """Enforce a non-empty 1-line summary <= 80 chars on public symbols."""
        cleaned = [ln.strip() for ln in (doc_lines or ()) if ln and ln.strip()]
        if not cleaned:
            return [self._make_violation("PUBLIC_DOCSTRING_MISSING", rel_path, line, f"{label} in {rel_path}:{line} is missing a 1-line summary.")]
        if len(cleaned) > 1:
            msg = f"{label} in {rel_path}:{line} summary spans {len(cleaned)} lines (must be 1 line <= {self.MAX_PUBLIC_DOCSTRING_CHARS} chars)."
            return [self._make_violation("PUBLIC_DOCSTRING_MULTILINE", rel_path, line, msg)]
        if len(cleaned[0]) > self.MAX_PUBLIC_DOCSTRING_CHARS:
            msg = f"{label} in {rel_path}:{line} 1-line summary has {len(cleaned[0])} chars (max {self.MAX_PUBLIC_DOCSTRING_CHARS})."
            return [self._make_violation("PUBLIC_DOCSTRING_TOO_LONG", rel_path, line, msg)]
        return []

    def _diff_private_calls(
        self, rel_path: str, cand_calls: Sequence[Tuple[str, str, int]], base_calls: Sequence[Tuple[str, str, int]]
    ) -> List[Dict[str, Any]]:
        """Emit CROSS_FILE_PRIVATE_CALL violations only for newly added calls."""
        base_counts: Dict[Tuple[str, str], int] = {}
        for r, a, _ in base_calls:
            base_counts[(r, a)] = base_counts.get((r, a), 0) + 1
        seen: Dict[Tuple[str, str], int] = {}
        out: List[Dict[str, Any]] = []
        for recv, attr, ln in cand_calls:
            seen[(recv, attr)] = seen.get((recv, attr), 0) + 1
            if seen[(recv, attr)] > base_counts.get((recv, attr), 0):
                msg = f"Cross-file private call {recv}.{attr}(...) in {rel_path}:{ln} is forbidden; expose a public method instead."
                out.append(self._make_violation("CROSS_FILE_PRIVATE_CALL", rel_path, ln, msg))
        return out

    @staticmethod
    def _collect_py_private_calls(tree: ast.Module) -> List[Tuple[str, str, int]]:
        """Collect cross-file OtherClass._private call sites in Python."""
        local_classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
        wmc_aliases: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("mxy."):
                wmc_aliases.update(a.asname or a.name for a in node.names)
            elif isinstance(node, ast.Import):
                wmc_aliases.update(a.asname or a.name.split(".")[-1] for a in node.names if a.name.startswith("mxy."))
        calls: List[Tuple[str, str, int]] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            attr, val = node.func.attr, node.func.value
            recv = val.id if isinstance(val, ast.Name) else (val.attr if isinstance(val, ast.Attribute) else "")
            if attr.startswith("_") and not attr.startswith("__") and recv and recv not in ("self", "cls") and recv not in local_classes:
                if recv[0].isupper() or recv in wmc_aliases:
                    calls.append((recv, attr, int(getattr(node, "lineno", 1) or 1)))
        return calls

    def _inspect_py_candidate_deltas(
        self, rel_path: str, cand_norm: str, base_norm: Optional[str]
    ) -> List[Dict[str, Any]]:
        """Check <=80c public docstrings and cross-file _private calls in Python."""
        try:
            cand_tree = ast.parse(cand_norm, filename=rel_path)
        except SyntaxError:
            return []
        base_cls_docs: Dict[str, Optional[str]] = {}
        base_fn_src: Dict[str, str] = {}
        base_calls: List[Tuple[str, str, int]] = []
        if base_norm is not None:
            try:
                b_tree = ast.parse(base_norm, filename=rel_path)
                base_calls = self._collect_py_private_calls(b_tree)
                for bn in b_tree.body:
                    if isinstance(bn, ast.ClassDef):
                        base_cls_docs[bn.name] = ast.get_docstring(bn, clean=True)
                        for bm in bn.body:
                            if isinstance(bm, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                base_fn_src[f"{bn.name}.{bm.name}"] = ast.unparse(bm)
                    elif isinstance(bn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        base_fn_src[bn.name] = ast.unparse(bn)
            except SyntaxError:
                pass

        violations: List[Dict[str, Any]] = []
        for node in cand_tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                c_doc = ast.get_docstring(node, clean=True)
                if base_norm is None or node.name not in base_cls_docs or base_cls_docs[node.name] != c_doc:
                    violations.extend(self._check_docstring_hygiene(rel_path, f"Class {node.name}", node.lineno, (c_doc or "").splitlines()))
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not self._is_property_method(item) and not item.name.startswith("_"):
                        key = f"{node.name}.{item.name}"
                        if base_norm is None or base_fn_src.get(key) != ast.unparse(item):
                            violations.extend(self._check_docstring_hygiene(rel_path, f"Method {key}", item.lineno, (ast.get_docstring(item, clean=True) or "").splitlines()))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                if base_norm is None or base_fn_src.get(node.name) != ast.unparse(node):
                    violations.extend(self._check_docstring_hygiene(rel_path, f"Function {node.name}", node.lineno, (ast.get_docstring(node, clean=True) or "").splitlines()))
        violations.extend(self._diff_private_calls(rel_path, self._collect_py_private_calls(cand_tree), base_calls))
        return violations

    @staticmethod
    def _extract_js_symbol_jsdoc(norm_source: str, src_lines: Sequence[str], sp: Any) -> Tuple[List[str], str]:
        """Extract JSDoc summary lines attached to or above a JS SymbolSpan."""
        raw_slice = norm_source[sp.start_char : sp.end_char]
        stripped = raw_slice.lstrip()
        block_txt = stripped[: stripped.find("*/") + 2] if stripped.startswith("/**") and "*/" in stripped else ""
        if not block_txt:
            idx = sp.start_line - 2
            if 0 <= idx < len(src_lines) and src_lines[idx].strip().endswith("*/"):
                for s_idx in range(idx, -1, -1):
                    if src_lines[s_idx].strip().startswith("/**"):
                        block_txt = "\n".join(src_lines[s_idx : idx + 1]).strip()
                        break
                    if "/*" in src_lines[s_idx]:
                        break
        if not block_txt:
            return [], raw_slice
        inner = [ln.strip().lstrip("*").strip() for ln in block_txt[3:-2].splitlines()]
        return [ln for ln in inner if ln], f"{block_txt}\n{raw_slice}"

    @classmethod
    def _scan_js_private_calls(cls, source: str, local_classes: Set[str]) -> List[Tuple[str, str, int]]:
        """Mask JS strings and comments, then scan cross-file OtherClass._private calls."""
        buf, i, n = list(source), 0, len(source)
        while i < n:
            ch = source[i]
            if ch in ("'", '"', "\x60"):
                q = ch
                buf[i] = " "
                i += 1
                while i < n:
                    c2 = source[i]
                    if c2 != "\n":
                        buf[i] = " "
                    if c2 == "\\" and i + 1 < n:
                        if source[i + 1] != "\n":
                            buf[i + 1] = " "
                        i += 2
                        continue
                    i += 1
                    if c2 == q:
                        break
            elif ch == "/" and i + 1 < n and source[i + 1] == "/":
                while i < n and source[i] != "\n":
                    buf[i] = " "
                    i += 1
            elif ch == "/" and i + 1 < n and source[i + 1] == "*":
                end = source.find("*/", i + 2)
                stop = n if end == -1 else end + 2
                for k in range(i, stop):
                    if buf[k] != "\n":
                        buf[k] = " "
                i = stop
            else:
                i += 1
        masked = "".join(buf)
        calls: List[Tuple[str, str, int]] = []
        for m in cls._JS_PRIV_CALL_RE.finditer(masked):
            recv, attr = m.group(1), m.group(2)
            if recv not in local_classes and not attr.startswith("__"):
                calls.append((recv, attr, masked.count("\n", 0, m.start()) + 1))
        return calls

    def _inspect_js_candidate_deltas(
        self, rel_path: str, cand_norm: str, base_norm: Optional[str]
    ) -> List[Dict[str, Any]]:
        """Check <=80c public JSDoc and cross-file _private calls in JS."""
        sfx = Path(rel_path).suffix.lower()
        spans, err = SymbolPatchApplier.index_symbols(cand_norm, sfx)
        if spans is None or err is not None:
            return []
        src_lines = cand_norm.split("\n")
        base_cls_doc: Dict[str, Tuple[str, ...]] = {}
        base_sym_src: Dict[str, str] = {}
        base_calls: List[Tuple[str, str, int]] = []
        if base_norm is not None:
            b_spans, b_err = SymbolPatchApplier.index_symbols(base_norm, sfx)
            b_lines = base_norm.split("\n")
            b_cls = {bs.name for bs in (b_spans or ()) if b_err is None and bs.kind == "class"}
            base_calls = self._scan_js_private_calls(base_norm, b_cls)
            for bs in (b_spans or ()) if b_err is None else ():
                b_doc, b_full = self._extract_js_symbol_jsdoc(base_norm, b_lines, bs)
                if bs.kind == "class":
                    base_cls_doc[bs.name] = tuple(b_doc)
                elif bs.kind in ("method", "function"):
                    base_sym_src[f"{bs.parent_class}.{bs.name}" if bs.parent_class else bs.name] = " ".join(b_full.split())

        local_classes = {s.name for s in spans if s.kind == "class"}
        is_ext = "/ext/" in f"/{rel_path}"
        violations: List[Dict[str, Any]] = []
        for sp in spans:
            doc_lns, full_sig = self._extract_js_symbol_jsdoc(cand_norm, src_lines, sp)
            if sp.kind == "class" and not sp.name.startswith("_"):
                if base_norm is None or base_cls_doc.get(sp.name) != tuple(doc_lns):
                    violations.extend(self._check_docstring_hygiene(rel_path, f"Class {sp.name}", sp.start_line, doc_lns))
            elif sp.kind == "method" and sp.parent_class in local_classes and not sp.parent_class.startswith("_"):
                head = cand_norm[sp.start_char : min(len(cand_norm), sp.start_char + 120)].lstrip()
                if sp.name != "constructor" and not sp.name.startswith("_") and not head.startswith(("get ", "set ", "static get ", "static set ")):
                    key = f"{sp.parent_class}.{sp.name}"
                    if base_norm is None or base_sym_src.get(key) != " ".join(full_sig.split()):
                        violations.extend(self._check_docstring_hygiene(rel_path, f"Method {key}", sp.start_line, doc_lns))
            elif sp.kind == "function" and not sp.name.startswith("_"):
                raw_fn = cand_norm[sp.start_char : sp.end_char].lstrip()
                if not (is_ext and not raw_fn.startswith("export ") and "export " not in raw_fn[:160]):
                    if base_norm is None or base_sym_src.get(sp.name) != " ".join(full_sig.split()):
                        violations.extend(self._check_docstring_hygiene(rel_path, f"Function {sp.name}", sp.start_line, doc_lns))
        violations.extend(self._diff_private_calls(rel_path, self._scan_js_private_calls(cand_norm, local_classes), base_calls))
        return violations

    def inspect_candidate_deltas(
        self, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Verify candidate deltas for OO bounds, <=80c docs, and _private."""
        clean_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
        if not clean_rel or clean_rel.endswith(("__init__.py", "~")) or self.is_synced_common_copy(clean_rel):
            return []
        cand_norm = candidate_source.replace("\r\n", "\n").replace("\r", "\n")
        base_norm = baseline_source.replace("\r\n", "\n").replace("\r", "\n") if baseline_source is not None else None
        if TestMethodAnchorVerifier.is_test_file_path(clean_rel):
            return TestMethodAnchorVerifier.inspect_candidate_deltas(clean_rel, cand_norm, base_norm)
        violations = self._evaluate_structural_bounds(clean_rel, cand_norm)
        sfx = Path(clean_rel).suffix.lower()
        if sfx == ".py":
            violations.extend(self._inspect_py_candidate_deltas(clean_rel, cand_norm, base_norm))
        elif sfx in (".js", ".mjs", ".cjs"):
            violations.extend(self._inspect_js_candidate_deltas(clean_rel, cand_norm, base_norm))
        return violations

    def _collect_incremental_files(
        self, only_files: Sequence[Any], candidate_set: Set[str]
    ) -> List[Tuple[str, Path]]:
        """Resolve changed production .py/.js files under lib/ and ext/."""
        matched: List[Tuple[str, Path]] = []
        seen_rels: Set[str] = set()
        for raw_entry in only_files:
            for part in str(raw_entry or "").split(","):
                tok = part.strip()
                if not tok:
                    continue
                cand = Path(tok).resolve() if Path(tok).is_absolute() else (self.projects_root / tok.lstrip("./")).resolve()
                try:
                    rel = cand.relative_to(self.projects_root).as_posix()
                except ValueError:
                    continue
                segs = rel.split("/")
                if rel in seen_rels or not cand.is_file() or cand.is_symlink() or len(segs) < 3:
                    continue
                if (candidate_set and segs[0] not in candidate_set) or segs[1] not in ("lib", "ext"):
                    continue
                if "__pycache__" in segs or "node_modules" in segs or (segs[1] == "ext" and "archive" in segs):
                    continue
                if cand.suffix.lower() in (".py", ".js", ".mjs", ".cjs"):
                    seen_rels.add(rel)
                    matched.append((segs[0], cand))
        return matched

    def verify_projects(
        self,
        project_names: Optional[Sequence[str]] = None,
        all_projects: bool = False,
        only_files: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        """Scan lib/ and ext/ across projects or files for OO bounds."""
        candidates = (
            WorkspacePaths.discover_formal_projects(self.projects_root)
            if all_projects or not project_names
            else [str(p).strip() for p in project_names if str(p).strip()]
        )
        checked_files = 0
        violations: List[Dict[str, Any]] = []
        failed_projects: List[str] = []

        if only_files is not None and not all_projects:
            for proj, fp in self._collect_incremental_files(only_files, set(candidates)):
                checked_files += 1
                fv = self.verify_file(fp)
                if fv:
                    violations.extend(fv)
                    if proj not in failed_projects:
                        failed_projects.append(proj)
            return {"ok": not violations, "checked_files": checked_files, "projects": list(candidates), "failed_projects": failed_projects, "violations": violations}

        for proj in candidates:
            proj_root = self.projects_root / proj
            if not proj_root.is_dir():
                continue
            for sub in ("lib", "ext"):
                sub_dir = proj_root / sub
                if not sub_dir.is_dir():
                    continue
                for p in sorted(sub_dir.rglob("*")):
                    if not p.is_file() or p.is_symlink() or "__pycache__" in p.parts or "node_modules" in p.parts:
                        continue
                    if (sub == "ext" and "archive" in p.parts) or p.suffix.lower() not in (".py", ".js", ".mjs", ".cjs"):
                        continue
                    checked_files += 1
                    fv = self.verify_file(p)
                    if fv:
                        violations.extend(fv)
                        if proj not in failed_projects:
                            failed_projects.append(proj)

        return {"ok": not violations, "checked_files": checked_files, "projects": list(candidates), "failed_projects": failed_projects, "violations": violations}

    @classmethod
    def format_report(cls, result: Dict[str, Any]) -> str:
        """Render a human- and CI-readable summary of OO check results."""
        checked = int(result.get("checked_files") or 0)
        projs = ", ".join(result.get("projects") or []) or "none"
        if result.get("ok"):
            return f"[OK] OoGranularityVerifier passed across {checked} file(s) ({projs})."
        lines = [f"[FAIL] OoGranularityVerifier found {len(result.get('violations') or [])} violation(s):"]
        lines.extend(f"  - [{v['code']}] {v['rel_path']}:{v['line']} - {v['message']}" for v in (result.get("violations") or ()))
        return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for OoGranularityVerifier."""
    parser = argparse.ArgumentParser(description="Verify MetaClaw Deep-Module OO granularity.")
    parser.add_argument("--projects-root", default=None, help="Explicit PROJECTS_ROOT directory.")
    parser.add_argument("--all", action="store_true", help="Verify all formal projects.")
    parser.add_argument("--files", action="append", default=None, help="Comma-separated changed file paths.")
    parser.add_argument("projects", nargs="*", help="Optional target project names.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run OoGranularityVerifier CLI and return exit status."""
    args = build_parser().parse_args(argv)
    default_root = Path(__file__).resolve().parents[5]
    root = Path(args.projects_root).expanduser().resolve() if args.projects_root else default_root
    only_files = [it.strip() for grp in args.files for it in str(grp).split(",") if it.strip()] if args.files is not None else None
    res = OoGranularityVerifier(root).verify_projects(project_names=args.projects, all_projects=bool(args.all), only_files=only_files)
    print(OoGranularityVerifier.format_report(res), file=(sys.stdout if res["ok"] else sys.stderr))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
