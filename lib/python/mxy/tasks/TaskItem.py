"""Dataclass representing a parsed execution checklist item and its DAG schedule."""

import datetime
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class TaskItem:
    """Single task parsed from a project TODO markdown ledger."""

    task_id: str
    section: str
    done: bool
    raw_text: str
    short_title: str
    clean_desc: str
    after_ids: List[str] = field(default_factory=list)
    explicit_start: Optional[datetime.date] = None
    explicit_due: Optional[datetime.date] = None
    inferred_date: Optional[datetime.date] = None
    dur_days: int = 1
    is_gate: bool = False
    has_explicit_id: bool = False
    scheduled: bool = False
    calc_start: Optional[datetime.date] = None
    calc_end: Optional[datetime.date] = None
    slip_days: int = 0
    open_blockers: List[str] = field(default_factory=list)
    dependents: List[str] = field(default_factory=list)
