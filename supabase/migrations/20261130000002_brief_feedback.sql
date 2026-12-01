-- "Was this brief useful?" (PRD 11.2 and section 9, issue #3): one answer per user per brief,
-- changeable, with an optional short comment on "No". Private to the user, exported and deleted
-- with the account.

create table public.brief_feedback (
  user_id uuid not null references public.profiles(id) on delete cascade,
  brief_id uuid not null references public.briefs(id) on delete cascade,
  useful boolean not null,
  comment text check (char_length(comment) <= 500),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (user_id, brief_id),
  constraint brief_feedback_comment_on_no check (comment is null or not useful)
);
create index brief_feedback_updated on public.brief_feedback (updated_at);

alter table public.brief_feedback enable row level security;
create policy "users manage own rows" on public.brief_feedback for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
revoke all on public.brief_feedback from anon;
