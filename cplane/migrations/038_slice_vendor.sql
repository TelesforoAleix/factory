ALTER TABLE cplane_slice_levels ADD COLUMN vendor text
    CHECK (vendor IN ('codex', 'claude'));
