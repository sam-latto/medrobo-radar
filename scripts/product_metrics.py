"""Weekly product metrics (PRD section 9) from analytics_events, profiles and usage_events.

Usage:  python scripts/product_metrics.py                      # the week ending yesterday
        python scripts/product_metrics.py --week-ending 2026-12-07
        python scripts/product_metrics.py --exclude-email me@umich.edu   # leave out my own account

Definitions (PRD section 9):
- Activation: of users who signed up at least 7 days before the week's end, the share who chose
  industries and opened a brief within 7 days of signing up.
- Weekly active readers (north star): users who opened a brief or the event tracker during the
  week, out of everyone signed up by the week's end.
- Week-4 retention: of users who signed up at least 28 days before the week's end, the share
  active (any brief, events or company view) in days 21-27 after signing up.
- Brief usefulness: of "Was this brief useful?" answers given or changed during the week, the
  share that are yes. The report also lists the week's "No" comments.
- Jobs adoption: weekly active readers who ran Find jobs during the week.
- Cost per active user: Claude and search spend in the 30 days to the week's end, divided by
  users active in those 30 days.
"""
import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TARGETS = {"activation": 0.60, "weekly_active_readers": 0.40, "week4_retention": 0.30,
           "brief_usefulness": 0.70, "jobs_adoption": 0.25}
COST_TARGET = 1.50
READ_EVENTS = ("brief_opened", "events_opened")
ACTIVE_EVENTS = ("brief_opened", "events_opened", "company_opened")


def _share(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 3) if denominator else None


def weekly_metrics(conn, week_ending: date, exclude_emails: list[str] | None = None,
                   only_users: list | None = None) -> dict:
    """The section 9 metrics for the 7 days ending on week_ending (inclusive).
    only_users limits every count to those accounts (used by tests)."""
    end = week_ending + timedelta(days=1)          # exclusive upper bound
    start = end - timedelta(days=7)
    p = {"start": start, "end": end, "exclude": [e.lower() for e in exclude_emails or []],
         "only": only_users, "read": list(READ_EVENTS), "active": list(ACTIVE_EVENTS)}
    users = """select id, created_at from public.profiles
               where created_at < %(end)s and not (lower(email) = any(%(exclude)s))
                 and (%(only)s::uuid[] is null or id = any(%(only)s::uuid[]))"""

    def one(sql: str) -> int:
        return conn.execute(f"with users as ({users}) {sql}", p).fetchone()["n"]

    signed_up = one("select count(*) as n from users")
    new_this_week = one("select count(*) as n from users where created_at >= %(start)s")

    activation_base = one("select count(*) as n from users where created_at <= %(end)s::timestamptz - interval '7 days'")
    activated = one("""select count(*) as n from users u
        where u.created_at <= %(end)s::timestamptz - interval '7 days'
          and exists (select 1 from public.analytics_events a where a.user_id = u.id and a.event = 'industries_chosen'
                      and a.created_at < u.created_at + interval '7 days')
          and exists (select 1 from public.analytics_events a where a.user_id = u.id and a.event = 'brief_opened'
                      and a.created_at < u.created_at + interval '7 days')""")

    readers = one("""select count(distinct a.user_id) as n from public.analytics_events a join users u on u.id = a.user_id
        where a.event = any(%(read)s) and a.created_at >= %(start)s and a.created_at < %(end)s""")
    job_searchers = one("""select count(distinct a.user_id) as n from public.analytics_events a join users u on u.id = a.user_id
        where a.event = 'find_jobs' and a.created_at >= %(start)s and a.created_at < %(end)s
          and exists (select 1 from public.analytics_events r where r.user_id = a.user_id and r.event = any(%(read)s)
                      and r.created_at >= %(start)s and r.created_at < %(end)s)""")

    retention_base = one("select count(*) as n from users where created_at <= %(end)s::timestamptz - interval '28 days'")
    retained = one("""select count(*) as n from users u
        where u.created_at <= %(end)s::timestamptz - interval '28 days'
          and exists (select 1 from public.analytics_events a where a.user_id = u.id and a.event = any(%(active)s)
                      and a.created_at >= u.created_at + interval '21 days'
                      and a.created_at < u.created_at + interval '28 days')""")

    answers = conn.execute(
        f"""with users as ({users})
            select count(*) as n, count(*) filter (where f.useful) as yes
            from public.brief_feedback f join users u on u.id = f.user_id
            where f.updated_at >= %(start)s and f.updated_at < %(end)s""", p).fetchone()
    comments = [r["comment"] for r in conn.execute(
        f"""with users as ({users})
            select f.comment from public.brief_feedback f join users u on u.id = f.user_id
            where not f.useful and f.comment is not null
              and f.updated_at >= %(start)s and f.updated_at < %(end)s order by f.updated_at""", p)]

    monthly_active = one("""select count(distinct a.user_id) as n from public.analytics_events a join users u on u.id = a.user_id
        where a.event = any(%(active)s) and a.created_at >= %(end)s::timestamptz - interval '30 days'
          and a.created_at < %(end)s""")
    spend = conn.execute(
        """select coalesce(sum(cost_usd), 0) as usd from public.usage_events
           where created_at >= %(end)s::timestamptz - interval '30 days' and created_at < %(end)s""",
        p).fetchone()["usd"]

    return {
        "week": f"{start.isoformat()} to {week_ending.isoformat()}",
        "reach": {"signed_up": signed_up, "new_this_week": new_this_week},
        "activation": {"value": _share(activated, activation_base), "of": activation_base},
        "weekly_active_readers": {"value": _share(readers, signed_up), "count": readers, "of": signed_up},
        "week4_retention": {"value": _share(retained, retention_base), "of": retention_base},
        "brief_usefulness": {"value": _share(answers["yes"], answers["n"]), "of": answers["n"],
                             "comments": comments},
        "jobs_adoption": {"value": _share(job_searchers, readers), "of": readers},
        "cost_per_active_user": {"value": round(float(spend) / monthly_active, 2) if monthly_active else None,
                                 "spend_30d": round(float(spend), 2), "monthly_active": monthly_active},
    }


def format_report(m: dict) -> str:
    def pct(v):
        return "n/a" if v is None else f"{v:.0%}"

    def mark(v, target):
        return "" if v is None else ("  ok" if v >= target else "  below target")

    lines = [f"Industry Radar product metrics, {m['week']}", "",
             f"Reach                  {m['reach']['signed_up']} accounts ({m['reach']['new_this_week']} new this week)"]
    rows = [("Activation", "activation"), ("Weekly active readers", "weekly_active_readers"),
            ("Week-4 retention", "week4_retention"), ("Brief usefulness", "brief_usefulness"),
            ("Jobs adoption", "jobs_adoption")]
    for label, key in rows:
        v = m[key]
        detail = f"of {v['of']}"
        lines.append(f"{label:<22} {pct(v['value']):>5}  (target {TARGETS[key]:.0%}, {detail}){mark(v['value'], TARGETS[key])}")
    c = m["cost_per_active_user"]
    cost = "n/a" if c["value"] is None else f"${c['value']:.2f}"
    ok = "" if c["value"] is None else ("  ok" if c["value"] <= COST_TARGET else "  above target")
    lines.append(f"{'Cost per active user':<22} {cost:>5}  (target max ${COST_TARGET:.2f}; ${c['spend_30d']:.2f} "
                 f"over 30 days, {c['monthly_active']} active){ok}")
    comments = m["brief_usefulness"]["comments"]
    if comments:
        lines += ["", f'"Not useful" comments this week ({len(comments)}):'] + [f"- {c}" for c in comments]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--week-ending", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    parser.add_argument("--exclude-email", action="append", default=[])
    args = parser.parse_args(argv)
    import psycopg
    from psycopg.rows import dict_row
    from config import DATABASE_URL
    if not DATABASE_URL:
        raise SystemExit("DATABASE_URL is not set (see .env)")
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        print(format_report(weekly_metrics(conn, args.week_ending, args.exclude_email)))


if __name__ == "__main__":
    main()
