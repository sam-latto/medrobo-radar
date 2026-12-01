# Deploying Industry Radar

The runbook for issue #8: production on Supabase (database and sign-in), Render (API and nightly worker) and Vercel (web app). Every account is the owner's personal one, never the work account. Secrets go into each host's settings, never into git or chat.

Plan about 2 hours for steps 1–6. Then the worker needs 3 nights before the beta go/no-go (PRD section 12).

```
Browser ──► Vercel (Next.js, web/) ──HTTPS + Supabase JWT──► Render web service (FastAPI, api/)
   │                                                               │
   └──── Google sign-in ──► Supabase Auth                          ▼
                                                     Supabase Postgres (prod) ◄── Render cron (worker/, 10:00 UTC)
```

## 0. Before you start

- [ ] **The code is on `main`.** Render and Vercel deploy from `main`, so the stacked PRs must be merged first, in order: #24 → #25 → #26 → #27 → #28 → #30 → #33 → #34 → #35 → this PR. Each PR's base moves to `main` as the one below it merges.
- [ ] **A working Anthropic key** (#31). Without it the worker can't write briefs.
- [ ] **Spend caps** set in the Anthropic console (suggest $100/month during the beta) and on the Tavily plan. The worker also stops itself above `MONTHLY_BUDGET_USD` ($300).

## 1. Production Supabase project

1. Supabase → New project: `industry-radar-prod`, region **East US (Ohio)** (same as dev), free plan (decision 5.16). Save the database password in your password manager.
2. **Turn the Data API off:** Project Settings → Data API → turn off "Enable Data API". All data goes through our API, where row-level security and limits are tested (ARCHITECTURE section 5).
3. **Apply the schema and seed** from your machine, with the prod connection string set only in this PowerShell window:
   ```powershell
   $env:DATABASE_URL = "<Session pooler connection string from Project Settings → Database>"
   python scripts/db_migrate.py --status
   python scripts/db_migrate.py
   Remove-Item Env:DATABASE_URL
   ```
   Expect every file in `supabase/migrations/` to show as applied, then `seeded seed.sql`.
4. **Sign-in:** Authentication → Sign In / Providers.
   - Turn **Email off**.
   - Turn **Google on**, using the same OAuth client as dev (section 4 adds the prod URLs to it).
   - Authentication → URL Configuration: set **Site URL** to the Vercel URL (section 3). Add `https://<vercel-url>/auth/callback` to **Redirect URLs**.

## 2. Render: API and nightly worker

1. Render → New → **Blueprint** → connect GitHub (sam-latto) → pick `medrobo-radar`. Render reads `render.yaml` and creates:
   - `industry-radar-api`, a web service ($7/month Starter; free instances sleep and take about a minute to wake)
   - `industry-radar-worker`, a cron job at 10:00 UTC, which is 5 AM Eastern; it bills per minute
2. Render asks for each secret:

| Name | API | Worker | Where it comes from |
|---|---|---|---|
| `DATABASE_URL` | ✓ | ✓ | Supabase prod → Project Settings → Database → Session pooler |
| `SUPABASE_URL` | ✓ | | `https://<prod-ref>.supabase.co` |
| `SUPABASE_SECRET_KEY` | ✓ | | Supabase prod → Project Settings → API Keys → secret key |
| `ANTHROPIC_API_KEY` | ✓ | ✓ | Anthropic console (the new key from #31) |
| `TAVILY_API_KEY` | | ✓ | Tavily dashboard |
| `WEB_ORIGINS` | ✓ | | The Vercel URL, e.g. `https://industry-radar.vercel.app` (fill in after section 3) |
| `APP_URL` | | ✓ | The same Vercel URL |
| `SEC_USER_AGENT` | | ✓ | `IndustryRadar <a contact email you choose>` (else SEC Form D is skipped) |
| `EMAIL_FROM`, `EMAIL_TO`, `SENDGRID_API_KEY` | | ✓ | Optional. Owner alerts (budget pause, failed runs) and brief emails; leave empty to skip email |

3. When the API is live, open `https://industry-radar-api.onrender.com/health`. It should show `{"ok":true}`.

## 3. Vercel: web app

1. Vercel → Add New → Project → import `medrobo-radar`.
   - Set **Root Directory** to `web`. The framework is detected as Next.js.
   - The production branch is `main`.
2. Environment variables (Production):

| Name | Value |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | `https://<prod-ref>.supabase.co` |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Supabase prod → API Keys → publishable key (public by design: it only allows sign-in) |
| `NEXT_PUBLIC_API_URL` | `https://industry-radar-api.onrender.com/api/v1` |

3. Deploy, then note the production URL. Put it in Render's `WEB_ORIGINS` and `APP_URL`, which redeploys the API, and in Supabase's Site URL and Redirect URLs.

## 4. Google sign-in

In Google Cloud Console (personal account) → APIs & Services → Credentials → the OAuth client used by dev:

1. **Authorized JavaScript origins:** add the Vercel URL.
2. **Authorized redirect URIs:** add `https://<prod-ref>.supabase.co/auth/v1/callback`.
3. OAuth consent screen: **publish the app** (out of "Testing"). Otherwise only listed test users can sign in. The app asks only for email and profile, so no Google review is needed.

## 5. First run and smoke test

1. Render → `industry-radar-worker` → **Trigger Run**. This is the first real nightly run, about $0.50 per industry. Check:
   - The logs end with a summary, and every industry shows `complete`.
   - The cost is in line.
2. On the production URL, in a private window:
   - [ ] "Continue with Google" with a `@umich.edu` account works; a gmail.com account is refused.
   - [ ] Choose industries, and the Briefing shows today's brief.
   - [ ] "Was this brief useful?" saves.
   - [ ] Events: filters and CSV download work.
   - [ ] Companies: the list and a profile open.
   - [ ] Sign out, then sign back in.
3. Back up and check the backup (section 6).

## 6. Weekly backup (decision 5.16)

Every Sunday, from your machine:

```powershell
$env:DATABASE_URL = "<prod Session pooler connection string>"
python scripts/backup_db.py
Remove-Item Env:DATABASE_URL
```

- **What the script does:** writes `Documents\IndustryRadarBackups\industry-radar-<date>.zip`, with every table as CSV plus a manifest. It then checks that the zip loads back with matching row counts, inside a transaction that is rolled back, so nothing in the database changes.
- **Keep it private:** the zip holds personal data, so keep it off shared drives. `.gitignore` already blocks it from git.
- **Not included:** resume files in Supabase Storage. Upgrade to Pro before the Jobs release (5.16).

**Full restore**, if production is lost:

1. Create a new project (section 1, steps 1–3).
2. Restore the rows with `COPY ... FROM` for each CSV:
   - Restore `auth.users` first.
   - Then restore the tables in the order the migrations create them.
   - Skip rows that `seed.sql` already inserted.
3. Re-point Render and Vercel to the new project.

## 7. Beta go/no-go (PRD section 12)

Check these the day before inviting anyone:

- [ ] Web, API and worker run in production (not on the laptop).
- [ ] The worker wrote a brief for every beta industry on 3 nights in a row.
- [ ] A classmate's `@umich.edu` account can sign in, pick industries and read a brief.
- [ ] Errors reach you (Sentry, #9). Spend caps are set.
- [ ] A backup was taken and checked (section 6).

## Rolling back

Each release is a merge to `main`, and Render and Vercel redeploy automatically. To undo one, revert the merge on GitHub. Vercel can also promote the previous deployment instantly (Deployments → ⋯ → Promote).

A database migration is not undone by a revert. Migrations only add tables and columns, so the previous code keeps working with them.
