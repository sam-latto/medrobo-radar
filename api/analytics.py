"""First-party product analytics (PRD section 9): a row in analytics_events per meaningful action.

Recording never breaks the request that triggered it: a failure is logged and dropped.
Page views (brief, events, company) are collapsed: the same view by the same user within
VIEW_WINDOW_MINUTES counts once, so switching tabs or filters doesn't inflate the numbers.
Sign-up is recorded by a database trigger when the profile is created.
"""
import json
import logging

from api.db import as_service

logger = logging.getLogger(__name__)

EVENTS = {"signed_up", "industries_chosen", "brief_opened", "events_opened", "company_opened",
          "find_jobs", "tailor"}
VIEWS = {"brief_opened", "events_opened", "company_opened"}
VIEW_WINDOW_MINUTES = 30


def record(conn, user_id, event: str, industry_id: str | None = None, properties: dict | None = None) -> bool:
    """Record one event for the user. Returns whether a row was written."""
    if event not in EVENTS:
        raise ValueError(f"Unknown analytics event: {event}")
    props = json.dumps(properties or {})
    try:
        with as_service(conn):
            if event in VIEWS and conn.execute(
                    """select 1 from public.analytics_events
                       where user_id = %s and event = %s and industry_id is not distinct from %s
                         and properties = %s::jsonb
                         and created_at > now() - make_interval(mins => %s) limit 1""",
                    (user_id, event, industry_id, props, VIEW_WINDOW_MINUTES)).fetchone():
                return False
            # An unknown industry id (a typo in the URL) is stored as no industry, not an error
            conn.execute("""insert into public.analytics_events (user_id, event, industry_id, properties)
                            values (%s, %s, (select id from public.industries where id = %s), %s::jsonb)""",
                         (user_id, event, industry_id, props))
        return True
    except Exception:
        logger.exception(f"Could not record analytics event {event}")
        return False
