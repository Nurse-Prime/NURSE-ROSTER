-- The in-charge's corrections to the built-in Namibian holiday calendar
-- (decision 042): true adds a declared day, false removes a built-in one.
-- Per facility, because holidays are national and its departments share them.

create table public.facility_holiday (
    facility_id bigint not null references public.facility(id) on delete cascade,
    day date not null,
    is_holiday boolean not null,
    primary key (facility_id, day)
);

grant select, insert, update, delete on public.facility_holiday to authenticated;
alter table public.facility_holiday enable row level security;

create policy "owner_all_facility_holiday" on public.facility_holiday
    for all
    using (facility_id in (select id from public.facility where owner_id = auth.uid()))
    with check (facility_id in (select id from public.facility where owner_id = auth.uid()));
