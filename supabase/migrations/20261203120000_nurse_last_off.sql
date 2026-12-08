-- The day a nurse was last off, and the Saturday the question was about
-- (spec §6), replacing the bare 0-6 count as the stored answer. Nullable, no
-- default: no row rewrite; old code never reads them. The check is what
-- guarantees a stored day can never be later than the seam it was asked for.
alter table public.nurse
    add column last_off_as_of date,
    add column last_off date,
    add constraint nurse_last_off_in_range check (
        last_off is null
        or (last_off_as_of is not null
            and last_off between last_off_as_of - 6 and last_off_as_of)
    );
