import os

from cplane import health


def check(tmp_path, age=None, **extra):
    beat = tmp_path / 'beat'
    if age is not None:
        beat.write_text('x')
        os.utime(beat, (1000 - age, 1000 - age))
    return health.healthy(heartbeat=str(beat), now=lambda: 1000, database=lambda: True,
                          kill=lambda pid, sig: None, **extra)


def test_missing_heartbeat_fails(tmp_path):
    assert not check(tmp_path)


def test_stale_heartbeat_fails(tmp_path):
    assert not check(tmp_path, age=15 * 60 + 1)


def test_fresh_heartbeat_passes(tmp_path):
    assert check(tmp_path, age=15 * 60)
    assert check(tmp_path, age=0)


def test_database_and_pid_failures(tmp_path):
    (tmp_path / 'beat').write_text('x')
    def down():
        raise OSError
    base = dict(heartbeat=str(tmp_path / 'beat'), now=lambda: os.stat(tmp_path / 'beat').st_mtime)
    assert not health.healthy(database=down, kill=lambda p, s: None, **base)
    def gone(pid, sig):
        raise ProcessLookupError
    assert not health.healthy(database=lambda: True, kill=gone, **base)
    assert health.healthy(database=lambda: True, kill=lambda p, s: None, **base)


def test_main_returns_exit_code(monkeypatch):
    monkeypatch.setattr(health, 'healthy', lambda: True)
    assert health.main() == 0
    monkeypatch.setattr(health, 'healthy', lambda: False)
    assert health.main() == 1
