ALTER TABLE cplane_inbox DROP CONSTRAINT cplane_inbox_source_check;
ALTER TABLE cplane_inbox ADD CONSTRAINT cplane_inbox_source_check CHECK (source IN ('phone','typed','review'));
