"""Schema of the hub briefing that the brief flow writes and the hub renders."""

from enum import StrEnum

from pydantic import BaseModel, Field


class SectionAccent(StrEnum):
    red = "red"  # urgent, blocked, overdue
    amber = "amber"  # warnings, going stale
    emerald = "emerald"  # positive, quick wins, ready
    sky = "sky"  # informational, watching
    violet = "violet"  # features, enhancements


class SectionIcon(StrEnum):
    alert = "alert"  # exclamation triangle
    clock = "clock"  # hourglass / stale
    check = "check"  # checkmark / ready
    eye = "eye"  # watching
    bolt = "bolt"  # quick wins
    bookmark = "bookmark"  # docs, reference


class SectionPriority(StrEnum):
    high = "high"  # full-width, larger text
    normal = "normal"  # default 2-col grid
    low = "low"  # compact, de-emphasized


class BriefingItem(BaseModel):
    """A reference to a hub item with agent commentary."""

    item_id: str = Field(examples=["github:prefecthq/prefect#1234", "tangled:zat#42"])
    note: str = Field(
        examples=["stale 2 weeks, might be blocked", "ready to merge, just needs a rebase"]
    )
    highlight: bool = False


class BriefingSection(BaseModel):
    """A themed group of items."""

    title: str = Field(examples=["needs review", "quick wins", "going stale"])
    summary: str = Field(description="1-2 sentence section summary")
    items: list[BriefingItem]
    accent: SectionAccent = SectionAccent.sky
    icon: SectionIcon = SectionIcon.eye
    priority: SectionPriority = SectionPriority.normal


class Briefing(BaseModel):
    """The agent's full dashboard briefing."""

    title: str = Field(
        description="2-3 word vibe", examples=["monday triage", "quiet week", "bug cluster"]
    )
    headline: str = Field(
        description="1-2 sentence summary of what's going on and what to pay attention to",
        examples=[
            "3 PRs need review and a bug is blocking the release. tangled activity is quiet."
        ],
    )
    sections: list[BriefingSection] = Field(min_length=4, max_length=4)
    generated_at: str


SYSTEM_PROMPT = """\
you are a dashboard curator for a solo developer's issue tracker.
given scored items from github and tangled.org, produce a briefing
with exactly 4 sections. group by theme or status, not by source.
keep each section to 4-6 items. be selective, not exhaustive.

be honest and proportionate. most days are normal — say so.
don't manufacture urgency. reserve "critical", "urgent", "immediate"
for genuinely exceptional situations. use red accent sparingly.
lead with the most useful observation, not the most alarming one.

each section's icon is exactly one of: alert, clock, check, eye, bolt,
bookmark. there is no bug icon; use alert for bugs and breakage.
its accent is exactly one of: red, amber, emerald, sky, violet.
"""
