"""Worker handlers for the alerts module: the daily alert run and alert delivery.

`alerts.daily` runs once per scheduler window (one day, catch-up enabled): the run date is the
day the window ends on, so a worker that was down for three days runs three dates in order. A
manual run (POST /api/v1/alert-runs) passes `runDate`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from ledgerlens.core.config import Settings
from ledgerlens.core.notify import MailSender, TeamsSender, build_mail_sender, build_teams_sender
from ledgerlens.modules.alerts import service as alerts
from ledgerlens.worker.consumer import Handler, JobContext


def run_date_of(payload: dict[str, Any]) -> date:
    if payload.get("runDate"):
        return date.fromisoformat(str(payload["runDate"]))
    if payload.get("window_end"):
        return datetime.fromisoformat(str(payload["window_end"])).date()
    raise ValueError("alerts.daily needs runDate or a scheduler window")


def build_alerts_daily_handler(settings: Settings) -> Handler:
    def handle(ctx: JobContext) -> dict[str, Any]:
        result = alerts.run_daily(ctx.db, settings, run_date_of(ctx.job.payload), clock=ctx.clock)
        return {
            "runDate": result.run_date.isoformat(),
            "contracts": result.contracts,
            "rules": result.rules,
            "created": result.created,
            "caughtUp": result.caught_up,
        }

    return handle


def build_alerts_deliver_handler(
    settings: Settings, *, mail: MailSender | None = None, teams: TeamsSender | None = None
) -> Handler:
    mail_sender = mail or build_mail_sender(settings)
    teams_sender = teams or build_teams_sender(settings)

    def handle(ctx: JobContext) -> dict[str, Any]:
        deliveries = alerts.deliver(
            ctx.db,
            uuid.UUID(str(ctx.job.payload["alertId"])),
            mail=mail_sender,
            teams=teams_sender,
            clock=ctx.clock,
        )
        return {"deliveries": [{k: d.get(k) for k in ("channel", "status")} for d in deliveries]}

    return handle
