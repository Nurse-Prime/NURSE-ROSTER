-- The kind of leave on a stored Leave day (annual / vacation / sick /
-- compassionate / workshop), so the register and the printed sheet can show
-- Ann, Sick, Vac, Comp or Wksp instead of a bare "Leave" (decision 039).
-- Nullable, no default: no row rewrite, and weeks stored before this keep
-- null and still read "Leave". Old code never writes it. The check keeps a
-- kind off every day that is not leave.
alter table public.roster_cell
    add column leave_type text,
    add constraint roster_cell_leave_type_on_leave check (
        leave_type is null
        or (shift = 'Leave'
            and leave_type in ('annual', 'vacation', 'sick', 'compassionate', 'workshop'))
    );
