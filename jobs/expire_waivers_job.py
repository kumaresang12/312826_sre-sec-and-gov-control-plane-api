#!/usr/bin/env python3
"""
Expire Waivers Cron Job — periodically expires waivers past their expires_at timestamp.

For each expired waiver: removes from OPA (approved only), sets status to 'expired', emits waiver.expired event.

Schedule: set WAIVER_EXPIRY_CRON_SCHEDULE (standard cron expression, default: "0 0 * * *" — daily midnight UTC).

Usage:
    python jobs/expire_waivers_job.py            # continuous mode
    python jobs/expire_waivers_job.py --run-once # one-shot (for system cron)
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _get_cron_schedule() -> str:
    """Read the cron schedule expression from the central application config.

    Reads ``jobs.waiverExpiryCronSchedule`` which is sourced from the
    ``WAIVER_EXPIRY_CRON_SCHEDULE`` env var. The default value is defined
    once in ``config/config.py`` — this function does not maintain its own
    fallback to avoid duplicate sources of truth.

    Validates the expression using ``python-crontab``; falls back to the
    config default on invalid input.
    """
    # Lazy import — safe when called after sys.path is configured in main().
    from config.config import get_config  # noqa: E402
    cfg = get_config()
    schedule = str(cfg.get("jobs", {}).get("waiverExpiryCronSchedule", "")).strip()

    # Validate using python-crontab's CronSlices parser.
    try:
        from crontab import CronSlices
        if not CronSlices.is_valid(schedule):
            raise ValueError(f"Invalid cron expression: '{schedule}'")
    except ImportError:
        pass  # python-crontab not installed — skip validation, still use value
    except ValueError as exc:
        default_schedule = str(
            cfg.get("jobs", {}).get("waiverExpiryCronSchedule", "0 */6 * * *")
        )
        logger.warning(
            "%s — falling back to config default schedule '%s'",
            exc,
            default_schedule,
        )
        return default_schedule
    return schedule
# ---------------------------------------------------------------------------
# System crontab registration (best-effort, via python-crontab)
# ---------------------------------------------------------------------------

def _setup_system_crontab(schedule: str) -> None:
    """Register this script in the user's system crontab.

    Writes an entry using the configured cron expression so the OS cron
    daemon triggers one-shot runs.  Tagged with ``expire-waivers-job`` so
    stale entries from previous runs are replaced rather than duplicated.

    Failures are logged as warnings — system crontab is not required for
    the job to function.
    """
    try:
        from crontab import CronTab

        script_path = str(Path(__file__).resolve())
        python_exe = str(Path(sys.executable).resolve())
        command = f"{python_exe} {script_path} --run-once"
        comment = "expire-waivers-job"

        cron = CronTab(user=True)
        cron.remove_all(comment=comment)
        job = cron.new(command=command, comment=comment)
        job.setall(schedule)
        cron.write()

        logger.info(
            "Registered system crontab entry '%s': schedule='%s'",
            comment,
            schedule,
        )
    except ImportError:
        logger.warning(
            "python-crontab is not installed; system crontab registration skipped"
        )
    except Exception as exc:
        logger.warning(
            "Could not register system crontab entry (non-fatal): %s", exc
        )


# ---------------------------------------------------------------------------
# Scheduler loop
# ---------------------------------------------------------------------------

async def _run_once() -> None:
    """Execute a single expiry sweep and exit."""
    # Lazy import — safe when called after sys.path is configured in main().
    from service.expireWaiverService import run_expire_waivers  # noqa: E402
    logger.info("expire-waivers: one-shot run started")
    await run_expire_waivers()
    logger.info("expire-waivers: one-shot run completed")


def _seconds_until_next_run(schedule: str) -> float:
    """Return seconds to sleep until the next occurrence of ``schedule``.

    Uses ``python-crontab``'s built-in schedule calculator so any valid
    cron expression is supported.  Falls back to a 24-hour sleep when
    ``python-crontab`` is not available.
    """
    try:
        from crontab import CronTab

        # tab='' creates a pure in-memory crontab — no OS crontab binary needed.
        # This works cross-platform including Windows.
        tmp = CronTab(tab="")
        job = tmp.new(command="placeholder")
        job.setall(schedule)
        now = datetime.now(timezone.utc)
        next_ts = job.schedule(date_from=now).get_next(float)
        # get_next(float) returns an absolute Unix timestamp — subtract now to get seconds until next run.
        return next_ts - now.timestamp()
    except ImportError:
        logger.warning(
            "python-crontab not available; defaulting to 24-hour sleep interval"
        )
        return 24 * 3600


async def _run_loop(schedule: str) -> None:
    """Run the expiry sweep continuously according to ``schedule``.

    Sleeps until the exact next occurrence of the cron expression before
    each run, so execution time is always predictable regardless of when
    the process started.
    """
    # Lazy import — safe when called after sys.path is configured in main().
    from service.expireWaiverService import run_expire_waivers  # noqa: E402
    logger.info(
        "expire-waivers: scheduler started — schedule='%s'", schedule
    )

    while True:
        sleep_seconds = _seconds_until_next_run(schedule)
        next_run = datetime.now(timezone.utc).timestamp() + sleep_seconds
        next_run_str = datetime.fromtimestamp(next_run, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        logger.info(
            "expire-waivers: next run at %s UTC (sleeping %.0f s)",
            next_run_str,
            sleep_seconds,
        )
        await asyncio.sleep(sleep_seconds)

        try:
            await run_expire_waivers()
        except Exception as exc:
            # Log and continue — a single failed sweep must not terminate the loop.
            logger.error(
                "expire-waivers: sweep raised an unhandled exception: %s",
                exc,
                exc_info=True,
            )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Parse arguments and dispatch to the appropriate run mode."""
    # Patch sys.path here so importing this module as a library is side-effect free.
    _project_root = str(Path(__file__).resolve().parent.parent)
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)

    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )

    run_once = "--run-once" in sys.argv

    if run_once:
        # Triggered by system cron — run a single sweep and exit.
        asyncio.run(_run_once())
    else:
        schedule = _get_cron_schedule()
        # Only register in the system crontab when explicitly requested.
        if "--install-cron" in sys.argv:
            _setup_system_crontab(schedule)
        # Start the continuous asyncio scheduling loop.
        asyncio.run(_run_loop(schedule))


if __name__ == "__main__":
    main()

