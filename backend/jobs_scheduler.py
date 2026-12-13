"""Single-instance scheduler for payments, refunds and GPS retention.

Run exactly one scheduler process per environment:
    python jobs_scheduler.py
Do not start one scheduler per web worker.
"""
import logging
from apscheduler.schedulers.blocking import BlockingScheduler
from app import app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("transitiq.scheduler")


def invoke_cli(command):
    with app.app_context():
        runner = app.test_cli_runner()
        result = runner.invoke(args=[command])
        if result.exit_code:
            log.error("Scheduled command %s failed: %s", command, result.output)
            if result.exception:
                log.error("Scheduled command exception: %s", result.exception)
        else:
            log.info("Scheduled command %s: %s", command, result.output.strip())


def configure_scheduler(scheduler):
    """Register recurring jobs; max_instances prevents overlapping executions."""
    if app.config.get("STRIPE_SECRET_KEY"):
        scheduler.add_job(
            lambda: invoke_cli("reconcile-pending-payments"), "interval", minutes=5,
            id="stripe-reconciliation", max_instances=1, coalesce=True, replace_existing=True,
        )
        scheduler.add_job(
            lambda: invoke_cli("reconcile-pending-refunds"), "interval", minutes=5,
            id="stripe-refund-reconciliation", max_instances=1, coalesce=True, replace_existing=True,
        )
    else:
        log.warning("Stripe payment/refund reconciliation disabled: STRIPE_SECRET_KEY is not configured.")
    scheduler.add_job(
        lambda: invoke_cli("purge-expired-gps"), "cron", hour=3, minute=15,
        id="gps-retention", max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.add_job(
        lambda: invoke_cli("purge-tracking-audit"), "cron", hour=3, minute=30,
        id="tracking-audit-retention", max_instances=1, coalesce=True, replace_existing=True,
    )
    return scheduler


if __name__ == "__main__":
    scheduler = BlockingScheduler(timezone="UTC")
    configure_scheduler(scheduler)
    log.info("TransitIQ scheduler started; run only one scheduler instance.")
    scheduler.start()
