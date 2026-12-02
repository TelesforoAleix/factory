"""The runner's healthcheck: PID 1, Postgres and a recent pass heartbeat."""
import os
import sys
import time

HEARTBEAT = "/tmp/cplane-last-pass"
MAX_AGE = 15 * 60


def database_answers():
    import psycopg

    from .state import database_url

    connection = psycopg.connect(database_url(), connect_timeout=5)
    connection.execute("SELECT 1")
    connection.close()
    return True


def healthy(*, heartbeat=HEARTBEAT, now=time.time, database=database_answers, kill=os.kill):
    try:
        kill(1, 0)
        database()
        return now() - os.stat(heartbeat).st_mtime <= MAX_AGE
    except Exception:
        return False


def main():
    return 0 if healthy() else 1


if __name__ == "__main__":
    sys.exit(main())
