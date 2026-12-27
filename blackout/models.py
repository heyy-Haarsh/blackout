"""Typed contracts shared by every part of Blackout."""
from __future__ import annotations
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class Profile(str, Enum):
    KEYBOARD = "keyboard"  # hears only what receives focus or is announced live
    READER = "reader"      # can also read the page item by item and activate an item


class Step(BaseModel):
    """One thing the task needs. `selector` is for the control run ONLY."""
    do: Literal["activate", "type", "hear"]
    label: str
    value: str = ""
    selector: str = ""


class Task(BaseModel):
    id: str
    url: str
    goal: str
    steps: list[Step]
    external: bool = False     # a real website: read-only, and stops at logins and CAPTCHAs
    success_js: str = "true"   # deterministic check evaluated in the page
    max_steps: int = Field(60, ge=1, le=120)


class Observation(BaseModel):
    """Everything the decision maker may know. Never add selectors, HTML or images."""
    model_config = ConfigDict(extra="forbid")
    page_title: str = ""
    role: str = ""
    name: str = ""
    value: str = ""
    states: dict[str, str] = Field(default_factory=dict)
    live: list[str] = Field(default_factory=list)

    def speech(self) -> str:
        if not self.role:
            main = "nothing focused"
        elif not self.name:
            main = f"{self.role}, no name"
        else:
            main = f"{self.name}, {self.role}"
        extra = [f"{k} {v}" for k, v in self.states.items()]
        if self.role in ("textbox", "searchbox"):   # screen readers read out what a field holds
            extra.append(f"contains {self.value}" if self.value else "blank")
        return ", ".join([main, *extra]) + "".join(f". Announced: {t}" for t in self.live)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["tab", "shift_tab", "enter", "space", "escape", "arrow_down", "arrow_up",
                  "type", "next_item", "activate_item", "done", "give_up"]
    text: str = Field("", max_length=200)
    reason: str = Field("", max_length=300)


READER_ONLY = {"next_item", "activate_item"}


class RunStatus(str, Enum):
    COMPLETED = "completed"
    STUCK = "stuck"            # looped, ran out of steps, or gave up
    TOOL_ERROR = "tool_error"  # browser, network or model failure: never the website's fault


class StepRecord(BaseModel):
    n: int
    action: Action
    before: Observation
    after: Observation
    url: str
    at: str
    screenshot: Optional[str] = None  # written by the recorder, never shown to the policy


class RunResult(BaseModel):
    status: RunStatus
    detail: str
    start: Observation = Field(default_factory=Observation)
    records: list[StepRecord] = Field(default_factory=list)


class Finding(BaseModel):
    """A fact established by code, not by a model."""
    kind: Literal["unnamed_control", "unlabelled_field", "keyboard_unreachable",
                  "keyboard_trap", "silent_update"]
    step: int            # index of the task step this blocks
    fact: str
    repair: str          # what the temporary repair changes
    html: str = ""       # the element as found
    fix_code: str = ""   # suggested markup
    fix_note: str = ""   # advice for the website team


class Verdict(str, Enum):
    COMPLETED = "completed"
    CONFIRMED_BARRIER = "confirmed_barrier"
    INCONCLUSIVE = "inconclusive"
    INVALID_TASK = "invalid_task"


class CaseResult(BaseModel):
    task: Task
    profile: Profile
    verdict: Verdict
    why: str
    cause: Optional[Finding] = None
    causes: list[Finding] = Field(default_factory=list)   # more than one only when every one of them is needed
    findings: list[Finding] = Field(default_factory=list)
    control_ok: bool
    runs: list[RunResult] = Field(default_factory=list)
    repaired_runs: list[RunResult] = Field(default_factory=list)
    axe_rules: list[str] = Field(default_factory=list)
    human_check: Literal["not_checked", "confirmed_with_screen_reader", "rejected"] = "not_checked"
    environment: dict[str, str] = Field(default_factory=dict)
