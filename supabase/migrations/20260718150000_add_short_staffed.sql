-- Short-staffed mode (understaffing rulings D2/D3, approved 2026-07-17;
-- refined 2026-07-18: never default, subtly suggested, serious warning).
-- A STANDING facility-level declaration — never a per-week button (alarm
-- fatigue). Off by default for every facility, existing and new.
alter table public.facility
    add column short_staffed boolean not null default false;
