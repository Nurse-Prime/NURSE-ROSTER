-- Durable audit trail (checklist §8 [T2]), and with it the first countable
-- funnel. web._audit has emitted this shape as a log line since 2026-06-xx;
-- Render's retention ages those out, so the question the 2026-08-20 sheet
-- rebuild exists to answer — of the in-charges who saved a team, how many
-- ever generated? — could not be asked. See docs/decisions/009-*.md.
create table public.audit_event (
    id          bigserial   primary key,
    at          timestamptz not null default now(),
    owner_id    uuid        not null references auth.users (id) on delete cascade,
    -- Deliberately NOT a foreign key. A 'facility.delete' event has to outlive
    -- the facility it names: ON DELETE CASCADE would erase exactly the record
    -- worth keeping, and SET NULL would erase which facility it was. This is a
    -- historical identifier, not a live reference.
    facility_id integer,
    action      text        not null,
    week        date
);

-- The funnel query groups by owner within a time range; the audit query reads
-- one owner's history newest-first. Both are served by this index.
create index audit_event_owner_at_idx on public.audit_event (owner_id, at desc);

alter table public.audit_event enable row level security;

-- Same owner-scoped shape as every other table. Read-only: rows are written by
-- the app's privileged connection, and nothing in the product ever edits or
-- deletes an audit row — an audit trail a user can rewrite is not one.
create policy audit_event_owner_select on public.audit_event
    for select
    using (owner_id = auth.uid());
