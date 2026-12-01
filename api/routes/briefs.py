"""Daily research briefs."""
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StringConstraints

from api import analytics, focus
from api.auth import CurrentUser, current_user
from api.db import as_user
from api.deps import get_conn
from api.errors import not_found

router = APIRouter(tags=["briefs"])


@router.get("/briefs")
def get_brief(industry_id: str, date: date | None = None,
              user: CurrentUser = Depends(current_user), conn=Depends(get_conn)):
    with as_user(conn, user.id):
        row = conn.execute(
            """select b.id, b.industry_id, i.name as industry_name, b.brief_date, b.headline, b.content_md,
                      b.created_at, b.run_id
               from public.briefs b join public.industries i on i.id = b.industry_id
               where b.industry_id = %(industry)s and (%(date)s::date is null or b.brief_date = %(date)s)
               order by b.brief_date desc limit 1""",
            {"industry": industry_id, "date": date}).fetchone()
        if row is None:
            raise not_found("No brief yet for this industry and date.")
        # The brief is shared; the user's focus only picks out matching events from its run.
        mine = focus.user_focuses(conn, user.id).get(industry_id)
        focus_events = []
        if mine and row["run_id"]:
            focus_events = conn.execute(
                """select id, date, company, product, segment, event_type, summary, source_url, source_type
                   from public.events
                   where run_id = %s and (coalesce(summary, '') || ' ' || coalesce(company, '') || ' ' ||
                         coalesce(product, '') || ' ' || replace(segment, '_', ' ')) ~* %s
                   order by date desc nulls last limit 10""", (row["run_id"], mine["pattern"])).fetchall()
        feedback = _feedback(conn, user.id, row["id"])
    analytics.record(conn, user.id, "brief_opened", industry_id, {"brief_date": row["brief_date"].isoformat()})
    return {**row, "focus": mine["label"] if mine else None, "focus_events": focus_events, "feedback": feedback}


def _feedback(conn, user_id, brief_id) -> dict | None:
    return conn.execute("select useful, comment from public.brief_feedback where user_id = %s and brief_id = %s",
                        (user_id, brief_id)).fetchone()


class BriefFeedback(BaseModel):
    useful: bool
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


@router.put("/briefs/{brief_id}/feedback")
def answer_feedback(brief_id: UUID, body: BriefFeedback, user: CurrentUser = Depends(current_user),
                    conn=Depends(get_conn)):
    """"Was this brief useful?": one answer per user per brief; answering again changes it.
    A comment is kept only with "No" (it says what would have helped)."""
    comment = (body.comment or None) if not body.useful else None
    with as_user(conn, user.id):
        if conn.execute("select 1 from public.briefs where id = %s", (brief_id,)).fetchone() is None:
            raise not_found("Unknown brief.")
        conn.execute(
            """insert into public.brief_feedback (user_id, brief_id, useful, comment) values (%s, %s, %s, %s)
               on conflict (user_id, brief_id)
               do update set useful = excluded.useful, comment = excluded.comment, updated_at = now()""",
            (user.id, brief_id, body.useful, comment))
        return _feedback(conn, user.id, brief_id)


@router.get("/briefs/dates")
def brief_dates(industry_id: str, user: CurrentUser = Depends(current_user), conn=Depends(get_conn)):
    with as_user(conn, user.id):
        rows = conn.execute(
            "select brief_date from public.briefs where industry_id = %s order by brief_date desc limit 365",
            (industry_id,)).fetchall()
    return {"dates": [r["brief_date"] for r in rows]}
