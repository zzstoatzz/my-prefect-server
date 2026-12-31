"""Shared Turso monthly estimate. Database tokens cannot read platform billing."""

from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

from mps.costs.types import LineItem, Period

PROVIDER = "turso"

# Monthly billing, confirmed in the organization dashboard on 2026-12-31.
_PLAN_CENTS = {"free": 0, "developer": 599, "scaler": 2900, "pro": 49900}
_DEVELOPER_START = dt.datetime(2027, 1, 1, tzinfo=dt.UTC)


class TursoConnector:
    name = PROVIDER

    async def collect(self, period: Period) -> list[LineItem]:
        default = "developer" if period.end >= _DEVELOPER_START else "scaler"
        plan = os.environ.get("TURSO_PLAN", default).lower()
        override = os.environ.get("TURSO_PLAN_USD")
        if override is not None:
            cents = round(Decimal(override) * 100)
        elif plan in _PLAN_CENTS:
            cents = _PLAN_CENTS[plan]
        else:
            raise RuntimeError(f"unknown turso plan {plan!r}; set TURSO_PLAN_USD")
        items = []
        if cents:
            items.append(
                LineItem(
                    provider=PROVIDER,
                    project="shared",
                    service=f"{plan}-plan",
                    amount=cents,
                    estimated=True,
                    usage=f"{plan} plan",
                    note="Monthly organization subscription. Usage is separate.",
                )
            )
        if plan == "developer":
            # Forecast whole $1 blocks above 2.5B. Label the sample so a
            # subsequent snapshot cannot be mistaken for a new measurement.
            configured = os.environ.get("TURSO_MONTHLY_READS")
            reads = int(configured) if configured is not None else 7_652_182_507 + 561_066
            if reads < 0:
                raise ValueError("TURSO_MONTHLY_READS must be nonnegative")
            excess = max(0, reads - 2_500_000_000)
            blocks = (excess + 999_999_999) // 1_000_000_000
            if blocks:
                source = (
                    "Configured forecast" if configured is not None else "December 2026 baseline"
                )
                items.append(
                    LineItem(
                        provider=PROVIDER,
                        project="shared",
                        service="developer-read-estimate",
                        amount=blocks * 100,
                        estimated=True,
                        usage=f"{source} at {reads:,} rows read per month",
                        note="Forecast at $1 per started billion above 2.5 billion included reads.",
                    )
                )
        return items
