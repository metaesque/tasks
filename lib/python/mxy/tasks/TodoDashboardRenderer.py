"""Offline inline-SVG dependency DAG, Gantt timeline, and HTML dashboard renderer."""

import datetime
import html
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from mxy.tasks.TaskItem import TaskItem


class TodoDashboardRenderer:
    """Renders interactive offline HTML/SVG execution dashboards from scheduled TaskItems."""

    @staticmethod
    def _trunc(text: str, max_len: int) -> str:
        return text if len(text) <= max_len else (text[: max_len - 1].rstrip() + "...")

    def task_palette(self, task: TaskItem) -> Dict[str, str]:
        """Return SVG fill, stroke, bar, text, and badge colors for a TaskItem state."""
        if task.done:
            return {
                "fill": "#dcfce7",
                "stroke": "#15803d",
                "bar": "#22c55e",
                "text": "#14532d",
                "badge_bg": "#15803d",
                "badge_fg": "#ffffff",
                "badge": "DONE",
                "dash": "",
            }
        if task.is_gate:
            return {
                "fill": "#fee2e2",
                "stroke": "#b91c1c",
                "bar": "#dc2626",
                "text": "#7f1d1d",
                "badge_bg": "#b91c1c",
                "badge_fg": "#ffffff",
                "badge": "HARD GATE",
                "dash": "",
            }
        if task.open_blockers:
            return {
                "fill": "#f8fafc",
                "stroke": "#64748b",
                "bar": "#94a3b8",
                "text": "#1e293b",
                "badge_bg": "#64748b",
                "badge_fg": "#ffffff",
                "badge": "BLOCKED",
                "dash": "5,3",
            }
        return {
            "fill": "#dbeafe",
            "stroke": "#1d4ed8",
            "bar": "#2563eb",
            "text": "#1e3a8a",
            "badge_bg": "#1d4ed8",
            "badge_fg": "#ffffff",
            "badge": "READY",
            "dash": "",
        }

    def build_svg_dag(self, tasks: List[TaskItem]) -> str:
        """Render the barycentric prerequisite dependency graph as an inline SVG string."""
        dag_tasks = [t for t in tasks if t.after_ids or t.dependents or t.has_explicit_id]
        if not dag_tasks:
            dag_tasks = tasks[:24]
        if not dag_tasks:
            return '<p style="color:#64748b;font-size:13px;">No tasks found in TODO markdown file.</p>'

        dag_map: Dict[str, TaskItem] = {t.task_id: t for t in dag_tasks}
        layers: Dict[str, int] = {}
        visiting: Set[str] = set()

        def get_layer(tid: str) -> int:
            if tid in layers:
                return layers[tid]
            if tid in visiting:
                return 0
            visiting.add(tid)
            item = dag_map[tid]
            parents = [p for p in item.after_ids if p in dag_map]
            lvl = (1 + max(get_layer(p) for p in parents)) if parents else 0
            visiting.remove(tid)
            layers[tid] = lvl
            return lvl

        for t in dag_tasks:
            get_layer(t.task_id)

        cols: Dict[int, List[TaskItem]] = {}
        for t in dag_tasks:
            cols.setdefault(layers[t.task_id], []).append(t)

        max_col = max(cols.keys())
        far_future = datetime.date(2099, 12, 31)
        cols[0].sort(key=lambda x: (x.calc_start or far_future, 0 if x.is_gate else 1, x.task_id))

        row_index_map: Dict[str, float] = {t.task_id: float(i) for i, t in enumerate(cols[0])}
        for c_idx in range(1, max_col + 1):
            col_items = cols.get(c_idx, [])

            def bary_key(item: TaskItem) -> Tuple[float, datetime.date, str]:
                p_indices = [row_index_map[p] for p in item.after_ids if p in row_index_map]
                avg_p = (sum(p_indices) / len(p_indices)) if p_indices else 999.0
                return (avg_p, item.calc_start or far_future, item.task_id)

            col_items.sort(key=bary_key)
            for i, item in enumerate(col_items):
                row_index_map[item.task_id] = float(i)

        card_w, card_h = 238, 66
        col_gap, row_gap = 84, 20
        pad_x, pad_y, header_h = 24, 20, 32

        num_cols = max_col + 1
        max_rows = max(len(v) for v in cols.values())
        svg_w = pad_x * 2 + num_cols * card_w + max(0, num_cols - 1) * col_gap
        body_h = max_rows * card_h + max(0, max_rows - 1) * row_gap
        svg_h = header_h + pad_y * 2 + max(90, body_h)

        coords: Dict[str, Tuple[float, float]] = {}
        for c_idx in range(num_cols):
            col_items = cols.get(c_idx, [])
            col_h = len(col_items) * card_h + max(0, len(col_items) - 1) * row_gap
            y_start = header_h + pad_y + (body_h - col_h) / 2.0
            x = pad_x + c_idx * (card_w + col_gap)
            for r_idx, item in enumerate(col_items):
                y = y_start + r_idx * (card_h + row_gap)
                coords[item.task_id] = (x, y)

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" '
            f'viewBox="0 0 {svg_w} {svg_h}" '
            'style="display:block;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;">',
            "<defs>",
            '  <marker id="arr-slate" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="8" markerHeight="6" orient="auto">',
            '    <path d="M 0 0 L 10 4 L 0 8 z" fill="#64748b"/>',
            "  </marker>",
            '  <marker id="arr-gate" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="8" markerHeight="6" orient="auto">',
            '    <path d="M 0 0 L 10 4 L 0 8 z" fill="#dc2626"/>',
            "  </marker>",
            '  <marker id="arr-done" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="8" markerHeight="6" orient="auto">',
            '    <path d="M 0 0 L 10 4 L 0 8 z" fill="#16a34a"/>',
            "  </marker>",
            "</defs>",
        ]

        for c_idx in range(num_cols):
            hx = pad_x + c_idx * (card_w + col_gap) + card_w / 2.0
            stage_lbl = "Initial / Unblocked" if c_idx == 0 else f"Stage {c_idx + 1} (After Stage {c_idx})"
            parts.append(
                f'<text x="{hx:.1f}" y="20" text-anchor="middle" font-size="11" font-weight="700" '
                f'fill="#64748b" letter-spacing="0.04em">{html.escape(stage_lbl.upper())}</text>'
            )

        for child in dag_tasks:
            cx, cy = coords[child.task_id]
            x2 = cx - 3.0
            y2 = cy + card_h / 2.0
            for pid in child.after_ids:
                if pid not in coords:
                    continue
                parent = dag_map[pid]
                px, py = coords[pid]
                x1 = px + card_w
                y1 = py + card_h / 2.0
                dx = max(40.0, (x2 - x1) * 0.5)
                if parent.done:
                    stroke_c, marker = "#16a34a", "url(#arr-done)"
                elif parent.is_gate:
                    stroke_c, marker = "#dc2626", "url(#arr-gate)"
                else:
                    stroke_c, marker = "#64748b", "url(#arr-slate)"
                parts.append(
                    f'<path class="dag-edge" data-from="{html.escape(pid)}" data-to="{html.escape(child.task_id)}" '
                    f'd="M {x1:.1f} {y1:.1f} C {x1 + dx:.1f} {y1:.1f}, {x2 - dx:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}" '
                    f'fill="none" stroke="{stroke_c}" stroke-width="1.8" marker-end="{marker}" opacity="0.82"/>'
                )

        for t in dag_tasks:
            x, y = coords[t.task_id]
            pal = self.task_palette(t)
            dash_attr = f' stroke-dasharray="{pal["dash"]}"' if pal["dash"] else ""
            stroke_w = "2.4" if (t.is_gate or (not t.done and not t.open_blockers)) else "1.5"

            if t.calc_start and t.calc_end:
                end_inc = t.calc_end - datetime.timedelta(days=1)
                date_lbl = (
                    t.calc_start.strftime("%b %d")
                    if t.calc_start == end_inc
                    else f"{t.calc_start.strftime('%b %d')} - {end_inc.strftime('%b %d')}"
                )
                date_lbl += f" ({t.dur_days}d)"
            else:
                date_lbl = "Unscheduled"

            slip_txt = f" | +{t.slip_days}d slip" if (t.slip_days > 0 and not t.done) else ""
            tip_lines = [f"[{t.task_id}] {t.clean_desc}", f"Window: {date_lbl}{slip_txt}"]
            if t.after_ids:
                tip_lines.append("After: " + ", ".join(t.after_ids))
            tooltip = "\n".join(tip_lines)

            badge_w = max(46, len(pal["badge"]) * 6 + 12)
            bx = x + card_w - badge_w - 8
            by = y + 7

            parts.append(f'<g class="dag-node" data-id="{html.escape(t.task_id)}" style="cursor:pointer;">')
            parts.append(f"  <title>{html.escape(tooltip)}</title>")
            parts.append(
                f'  <rect x="{x:.1f}" y="{y:.1f}" width="{card_w}" height="{card_h}" rx="8" '
                f'fill="{pal["fill"]}" stroke="{pal["stroke"]}" stroke-width="{stroke_w}"{dash_attr}/>'
            )
            parts.append(
                f'  <text x="{x + 10:.1f}" y="{y + 20:.1f}" font-size="12" font-weight="700" '
                f'font-family="ui-monospace,SFMono-Regular,Menlo,monospace" fill="{pal["text"]}">'
                f"{html.escape(t.task_id)}</text>"
            )
            parts.append(
                f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{badge_w}" height="16" rx="4" fill="{pal["badge_bg"]}"/>'
            )
            parts.append(
                f'  <text x="{bx + badge_w / 2.0:.1f}" y="{by + 11.5:.1f}" text-anchor="middle" '
                f'font-size="9.5" font-weight="700" fill="{pal["badge_fg"]}">{html.escape(pal["badge"])}</text>'
            )
            parts.append(
                f'  <text x="{x + 10:.1f}" y="{y + 39:.1f}" font-size="11.5" font-weight="600" fill="#0f172a">'
                f"{html.escape(self._trunc(t.short_title, 31))}</text>"
            )
            sub_color = "#b91c1c" if (t.slip_days > 0 and not t.done) else "#475569"
            parts.append(
                f'  <text x="{x + 10:.1f}" y="{y + 55:.1f}" font-size="10.5" fill="{sub_color}">'
                f"{html.escape(date_lbl + slip_txt)}</text>"
            )
            parts.append("</g>")

        parts.append("</svg>")
        return "\n".join(parts)

    def build_svg_gantt(
        self, tasks: List[TaskItem], today: Optional[datetime.date] = None
    ) -> str:
        """Render the critical-path Gantt timeline as an inline SVG string."""
        today = today or datetime.date.today()
        sched = [t for t in tasks if t.scheduled and t.calc_start and t.calc_end]
        if not sched:
            return '<p style="color:#64748b;font-size:13px;">No dated tasks scheduled yet.</p>'

        sched.sort(key=lambda x: (x.calc_start, 0 if x.is_gate else 1, x.task_id))

        min_d = min(t.calc_start for t in sched if t.calc_start) - datetime.timedelta(days=1)
        max_end = max(t.calc_end for t in sched if t.calc_end)
        for t in sched:
            if t.explicit_due and (t.explicit_due + datetime.timedelta(days=1)) > max_end:
                max_end = t.explicit_due + datetime.timedelta(days=1)
        max_d = max_end + datetime.timedelta(days=2)

        total_days = max(8, (max_d - min_d).days)
        if total_days <= 21:
            day_w = 48
        elif total_days <= 45:
            day_w = 30
        else:
            day_w = max(16, int(960 / total_days))

        label_w = 300
        header_h = 46
        row_h = 36
        svg_w = label_w + total_days * day_w + 90
        svg_h = header_h + len(sched) * row_h + 16

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" '
            f'viewBox="0 0 {svg_w} {svg_h}" '
            'style="display:block;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;">',
            "<defs>",
            '  <marker id="g-arr" viewBox="0 0 8 6" refX="7" refY="3" markerWidth="7" markerHeight="5" orient="auto">',
            '    <path d="M 0 0 L 8 3 L 0 6 z" fill="#94a3b8"/>',
            "  </marker>",
            "</defs>",
            f'<rect x="0" y="0" width="{svg_w}" height="{header_h}" fill="#f1f5f9"/>',
            '<text x="12" y="28" font-size="12" font-weight="700" fill="#334155">TASK (ID &amp; SUMMARY)</text>',
        ]

        for idx in range(len(sched)):
            ry = header_h + idx * row_h
            bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
            parts.append(f'<rect x="0" y="{ry}" width="{svg_w}" height="{row_h}" fill="{bg}"/>')

        for d_off in range(total_days):
            cur_d = min_d + datetime.timedelta(days=d_off)
            cx = label_w + d_off * day_w
            if cur_d.weekday() >= 5:
                parts.append(
                    f'<rect x="{cx}" y="{header_h}" width="{day_w}" height="{len(sched) * row_h}" '
                    'fill="#e2e8f0" opacity="0.35"/>'
                )
            parts.append(
                f'<line x1="{cx}" y1="0" x2="{cx}" y2="{header_h + len(sched) * row_h}" '
                'stroke="#e2e8f0" stroke-width="1"/>'
            )
            if day_w >= 28 or d_off % 2 == 0:
                parts.append(
                    f'<text x="{cx + day_w / 2.0:.1f}" y="19" text-anchor="middle" font-size="10.5" '
                    f'font-weight="600" fill="#334155">{cur_d.strftime("%b %d")}</text>'
                )
                parts.append(
                    f'<text x="{cx + day_w / 2.0:.1f}" y="34" text-anchor="middle" font-size="9.5" '
                    f'fill="#64748b">{cur_d.strftime("%a")}</text>'
                )

        bar_boxes: Dict[str, Tuple[float, float, float]] = {}
        for idx, t in enumerate(sched):
            assert t.calc_start is not None and t.calc_end is not None
            ry = header_h + idx * row_h
            parts.append(f'<line x1="0" y1="{ry}" x2="{svg_w}" y2="{ry}" stroke="#e2e8f0" stroke-width="1"/>')
            lbl_color = "#991b1b" if (t.is_gate and not t.done) else ("#166534" if t.done else "#0f172a")
            parts.append(
                f'<text x="12" y="{ry + 22}" font-size="11.5" font-weight="600" fill="{lbl_color}">'
                f'<tspan font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-weight="700">'
                f"{html.escape(t.task_id)}</tspan>  {html.escape(self._trunc(t.short_title, 28))}</text>"
            )

            start_off = (t.calc_start - min_d).days
            dur_span = max(1, (t.calc_end - t.calc_start).days)
            bx = label_w + start_off * day_w + 3
            bw = max(14, dur_span * day_w - 6)
            by_center = ry + row_h / 2.0
            bar_boxes[t.task_id] = (bx, bx + bw, by_center)

        parts.append(
            f'<line x1="{label_w}" y1="0" x2="{label_w}" y2="{header_h + len(sched) * row_h}" '
            'stroke="#cbd5e1" stroke-width="1.5"/>'
        )

        for t in sched:
            if t.task_id not in bar_boxes:
                continue
            cx1, _, cy = bar_boxes[t.task_id]
            for pid in t.after_ids:
                if pid not in bar_boxes:
                    continue
                _, px2, py = bar_boxes[pid]
                mid_x = px2 + 6
                parts.append(
                    f'<path d="M {px2:.1f} {py:.1f} L {mid_x:.1f} {py:.1f} '
                    f'L {mid_x:.1f} {cy:.1f} L {cx1 - 2:.1f} {cy:.1f}" '
                    'fill="none" stroke="#94a3b8" stroke-width="1.3" marker-end="url(#g-arr)"/>'
                )

        if min_d <= today < max_d:
            tx = label_w + (today - min_d).days * day_w + day_w * 0.5
            parts.append(
                f'<line x1="{tx:.1f}" y1="{header_h}" x2="{tx:.1f}" y2="{header_h + len(sched) * row_h}" '
                'stroke="#dc2626" stroke-width="1.8" stroke-dasharray="4,3"/>'
            )
            parts.append(
                f'<rect x="{tx - 22:.1f}" y="{header_h - 14}" width="44" height="14" rx="3" fill="#dc2626"/>'
            )
            parts.append(
                f'<text x="{tx:.1f}" y="{header_h - 4}" text-anchor="middle" '
                'font-size="9" font-weight="700" fill="#ffffff">TODAY</text>'
            )

        for idx, t in enumerate(sched):
            assert t.calc_start is not None and t.calc_end is not None
            ry = header_h + idx * row_h
            bx, bx2, _ = bar_boxes[t.task_id]
            bw = bx2 - bx
            pal = self.task_palette(t)
            end_inc = t.calc_end - datetime.timedelta(days=1)
            tip_lines = [
                f"[{t.task_id}] {t.clean_desc}",
                f"Start: {t.calc_start.isoformat()} | Finish: {end_inc.isoformat()} ({t.dur_days}d)",
            ]
            if t.after_ids:
                tip_lines.append("After: " + ", ".join(t.after_ids))
            if t.slip_days > 0 and t.explicit_due:
                tip_lines.append(f"Target Due: {t.explicit_due.isoformat()} (+{t.slip_days}d slip)")
            tip = "\n".join(tip_lines)

            parts.append("<g>")
            parts.append(f"  <title>{html.escape(tip)}</title>")
            parts.append(
                f'  <rect x="{bx:.1f}" y="{ry + 7}" width="{bw:.1f}" height="{row_h - 14}" rx="5" '
                f'fill="{pal["bar"]}" stroke="{pal["stroke"]}" stroke-width="1.2"/>'
            )
            if bw >= 54:
                parts.append(
                    f'  <text x="{bx + 8:.1f}" y="{ry + 22}" font-size="10.5" font-weight="700" fill="#ffffff">'
                    f"{html.escape(t.task_id)}</text>"
                )
            note_parts = [f"{t.dur_days}d"]
            if t.slip_days > 0 and not t.done and t.explicit_due:
                note_parts.append(f"+{t.slip_days}d past {t.explicit_due.strftime('%b %d')}")
            note_color = "#b91c1c" if (t.slip_days > 0 and not t.done) else "#475569"
            parts.append(
                f'  <text x="{bx2 + 7:.1f}" y="{ry + 22}" font-size="10.5" font-weight="600" fill="{note_color}">'
                f'{html.escape(" | ".join(note_parts))}</text>'
            )
            parts.append("</g>")

        parts.append("</svg>")
        return "\n".join(parts)

    def render_html_dashboard(
        self,
        tasks: List[TaskItem],
        source_md: Path,
        today: Optional[datetime.date] = None,
    ) -> str:
        """Build complete standalone HTML document containing KPIs, DAG, Gantt, and ledger."""
        total_open = sum(1 for t in tasks if not t.done)
        total_done = sum(1 for t in tasks if t.done)
        ready_now = sum(1 for t in tasks if not t.done and not t.open_blockers)
        blocked_cnt = sum(1 for t in tasks if not t.done and t.open_blockers)
        gates_open = sum(1 for t in tasks if not t.done and t.is_gate)
        slips = sum(1 for t in tasks if not t.done and t.slip_days > 0)

        dag_svg = self.build_svg_dag(tasks)
        gantt_svg = self.build_svg_gantt(tasks, today=today)

        rows_html: List[str] = []
        sorted_tasks = sorted(
            tasks,
            key=lambda t: (
                1 if t.done else 0,
                0 if (not t.open_blockers and not t.done) else 1,
                t.calc_start or datetime.date(2099, 12, 31),
                t.task_id,
            ),
        )
        for t in sorted_tasks:
            if t.done:
                status_key = "done"
                badge = '<span class="badge b-done">DONE</span>'
            elif t.is_gate:
                status_key = "gate" + (" ready" if not t.open_blockers else " blocked")
                badge = '<span class="badge b-gate">HARD GATE</span>'
            elif t.open_blockers:
                status_key = "blocked"
                badge = '<span class="badge b-blocked">BLOCKED</span>'
            else:
                status_key = "ready"
                badge = '<span class="badge b-ready">READY NOW</span>'

            slip_html = (
                f' <span class="badge b-gate">+{t.slip_days}d PAST DUE</span>'
                if t.slip_days > 0 and not t.done
                else ""
            )
            start_s = t.calc_start.isoformat() if t.calc_start else "-"
            end_inc = (t.calc_end - datetime.timedelta(days=1)).isoformat() if t.calc_end else "-"
            date_cell = start_s if start_s == end_inc else f"{start_s} to {end_inc}"
            after_cell = ", ".join(t.after_ids) if t.after_ids else "-"
            open_blk = f" (waiting on: {', '.join(t.open_blockers)})" if t.open_blockers and not t.done else ""

            rows_html.append(
                f'<tr id="row-{html.escape(t.task_id)}" data-status="{status_key}">'
                f"<td><code>{html.escape(t.task_id)}</code></td>"
                f"<td>{badge}{slip_html}</td>"
                f"<td>{html.escape(date_cell)}</td>"
                f"<td><code>{html.escape(after_cell)}</code>{html.escape(open_blk)}</td>"
                f"<td>{html.escape(t.section)}</td>"
                f"<td>{html.escape(t.clean_desc)}</td>"
                "</tr>"
            )

        if not rows_html:
            rows_html.append(
                '<tr><td colspan="6" style="color:#64748b;padding:18px;">'
                f"Zero checklist items (`- [ ] ...`) were found in {html.escape(source_md.name)}."
                "</td></tr>"
            )

        now_s = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>HCIP Execution DAG &amp; Gantt ({html.escape(source_md.name)})</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }}
  header {{ background: #0f2942; color: #fff; padding: 18px 28px; display: flex; justify-content: space-between; align-items: center; }}
  header h1 {{ margin: 0; font-size: 20px; }}
  header .meta {{ font-size: 12px; color: #cbd5e1; }}
  main {{ max-width: 1480px; margin: 20px auto; padding: 0 24px 48px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 16px; }}
  .kpi .num {{ font-size: 26px; font-weight: 700; }}
  .kpi .lbl {{ font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 18px 20px; margin-bottom: 20px; overflow-x: auto; }}
  .card h2 {{ margin: 0 0 6px 0; font-size: 16px; color: #0f2942; }}
  .card .hint {{ margin: 0 0 14px 0; font-size: 12px; color: #64748b; }}
  .controls {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; align-items: center; }}
  .controls button {{ border: 1px solid #cbd5e1; background: #f8fafc; padding: 6px 12px; border-radius: 6px; cursor: pointer; font-size: 13px; }}
  .controls button.active {{ background: #0f2942; color: #fff; border-color: #0f2942; }}
  .controls input {{ padding: 6px 10px; border: 1px solid #cbd5e1; border-radius: 6px; min-width: 240px; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 600; color: #334155; }}
  tr.row-flash td {{ background: #fef9c3; transition: background 0.8s ease; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 700; }}
  .b-ready {{ background: #dbeafe; color: #1e40af; }}
  .b-blocked {{ background: #e2e8f0; color: #475569; }}
  .b-gate {{ background: #fee2e2; color: #991b1b; }}
  .b-done {{ background: #dcfce7; color: #166534; }}
  .dag-dim {{ opacity: 0.2 !important; transition: opacity 0.15s ease; }}
  .dag-hi {{ stroke-width: 3px !important; opacity: 1.0 !important; }}
</style>
</head>
<body>
<header>
  <h1>HCIP Execution Sequence - Dependency DAG &amp; Gantt</h1>
  <div class="meta">Source: {html.escape(source_md.name)} | Updated: {now_s} | 100% Offline Inline SVG</div>
</header>
<main>
  <div class="kpis">
    <div class="kpi"><div class="num" style="color:#1d4ed8">{ready_now}</div><div class="lbl">Ready to Execute Now</div></div>
    <div class="kpi"><div class="num" style="color:#64748b">{blocked_cnt}</div><div class="lbl">Waiting on Prerequisites</div></div>
    <div class="kpi"><div class="num" style="color:#b91c1c">{gates_open}</div><div class="lbl">Open Hard Gates</div></div>
    <div class="kpi"><div class="num" style="color:#dc2626">{slips}</div><div class="lbl">Deadline Slips</div></div>
    <div class="kpi"><div class="num" style="color:#0f172a">{total_open}</div><div class="lbl">Total Open Tasks</div></div>
    <div class="kpi"><div class="num" style="color:#15803d">{total_done}</div><div class="lbl">Completed</div></div>
  </div>

  <div class="card">
    <h2>1. Prerequisite Dependency Graph ("This Before That")</h2>
    <p class="hint">Hover over any card to isolate its upstream prerequisites and downstream unlocked tasks; click a card to jump to its ledger row.</p>
    {dag_svg}
  </div>

  <div class="card">
    <h2>2. Scheduled Critical-Path Timeline (Gantt)</h2>
    <p class="hint">Blue = Ready Now | Red = Hard Gate | Slate = Waiting on Prerequisites | Green = Completed. Hover any bar for full details.</p>
    {gantt_svg}
  </div>

  <div class="card">
    <h2>3. Actionable Task Ledger</h2>
    <div class="controls">
      <button class="active" onclick="setFilter('all', this)">All ({len(tasks)})</button>
      <button onclick="setFilter('ready', this)">Ready Now ({ready_now})</button>
      <button onclick="setFilter('blocked', this)">Blocked ({blocked_cnt})</button>
      <button onclick="setFilter('gate', this)">Hard Gates ({gates_open})</button>
      <button onclick="setFilter('done', this)">Completed ({total_done})</button>
      <input id="q" type="search" placeholder="Filter by ID, section, or keyword..." oninput="applyFilter()">
    </div>
    <table id="todo-tbl">
      <thead>
        <tr><th style="width:95px">ID</th><th style="width:125px">State</th><th style="width:185px">Scheduled Window</th><th style="width:160px">Prerequisites</th><th style="width:200px">Section</th><th>Action Description</th></tr>
      </thead>
      <tbody>
        {"".join(rows_html)}
      </tbody>
    </table>
  </div>
</main>
<script>
  var currentFilter = 'all';
  function setFilter(f, btn) {{
    currentFilter = f;
    document.querySelectorAll('.controls button').forEach(function(b) {{ b.classList.remove('active'); }});
    btn.classList.add('active');
    applyFilter();
  }}
  function applyFilter() {{
    var q = document.getElementById('q').value.toLowerCase();
    document.querySelectorAll('#todo-tbl tbody tr').forEach(function(tr) {{
      var st = tr.getAttribute('data-status') || '';
      var matchSt = (currentFilter === 'all') || st.split(' ').indexOf(currentFilter) !== -1;
      var matchQ = !q || tr.innerText.toLowerCase().indexOf(q) !== -1;
      tr.style.display = (matchSt && matchQ) ? '' : 'none';
    }});
  }}

  var nodes = document.querySelectorAll('.dag-node');
  var edges = document.querySelectorAll('.dag-edge');
  nodes.forEach(function(node) {{
    node.addEventListener('mouseenter', function() {{
      var id = node.getAttribute('data-id');
      var connected = {{}};
      connected[id] = true;
      edges.forEach(function(e) {{
        var f = e.getAttribute('data-from');
        var t = e.getAttribute('data-to');
        if (f === id || t === id) {{
          connected[f] = true;
          connected[t] = true;
          e.classList.add('dag-hi');
        }} else {{
          e.classList.add('dag-dim');
        }}
      }});
      nodes.forEach(function(n) {{
        if (!connected[n.getAttribute('data-id')]) n.classList.add('dag-dim');
      }});
    }});
    node.addEventListener('mouseleave', function() {{
      nodes.forEach(function(n) {{ n.classList.remove('dag-dim'); }});
      edges.forEach(function(e) {{ e.classList.remove('dag-dim'); e.classList.remove('dag-hi'); }});
    }});
    node.addEventListener('click', function() {{
      var id = node.getAttribute('data-id');
      var row = document.getElementById('row-' + id);
      if (row) {{
        row.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
        row.classList.add('row-flash');
        setTimeout(function() {{ row.classList.remove('row-flash'); }}, 1600);
      }}
    }});
  }});
</script>
</body>
</html>
"""

    def write_html_dashboard(
        self,
        tasks: List[TaskItem],
        out_html: Path,
        source_md: Path,
        today: Optional[datetime.date] = None,
    ) -> None:
        """Write complete offline SVG/HTML dashboard atomically to out_html."""
        out_html.parent.mkdir(parents=True, exist_ok=True)
        doc = self.render_html_dashboard(tasks, source_md, today=today)
        tmp_p = out_html.with_suffix(".html.tmp")
        tmp_p.write_text(doc, encoding="utf-8")
        tmp_p.replace(out_html)
