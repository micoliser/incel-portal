from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='service_requests.remind_reviewers')
def remind_reviewers() -> dict[str, int]:
    """Daily at 17:00 Lagos time: remind the reviewers of transactions awaiting review."""
    from .review import remind_reviewers as _remind

    waiting = _remind()
    logger.info('Service request review reminder: %d awaiting', waiting)
    return {'awaiting': waiting}


@shared_task(name='service_requests.tell_accounts_of_reviewed_days')
def tell_accounts_of_reviewed_days() -> dict[str, int]:
    """Just after midnight: tell Tourism Accounts about days that ended fully reviewed."""
    from .review import tell_accounts_of_reviewed_days as _tell

    told = _tell()
    logger.info('Service request days ready to close: %d', told)
    return {'days': told}


@shared_task(name='service_requests.remind_unpaid_balances')
def remind_unpaid_balances() -> dict[str, int]:
    """Mondays at 9:00 Lagos time: each person told about cash transactions that
    still owe money gets one list of them."""
    from .services import remind_unpaid_balances as _remind

    people = _remind()
    logger.info('Service request unpaid balance reminders: %d people', people)
    return {'people': people}
