-- Private storage for the hosted tracker. The website holds no database password: it can only call the four
-- functions below, and each needs a valid sign-in or the random token of a signed-in session.
create schema if not exists tracker_private;

create table if not exists tracker_private.portfolios (
    user_id uuid primary key references auth.users(id) on delete cascade,
    version bigint not null default 0,
    holdings jsonb not null default '[]',
    history jsonb not null default '{}',
    chart_cache jsonb not null default '{}'
);

create table if not exists tracker_private.sessions (
    token_hash bytea primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    expires_at timestamptz not null
);
create index if not exists tracker_sessions_expiry on tracker_private.sessions (expires_at);
create index if not exists tracker_sessions_user on tracker_private.sessions (user_id);

alter table tracker_private.portfolios enable row level security;
alter table tracker_private.sessions enable row level security;
revoke all on schema tracker_private from public, anon, authenticated;
revoke all on all tables in schema tracker_private from public, anon, authenticated;

-- Starts a 12-hour session for the account whose password was just checked.
create or replace function public.tracker_sign_in(token text) returns void
language plpgsql security definer set search_path = '' as $$
begin
    if auth.uid() is null or length(token) < 40 then
        raise exception 'not signed in' using errcode = '28000';
    end if;
    delete from tracker_private.sessions where expires_at <= now();
    insert into tracker_private.sessions (token_hash, user_id, expires_at)
    values (sha256(convert_to(token, 'UTF8')), auth.uid(), now() + interval '12 hours');
end $$;

create or replace function public.tracker_sign_out(token text) returns void
language sql security definer set search_path = '' as $$
    delete from tracker_private.sessions where token_hash = sha256(convert_to(token, 'UTF8'));
$$;

-- The signed-in account's portfolio, or null when the session is unknown or has expired.
create or replace function public.tracker_load(token text) returns jsonb
language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('version', coalesce(p.version, 0), 'holdings', coalesce(p.holdings, '[]'),
                              'history', coalesce(p.history, '{}'), 'chart_cache', coalesce(p.chart_cache, '{}'))
    from tracker_private.sessions s left join tracker_private.portfolios p using (user_id)
    where s.token_hash = sha256(convert_to(token, 'UTF8')) and s.expires_at > now();
$$;

-- Saves only if nothing else changed the portfolio since it was loaded. Returns whether it was saved.
create or replace function public.tracker_save(token text, version bigint, changes jsonb) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
    owner uuid;
begin
    select s.user_id into owner from tracker_private.sessions s
    where s.token_hash = sha256(convert_to(tracker_save.token, 'UTF8')) and s.expires_at > now();
    if owner is null then
        raise exception 'not signed in' using errcode = '28000';
    end if;
    insert into tracker_private.portfolios (user_id) values (owner) on conflict do nothing;
    update tracker_private.portfolios p
    set holdings = coalesce(changes->'holdings', p.holdings),
        history = coalesce(changes->'history', p.history),
        chart_cache = coalesce(changes->'chart_cache', p.chart_cache),
        version = p.version + (changes ?| array['holdings', 'history'])::int
    where p.user_id = owner and p.version = tracker_save.version;
    return found;
end $$;

revoke all on function public.tracker_sign_in(text), public.tracker_sign_out(text),
    public.tracker_load(text), public.tracker_save(text, bigint, jsonb) from public, anon, authenticated;
grant execute on function public.tracker_sign_in(text) to authenticated;
grant execute on function public.tracker_sign_out(text), public.tracker_load(text),
    public.tracker_save(text, bigint, jsonb) to anon;

-- A personal tracker: once the owner's account exists, nobody else can register.
create or replace function tracker_private.only_one_account() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    perform pg_advisory_xact_lock(7420815);
    if exists (select 1 from auth.users) then
        raise exception 'This tracker already has its owner';
    end if;
    return new;
end $$;
create or replace trigger tracker_only_one_account before insert on auth.users
    for each row execute function tracker_private.only_one_account();
