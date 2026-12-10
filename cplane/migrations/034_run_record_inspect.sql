-- Expand only: older images continue to use their existing columns and roles.
ALTER TABLE cplane_run_records DROP CONSTRAINT cplane_run_records_role_check;
ALTER TABLE cplane_run_records ADD CHECK (role IN ('slice', 'cut', 'ticket', 'review', 'check', 'inspect'));
ALTER TABLE cplane_slice_outcomes ADD COLUMN install_check jsonb;
