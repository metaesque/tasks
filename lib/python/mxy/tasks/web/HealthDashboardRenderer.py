"""Zero-CDN port-7707 Borg health matrix HTML dashboard renderer."""

from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from .HealthMatrixAssets import HealthMatrixAssets


class HealthDashboardRenderer:
    """Renders workspace unit-test grid and MetaMedia canary health matrix."""

    DEFAULT_TITLE = "MetaClaw Workspace Health Matrix"

    @classmethod
    def _badge(cls, label: str, tone: str) -> str:
        """Render a color-coded status badge span."""
        safe_tone = tone if tone in ("green", "amber", "red", "muted") else "muted"
        return HealthMatrixAssets.wrapTag(
            "span",
            HealthMatrixAssets.escape(label),
            {"class": f"badge {safe_tone}"},
        )

    @classmethod
    def _repairButtons(cls, kind: str, target: str, prompt: str) -> str:
        """Render 1-click Copy and Stage repair-prompt buttons."""
        copy_btn = HealthMatrixAssets.wrapTag(
            "button",
            "Copy Repair",
            {
                "type": "button",
                "class": "btn",
                "data-act": "copy",
                "data-kind": kind,
                "data-target": target,
                "data-prompt": prompt,
            },
        )
        stage_btn = HealthMatrixAssets.wrapTag(
            "button",
            "Stage",
            {
                "type": "button",
                "class": "btn pri",
                "data-act": "stage",
                "data-kind": kind,
                "data-target": target,
                "data-prompt": prompt,
            },
        )
        return HealthMatrixAssets.wrapTag("div", copy_btn + stage_btn, {"class": "acts"})

    @staticmethod
    def _formatOnset(onset: Optional[Mapping[str, Any]]) -> str:
        """Format onset timestamp, commit SHA, and streak for degraded items."""
        if not isinstance(onset, Mapping) or not onset.get("first_failing_at"):
            return "-"
        ts = str(onset.get("first_failing_at") or "-")
        sha = str(onset.get("first_failing_sha") or "unknown")[:12]
        streak = int(onset.get("failing_streak") or 1)
        return f"{ts} ({sha}, x{streak})"

    @classmethod
    def renderKpiBar(cls, summary: Mapping[str, Any]) -> str:
        """Render top-level workspace and MetaMedia canary KPI cards."""
        kpis = summary.get("kpis") or {}
        cards = [
            (
                "Workspace Suites",
                f"{int(kpis.get('projects_passing', 0))}/{int(kpis.get('project_count', 0))} PASS",
            ),
            (
                "Suites Failing",
                str(int(kpis.get("projects_failing", 0))),
            ),
            (
                "Canaries Healthy",
                f"{int(kpis.get('domains_healthy', 0))}/{int(kpis.get('domain_count', 0))}",
            ),
            (
                "1/3 Upstream Removed",
                str(int(kpis.get("domains_upstream_removed", 0))),
            ),
            (
                "Parser Broken (>=2/3)",
                str(int(kpis.get("domains_parser_broken", 0))),
            ),
            (
                "7-Day Runs",
                str(int(kpis.get("history_records", 0))),
            ),
        ]
        items_html: List[str] = []
        for label, val in cards:
            lbl_el = HealthMatrixAssets.wrapTag(
                "div", HealthMatrixAssets.escape(label), {"class": "lbl"}
            )
            val_el = HealthMatrixAssets.wrapTag(
                "div", HealthMatrixAssets.escape(val), {"class": "val"}
            )
            items_html.append(
                HealthMatrixAssets.wrapTag("div", lbl_el + val_el, {"class": "kpi"})
            )
        return HealthMatrixAssets.wrapTag("div", "".join(items_html), {"class": "kpis"})

    @classmethod
    def renderProjectGrid(cls, projects: Sequence[Mapping[str, Any]]) -> str:
        """Render the formal workspace unit-test tile grid with sparklines."""
        tiles: List[str] = []
        for item in projects:
            name = str(item.get("project") or "unknown")
            status = str(item.get("status") or "UNRUN").upper()
            tone = str(item.get("tone") or "muted")
            tests = int(item.get("test_count") or 0)
            dur = float(item.get("duration_sec") or 0.0)
            onset_txt = cls._formatOnset(item.get("onset"))
            spark = HealthMatrixAssets.renderSparklineSvg(item.get("sparkline") or ())
            hdr = HealthMatrixAssets.wrapTag(
                "div",
                HealthMatrixAssets.wrapTag("strong", HealthMatrixAssets.escape(name))
                + cls._badge(status, tone),
                {"class": "row-hd"},
            )
            meta = HealthMatrixAssets.wrapTag(
                "div",
                HealthMatrixAssets.escape(f"{tests} tests | {dur:.2f}s"),
                {"class": "meta"},
            )
            onset_el = HealthMatrixAssets.wrapTag(
                "div",
                HealthMatrixAssets.escape(f"Onset: {onset_txt}"),
                {"class": "meta"},
            )
            actions = (
                cls._repairButtons("project", name, str(item.get("repair_prompt") or ""))
                if tone in ("red", "amber")
                else ""
            )
            tiles.append(
                HealthMatrixAssets.wrapTag(
                    "div",
                    hdr + meta + spark + onset_el + actions,
                    {"class": f"tile {tone}"},
                )
            )
        return HealthMatrixAssets.wrapTag("div", "".join(tiles), {"class": "grid"})

    @classmethod
    def renderCanaryMatrix(cls, canaries: Sequence[Mapping[str, Any]]) -> str:
        """Render the MetaMedia extractor canary table with onset and actions."""
        headers = [
            "Domain",
            "Extractor",
            "Verdict",
            "Pass",
            "7d Trend",
            "First Failing Onset",
            "Repair Action",
        ]
        th_cells = "".join(
            HealthMatrixAssets.wrapTag("th", HealthMatrixAssets.escape(h))
            for h in headers
        )
        thead = HealthMatrixAssets.wrapTag(
            "thead", HealthMatrixAssets.wrapTag("tr", th_cells)
        )

        rows_html: List[str] = []
        for item in canaries:
            dom = str(item.get("domain") or "-")
            ext = str(item.get("extractor_class") or item.get("extractor") or "-")
            verdict = str(item.get("verdict") or "UNRUN").upper()
            tone = str(item.get("tone") or "muted")
            passed = int(item.get("passed") or 0)
            total = int(item.get("total") or 0)
            pass_txt = f"{passed}/{total}" if total > 0 else "-"
            spark = HealthMatrixAssets.renderSparklineSvg(item.get("sparkline") or ())
            onset_txt = cls._formatOnset(item.get("onset"))
            act_html = (
                cls._repairButtons("canary", dom, str(item.get("repair_prompt") or ""))
                if tone in ("amber", "red")
                else HealthMatrixAssets.wrapTag("span", "-", {"class": "meta"})
            )
            tds = "".join(
                [
                    HealthMatrixAssets.wrapTag("td", HealthMatrixAssets.escape(dom)),
                    HealthMatrixAssets.wrapTag("td", HealthMatrixAssets.escape(ext)),
                    HealthMatrixAssets.wrapTag("td", cls._badge(verdict, tone)),
                    HealthMatrixAssets.wrapTag("td", HealthMatrixAssets.escape(pass_txt)),
                    HealthMatrixAssets.wrapTag("td", spark),
                    HealthMatrixAssets.wrapTag("td", HealthMatrixAssets.escape(onset_txt)),
                    HealthMatrixAssets.wrapTag("td", act_html),
                ]
            )
            rows_html.append(HealthMatrixAssets.wrapTag("tr", tds))
        tbody = HealthMatrixAssets.wrapTag("tbody", "".join(rows_html))
        return HealthMatrixAssets.wrapTag("table", thead + tbody)

    @classmethod
    def renderHtml(
        cls,
        summary: Mapping[str, Any],
        title: str = DEFAULT_TITLE,
        actionz_path: str = "/actionz",
    ) -> str:
        """Render full standalone zero-CDN HTML5 dashboard for port 7707."""
        last_at = str(summary.get("last_recorded_at") or "never")
        last_sha = str(summary.get("last_commit_sha") or "-")
        days = int(summary.get("days") or 7)
        sweep_btn = HealthMatrixAssets.wrapTag(
            "button",
            "Run Health Sweep",
            {"type": "button", "class": "btn pri", "data-act": "sweep"},
        )
        top_left = HealthMatrixAssets.wrapTag(
            "div",
            HealthMatrixAssets.wrapTag("h1", HealthMatrixAssets.escape(title))
            + HealthMatrixAssets.wrapTag(
                "div",
                HealthMatrixAssets.escape(
                    f"Window: {days}d | Last run: {last_at} | Commit: {last_sha}"
                ),
                {"class": "meta"},
            ),
        )
        top_bar = HealthMatrixAssets.wrapTag("div", top_left + sweep_btn, {"class": "top"})

        projects = list(summary.get("projects") or ())
        canaries = list(summary.get("canaries") or ())
        proj_hdr = HealthMatrixAssets.wrapTag(
            "h2",
            HealthMatrixAssets.escape(f"Workspace Unit-Test Suites ({len(projects)})"),
            {"class": "sec-title"},
        )
        can_hdr = HealthMatrixAssets.wrapTag(
            "h2",
            HealthMatrixAssets.escape(f"MetaMedia Extractor Canaries ({len(canaries)})"),
            {"class": "sec-title"},
        )
        wrap_body = (
            top_bar
            + cls.renderKpiBar(summary)
            + proj_hdr
            + cls.renderProjectGrid(projects)
            + can_hdr
            + cls.renderCanaryMatrix(canaries)
        )
        wrapped = HealthMatrixAssets.wrapTag("div", wrap_body, {"class": "wrap"})
        return HealthMatrixAssets.renderDocument(
            title=title, body_html=wrapped, actionz_path=actionz_path
        )

    @classmethod
    def buildHtmlResponse(
        cls,
        summary: Mapping[str, Any],
        head_only: bool = False,
        cors_headers: Optional[Mapping[str, str]] = None,
        title: str = DEFAULT_TITLE,
        actionz_path: str = "/actionz",
    ) -> Tuple[int, Dict[str, str], Iterator[bytes]]:
        """Encode rendered dashboard HTML into an HTTP 200 GET/HEAD tuple."""
        raw = cls.renderHtml(
            summary=summary, title=title, actionz_path=actionz_path
        ).encode("utf-8")
        headers: Dict[str, str] = {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Length": str(len(raw)),
            "Cache-Control": "no-store",
        }
        if cors_headers:
            headers.update(cors_headers)
        body_iter: Iterator[bytes] = iter(()) if head_only else iter((raw,))
        return 200, headers, body_iter
