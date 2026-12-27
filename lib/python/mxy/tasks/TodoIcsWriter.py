"""RFC 5545 iCalendar (.ics) feed generator for scheduled open TaskItems."""

import datetime
from pathlib import Path
from typing import List

from mxy.tasks.TaskItem import TaskItem


class TodoIcsWriter:
    """Serializes scheduled open TaskItems into an RFC 5545 VCALENDAR file."""

    DEFAULT_CALENDAR_SUMMARY = "HCIP Execution"
    CRLF = "\r\n"

    def __init__(self, calendar_summary: str = "") -> None:
        """Set calendar display name for X-WR-CALNAME."""
        self.calendar_summary = calendar_summary or self.DEFAULT_CALENDAR_SUMMARY

    @staticmethod
    def ics_escape(text: str) -> str:
        """Escape backslashes, semicolons, commas, and newlines per RFC 5545."""
        return (
            text.replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\n", "\\n")
        )

    def render_ics_calendar(self, tasks: List[TaskItem]) -> str:
        """Render scheduled open tasks into an RFC 5545 CRLF-delimited calendar string."""
        now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//HCIP//Execution Scheduler//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:{self.calendar_summary}",
        ]

        for t in tasks:
            if t.done or not t.scheduled or not t.calc_start or not t.calc_end:
                continue
            prefix = "[GATE] " if t.is_gate else ""
            summary = f"{prefix}[{t.task_id}] {t.short_title}"
            desc_parts = [t.clean_desc, f"Section: {t.section}"]
            if t.after_ids:
                desc_parts.append("Prerequisites: " + ", ".join(t.after_ids))
            if t.dependents:
                desc_parts.append("Unlocks: " + ", ".join(t.dependents))
            if t.slip_days > 0 and t.explicit_due:
                desc_parts.append(
                    f"WARNING: Slipped +{t.slip_days}d past target {t.explicit_due.isoformat()}"
                )

            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:hcip-todo-{t.task_id.lower()}@example.com",
                    f"DTSTAMP:{now_utc}",
                    f"DTSTART;VALUE=DATE:{t.calc_start.strftime('%Y%m%d')}",
                    f"DTEND;VALUE=DATE:{t.calc_end.strftime('%Y%m%d')}",
                    f"SUMMARY:{self.ics_escape(summary)}",
                    f"DESCRIPTION:{self.ics_escape(chr(10).join(desc_parts))}",
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    "DESCRIPTION:HCIP Action Item Due",
                    "TRIGGER:PT9H",
                    "END:VALARM",
                    "END:VEVENT",
                ]
            )

        lines.append("END:VCALENDAR")
        return self.CRLF.join(lines) + self.CRLF

    def write_ics_calendar(self, tasks: List[TaskItem], out_ics: Path) -> None:
        """Write RFC 5545 calendar feed atomically to out_ics."""
        out_ics.parent.mkdir(parents=True, exist_ok=True)
        payload = self.render_ics_calendar(tasks)
        tmp_p = out_ics.with_suffix(".ics.tmp")
        tmp_p.write_bytes(payload.encode("utf-8"))
        tmp_p.replace(out_ics)
