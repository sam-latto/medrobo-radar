-- Product analytics (PRD section 9, issue #6): first-party usage events, no third-party trackers.
-- The API writes them through its service connection; users can read (and export) only their own,
-- and they are deleted with the account.

create table public.analytics_events (
  id bigint generated always as identity primary key,
  user_id uuid not null references public.profiles(id) on delete cascade,
  event text not null check (event in (
    'signed_up', 'industries_chosen', 'brief_opened', 'events_opened', 'company_opened',
    'find_jobs', 'tailor')),
  industry_id text references public.industries(id) on delete set null,
  properties jsonb not null default '{}'::jsonb
    check (jsonb_typeof(properties) = 'object' and pg_column_size(properties) <= 2048),
  created_at timestamptz not null default now()
);
create index analytics_events_user on public.analytics_events (user_id, event, created_at desc);
create index analytics_events_event on public.analytics_events (event, created_at);

alter table public.analytics_events enable row level security;
create policy "users read own analytics" on public.analytics_events
  for select to authenticated using ((select auth.uid()) = user_id);
revoke insert, update, delete, truncate on public.analytics_events from authenticated;
revoke all on public.analytics_events from anon;

-- Sign-up is recorded where it happens: when the profile row is created at first sign-in.
create function public.record_sign_up()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.analytics_events (user_id, event, created_at) values (new.id, 'signed_up', new.created_at);
  return new;
end;
$$;
revoke execute on function public.record_sign_up() from public, anon, authenticated;

create trigger profiles_record_sign_up
  after insert on public.profiles
  for each row execute function public.record_sign_up();

-- Accounts created before this migration: backfill their sign-up from the profile.
insert into public.analytics_events (user_id, event, created_at)
select p.id, 'signed_up', p.created_at from public.profiles p
where not exists (select 1 from public.analytics_events a where a.user_id = p.id and a.event = 'signed_up');
