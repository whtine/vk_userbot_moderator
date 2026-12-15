-- Схема бота для Supabase. Выполнить ОДИН РАЗ: Supabase Dashboard -> SQL Editor -> New query -> Run.
-- Таблицы те же, что создаёт SQLite/Postgres-версия (moderator/database.py), плюс доступ для ключей API.
--
-- ВНИМАНИЕ про publishable key: политики ниже (для роли anon) дают ЛЮБОМУ, у кого есть
-- публичный publishable key, полный доступ к этим таблицам. Для серверного бота безопаснее
-- использовать SUPABASE_SECRET_KEY (service_role): он обходит RLS, и политики anon тогда
-- можно убрать (см. блок в конце файла). Publishable-вариант оставляем только потому, что
-- его выдаёт стандартная инструкция Supabase для клиентов.

create table if not exists public.settings (
    key text primary key,
    value text not null
);

create table if not exists public.chats (
    peer_id bigint primary key,
    title text not null default '',
    enabled integer not null default 1,
    added_at bigint not null
);

create table if not exists public.advertisements (
    id bigserial primary key,
    peer_id bigint not null,
    message_id bigint not null,
    user_id bigint not null,
    message_text text not null,
    text_hash text not null default '',
    category text not null,
    reason text not null,
    confidence text not null,
    created_at bigint not null,
    local_day text not null,
    unique (peer_id, message_id)
);
create index if not exists idx_ads_user_day on public.advertisements(user_id, local_day);
create index if not exists idx_ads_hash_day on public.advertisements(text_hash, local_day);

create table if not exists public.messages (
    peer_id bigint not null,
    message_id bigint not null,
    user_id bigint not null,
    text_hash text not null default '',
    created_at bigint not null,
    unique (peer_id, message_id)
);
create index if not exists idx_messages_user_ts on public.messages(user_id, created_at);

create table if not exists public.violations (
    id bigserial primary key,
    peer_id bigint not null,
    message_id bigint not null,
    user_id bigint not null,
    rule_number integer not null,
    reason text not null,
    evidence text not null,
    confidence integer not null,
    category text not null,
    requires_manual_review integer not null default 1,
    created_at bigint not null,
    local_day text not null,
    unique (peer_id, message_id, rule_number)
);
create index if not exists idx_violations_user_day_rule
    on public.violations(user_id, local_day, rule_number);

create table if not exists public.blocks (
    id bigserial primary key,
    user_id bigint not null,
    created_at bigint not null,
    note text not null default ''
);
create index if not exists idx_blocks_user_ts on public.blocks(user_id, created_at);

create table if not exists public.alerts (
    user_id bigint not null,
    local_day text not null,
    rule_number integer not null default 0,
    alert_key text not null default '',
    sent_at bigint not null,
    primary key (user_id, local_day, rule_number, alert_key)
);

create table if not exists public.bot_state (
    key text primary key,
    value text not null
);

-- Доступ для Data API (publishable/anon ключ). Без этих грантов и политик
-- клиент с publishable key получит permission denied / пустые ответы.
grant select, insert, update, delete on all tables in schema public to anon, authenticated;
grant usage, select on all sequences in schema public to anon, authenticated;

alter table public.settings enable row level security;
alter table public.chats enable row level security;
alter table public.advertisements enable row level security;
alter table public.messages enable row level security;
alter table public.violations enable row level security;
alter table public.blocks enable row level security;
alter table public.alerts enable row level security;
alter table public.bot_state enable row level security;

drop policy if exists bot_full_access on public.settings;
drop policy if exists bot_full_access on public.chats;
drop policy if exists bot_full_access on public.advertisements;
drop policy if exists bot_full_access on public.messages;
drop policy if exists bot_full_access on public.violations;
drop policy if exists bot_full_access on public.blocks;
drop policy if exists bot_full_access on public.alerts;
drop policy if exists bot_full_access on public.bot_state;

create policy bot_full_access on public.settings
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.chats
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.advertisements
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.messages
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.violations
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.blocks
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.alerts
    for all to anon, authenticated using (true) with check (true);
create policy bot_full_access on public.bot_state
    for all to anon, authenticated using (true) with check (true);

-- Если бот ходит только по SUPABASE_SECRET_KEY (service_role) и publishable ключ ему не нужен,
-- политики выше можно убрать: service_role обходит RLS. Тогда выполни отдельно:
--   revoke select, insert, update, delete on all tables in schema public from anon, authenticated;

-- Сразу перезагрузить кэш схем PostgREST, чтобы API увидел новые таблицы без ожидания.
notify pgrst, 'reload schema';
