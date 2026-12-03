DELETE FROM settings WHERE key IN ('mode', 'fixture', 'training');
PRAGMA user_version=3;
