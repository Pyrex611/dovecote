from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import unquote

from app.domain.models import (
    RaceEntryRecord,
    RaceRecord,
    RingReplacementRecord,
    TimerEventRecord,
)

IngestStatus = Literal["inserted", "duplicate"]

MIGRATION_PATH = Path(__file__).parent / "migrations" / "001_init.sql"


class ConflictError(Exception):
    """Raised when an existing natural key is re-sent with a different payload."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat()


def _parse_utc_iso(val: str | datetime) -> datetime:
    if isinstance(val, datetime):
        return _ensure_utc(val)
    text = val.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return _ensure_utc(datetime.fromisoformat(text))


def _canonical_decimal_str(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def hash_race_payload(race: RaceRecord) -> str:
    # Deduplicate identical entries deterministically for canonical hashing
    unique_entries = sorted(
        {(e.ring, e.loft_id) for e in race.entries},
        key=lambda pair: (pair[0], pair[1]),
    )
    canonical = {
        "type": "race",
        "race_id": race.race_id,
        "release_at": _format_utc_iso(race.release_at),
        "entries": [{"ring": r, "loft_id": l} for r, l in unique_entries],
        "distances_m": {
            loft: _canonical_decimal_str(dist)
            for loft, dist in sorted(race.distances_m.items())
        },
    }
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def hash_timer_event_payload(event: TimerEventRecord) -> str:
    canonical = {
        "type": event.event_type,
        "timer_id": event.timer_id,
        "seq": event.seq,
        "race_id": event.race_id,
        "ring": event.ring,
        "clock": _format_utc_iso(event.clock),
        "true_time": _format_utc_iso(event.true_time) if event.true_time else None,
    }
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ClubRepository(Protocol):
    backend_name: str

    def initialize(self) -> None: ...
    def close(self) -> None: ...
    def ping(self) -> bool: ...
    def ingest_race(self, race: RaceRecord) -> IngestStatus: ...
    def ingest_timer_event(self, event: TimerEventRecord) -> IngestStatus: ...
    def ingest_ring_replacement(self, record: RingReplacementRecord) -> IngestStatus: ...
    def get_race(self, race_id: str) -> RaceRecord | None: ...
    def list_races(self) -> list[RaceRecord]: ...
    def get_events_for_race_scoring(self, race_id: str) -> dict[str, list[TimerEventRecord]]: ...
    def get_all_timer_events(self) -> dict[str, list[TimerEventRecord]]: ...
    def get_all_ring_replacements(self) -> list[RingReplacementRecord]: ...
    def get_timer_cursors(self) -> dict[str, int]: ...


class PostgresClubRepository:
    backend_name = "postgres"

    def __init__(self, database_url: str) -> None:
        from psycopg_pool import ConnectionPool

        self._database_url = database_url
        self._pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={"connect_timeout": 5},
        )

    def initialize(self) -> None:
        migration_sql = MIGRATION_PATH.read_text(encoding="utf-8")
        statements = [stmt.strip() for stmt in migration_sql.split(";") if stmt.strip()]
        last_exc: Exception | None = None
        for attempt in range(15):
            try:
                if self._pool.closed:
                    self._pool.open(wait=True, timeout=5.0)
                with self._pool.connection() as conn:
                    with conn.transaction():
                        conn.execute("SELECT pg_advisory_xact_lock(7482910)")
                        for stmt in statements:
                            conn.execute(stmt)
                return
            except Exception as exc:
                last_exc = exc
                time.sleep(min(2.0, 0.25 * (attempt + 1)))
        raise RuntimeError(f"Failed to initialize PostgreSQL repository: {last_exc}")

    def close(self) -> None:
        self._pool.close()

    def ping(self) -> bool:
        with self._pool.connection() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return bool(row and row[0] == 1)

    def ingest_race(self, race: RaceRecord) -> IngestStatus:
        payload_hash = hash_race_payload(race)
        release_utc = _ensure_utc(race.release_at)
        dedup_entries = sorted(
            {(e.ring, e.loft_id) for e in race.entries},
            key=lambda p: (p[0], p[1]),
        )
        dist_rows = [
            (race.race_id, loft_id, dist)
            for loft_id, dist in sorted(race.distances_m.items())
        ]
        entry_rows = [(race.race_id, ring, loft_id) for ring, loft_id in dedup_entries]

        with self._pool.connection() as conn:
            with conn.transaction():
                inserted = conn.execute(
                    """
                    INSERT INTO races (race_id, release_at, payload_hash)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (race_id) DO NOTHING
                    RETURNING race_id
                    """,
                    (race.race_id, release_utc, payload_hash),
                ).fetchone()

                if inserted is None:
                    existing = conn.execute(
                        "SELECT payload_hash FROM races WHERE race_id = %s",
                        (race.race_id,),
                    ).fetchone()
                    if existing and existing[0] != payload_hash:
                        raise ConflictError(
                            f"Race '{race.race_id}' already exists with a different payload."
                        )
                    return "duplicate"

                with conn.cursor() as cur:
                    if dist_rows:
                        cur.executemany(
                            """
                            INSERT INTO race_distances (race_id, loft_id, distance_m)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (race_id, loft_id) DO NOTHING
                            """,
                            dist_rows,
                        )
                    if entry_rows:
                        cur.executemany(
                            """
                            INSERT INTO race_entries (race_id, ring, loft_id)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (race_id, ring) DO NOTHING
                            """,
                            entry_rows,
                        )
                return "inserted"

    def ingest_timer_event(self, event: TimerEventRecord) -> IngestStatus:
        payload_hash = hash_timer_event_payload(event)
        clock_utc = _ensure_utc(event.clock)
        true_utc = _ensure_utc(event.true_time) if event.true_time else None

        with self._pool.connection() as conn:
            with conn.transaction():
                inserted = conn.execute(
                    """
                    INSERT INTO timer_events (
                        timer_id, seq, event_type, race_id, ring, clock, true_time, payload_hash
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (timer_id, seq) DO NOTHING
                    RETURNING id
                    """,
                    (
                        event.timer_id,
                        event.seq,
                        event.event_type,
                        event.race_id,
                        event.ring,
                        clock_utc,
                        true_utc,
                        payload_hash,
                    ),
                ).fetchone()

                if inserted is None:
                    existing = conn.execute(
                        """
                        SELECT payload_hash FROM timer_events
                        WHERE timer_id = %s AND seq = %s
                        """,
                        (event.timer_id, event.seq),
                    ).fetchone()
                    if existing and existing[0] != payload_hash:
                        raise ConflictError(
                            f"Timer event ({event.timer_id}, seq={event.seq}) already exists "
                            f"with a different payload."
                        )
                    return "duplicate"
                return "inserted"

    def ingest_ring_replacement(self, record: RingReplacementRecord) -> IngestStatus:
        if record.old_ring == record.new_ring:
            return "duplicate"

        with self._pool.connection() as conn:
            with conn.transaction():
                inserted = conn.execute(
                    """
                    INSERT INTO ring_replacements (old_ring, new_ring)
                    VALUES (%s, %s)
                    ON CONFLICT (old_ring, new_ring) DO NOTHING
                    RETURNING id
                    """,
                    (record.old_ring, record.new_ring),
                ).fetchone()
                return "inserted" if inserted is not None else "duplicate"

    def get_race(self, race_id: str) -> RaceRecord | None:
        with self._pool.connection() as conn:
            race_row = conn.execute(
                "SELECT race_id, release_at FROM races WHERE race_id = %s",
                (race_id,),
            ).fetchone()
            if race_row is None:
                return None

            dist_rows = conn.execute(
                "SELECT loft_id, distance_m FROM race_distances WHERE race_id = %s",
                (race_id,),
            ).fetchall()
            entry_rows = conn.execute(
                "SELECT ring, loft_id FROM race_entries WHERE race_id = %s ORDER BY ring ASC",
                (race_id,),
            ).fetchall()

            return RaceRecord(
                race_id=race_row[0],
                release_at=_ensure_utc(race_row[1]),
                entries=tuple(RaceEntryRecord(ring=r, loft_id=l) for r, l in entry_rows),
                distances_m={loft: Decimal(dist) for loft, dist in dist_rows},
            )

    def list_races(self) -> list[RaceRecord]:
        with self._pool.connection() as conn:
            race_rows = conn.execute(
                "SELECT race_id, release_at FROM races ORDER BY release_at ASC, race_id ASC"
            ).fetchall()
            if not race_rows:
                return []

            dist_rows = conn.execute(
                "SELECT race_id, loft_id, distance_m FROM race_distances"
            ).fetchall()
            entry_rows = conn.execute(
                "SELECT race_id, ring, loft_id FROM race_entries ORDER BY ring ASC"
            ).fetchall()

            dists_by_race: dict[str, dict[str, Decimal]] = {r[0]: {} for r in race_rows}
            for r_id, loft_id, dist in dist_rows:
                if r_id in dists_by_race:
                    dists_by_race[r_id][loft_id] = Decimal(dist)

            entries_by_race: dict[str, list[RaceEntryRecord]] = {r[0]: [] for r in race_rows}
            for r_id, ring, loft_id in entry_rows:
                if r_id in entries_by_race:
                    entries_by_race[r_id].append(RaceEntryRecord(ring=ring, loft_id=loft_id))

            return [
                RaceRecord(
                    race_id=r_id,
                    release_at=_ensure_utc(release_at),
                    entries=tuple(entries_by_race[r_id]),
                    distances_m=dists_by_race[r_id],
                )
                for r_id, release_at in race_rows
            ]

    def get_events_for_race_scoring(self, race_id: str) -> dict[str, list[TimerEventRecord]]:
        """Fetch race-specific arrivals plus all power_on/clock_check rows for involved timers."""
        with self._pool.connection() as conn:
            rows = conn.execute(
                """
                WITH target_timers AS (
                    SELECT DISTINCT timer_id
                    FROM timer_events
                    WHERE race_id = %s AND event_type = 'arrival'
                )
                SELECT timer_id, seq, event_type, race_id, ring, clock, true_time
                FROM timer_events
                WHERE (race_id = %s AND event_type = 'arrival')
                   OR (
                       timer_id IN (SELECT timer_id FROM target_timers)
                       AND event_type IN ('power_on', 'clock_check')
                   )
                ORDER BY timer_id ASC, seq ASC
                """,
                (race_id, race_id),
            ).fetchall()
            return _group_timer_rows(rows)

    def get_all_timer_events(self) -> dict[str, list[TimerEventRecord]]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT timer_id, seq, event_type, race_id, ring, clock, true_time
                FROM timer_events
                ORDER BY timer_id ASC, seq ASC
                """
            ).fetchall()
            return _group_timer_rows(rows)

    def get_all_ring_replacements(self) -> list[RingReplacementRecord]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                "SELECT old_ring, new_ring FROM ring_replacements ORDER BY id ASC"
            ).fetchall()
            return [RingReplacementRecord(old_ring=o, new_ring=n) for o, n in rows]

    def get_timer_cursors(self) -> dict[str, int]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                "SELECT timer_id, MAX(seq) FROM timer_events GROUP BY timer_id"
            ).fetchall()
            return {timer_id: int(max_seq) for timer_id, max_seq in rows}


def _group_timer_rows(rows: list[tuple]) -> dict[str, list[TimerEventRecord]]:
    grouped: dict[str, list[TimerEventRecord]] = {}
    for timer_id, seq, event_type, race_id, ring, clock, true_time in rows:
        grouped.setdefault(timer_id, []).append(
            TimerEventRecord(
                timer_id=timer_id,
                seq=int(seq),
                event_type=event_type,
                race_id=race_id,
                ring=ring,
                clock=_parse_utc_iso(clock),
                true_time=_parse_utc_iso(true_time) if true_time is not None else None,
            )
        )
    return grouped


def _sqlite_path_from_url(database_url: str) -> str:
    if database_url in ("sqlite:///:memory:", "sqlite://:memory:"):
        return ":memory:"
    if database_url.startswith("sqlite:///"):
        raw = unquote(database_url[len("sqlite:///") :])
        return raw
    if database_url.startswith("sqlite://"):
        return unquote(database_url[len("sqlite://") :])
    return database_url


class SqliteClubRepository:
    """Zero-dependency SQLite repository for Docker-free local testing & fast pytest runs."""

    backend_name = "sqlite"

    def __init__(self, database_url: str) -> None:
        self._db_path = _sqlite_path_from_url(database_url)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            if self._db_path != ":memory:":
                Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30.0)
            conn.execute("PRAGMA foreign_keys = ON;")
            if self._db_path != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL;")
            self._conn = conn
        return self._conn

    def initialize(self) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS races (
                    race_id       TEXT PRIMARY KEY,
                    release_at    TEXT NOT NULL,
                    payload_hash  TEXT NOT NULL,
                    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS race_distances (
                    race_id       TEXT NOT NULL REFERENCES races(race_id) ON DELETE CASCADE,
                    loft_id       TEXT NOT NULL,
                    distance_m    TEXT NOT NULL,
                    PRIMARY KEY (race_id, loft_id)
                );

                CREATE TABLE IF NOT EXISTS race_entries (
                    race_id       TEXT NOT NULL REFERENCES races(race_id) ON DELETE CASCADE,
                    ring          TEXT NOT NULL,
                    loft_id       TEXT NOT NULL,
                    PRIMARY KEY (race_id, ring)
                );

                CREATE TABLE IF NOT EXISTS timer_events (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    timer_id      TEXT NOT NULL,
                    seq           INTEGER NOT NULL,
                    event_type    TEXT NOT NULL CHECK (event_type IN ('arrival', 'power_on', 'clock_check')),
                    race_id       TEXT NULL,
                    ring          TEXT NULL,
                    clock         TEXT NOT NULL,
                    true_time     TEXT NULL,
                    payload_hash  TEXT NOT NULL,
                    received_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (timer_id, seq)
                );

                CREATE INDEX IF NOT EXISTS idx_timer_events_race_id
                    ON timer_events (race_id)
                    WHERE race_id IS NOT NULL;

                CREATE INDEX IF NOT EXISTS idx_timer_events_timer_seq
                    ON timer_events (timer_id, seq);

                CREATE TABLE IF NOT EXISTS ring_replacements (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    old_ring      TEXT NOT NULL,
                    new_ring      TEXT NOT NULL,
                    received_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (old_ring, new_ring)
                );
                """
            )
            conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def ping(self) -> bool:
        with self._lock:
            row = self._get_conn().execute("SELECT 1").fetchone()
            return bool(row and row[0] == 1)

    def ingest_race(self, race: RaceRecord) -> IngestStatus:
        payload_hash = hash_race_payload(race)
        release_iso = _format_utc_iso(race.release_at)
        dedup_entries = sorted(
            {(e.ring, e.loft_id) for e in race.entries},
            key=lambda p: (p[0], p[1]),
        )

        with self._lock:
            conn = self._get_conn()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO races (race_id, release_at, payload_hash)
                    VALUES (?, ?, ?)
                    ON CONFLICT (race_id) DO NOTHING
                    """,
                    (race.race_id, release_iso, payload_hash),
                )
                if cur.rowcount == 0:
                    existing = conn.execute(
                        "SELECT payload_hash FROM races WHERE race_id = ?",
                        (race.race_id,),
                    ).fetchone()
                    if existing and existing[0] != payload_hash:
                        raise ConflictError(
                            f"Race '{race.race_id}' already exists with a different payload."
                        )
                    return "duplicate"

                if race.distances_m:
                    conn.executemany(
                        """
                        INSERT INTO race_distances (race_id, loft_id, distance_m)
                        VALUES (?, ?, ?)
                        ON CONFLICT (race_id, loft_id) DO NOTHING
                        """,
                        [
                            (race.race_id, loft_id, _canonical_decimal_str(dist))
                            for loft_id, dist in sorted(race.distances_m.items())
                        ],
                    )
                if dedup_entries:
                    conn.executemany(
                        """
                        INSERT INTO race_entries (race_id, ring, loft_id)
                        VALUES (?, ?, ?)
                        ON CONFLICT (race_id, ring) DO NOTHING
                        """,
                        [(race.race_id, ring, loft_id) for ring, loft_id in dedup_entries],
                    )
                return "inserted"

    def ingest_timer_event(self, event: TimerEventRecord) -> IngestStatus:
        payload_hash = hash_timer_event_payload(event)
        clock_iso = _format_utc_iso(event.clock)
        true_iso = _format_utc_iso(event.true_time) if event.true_time else None

        with self._lock:
            conn = self._get_conn()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO timer_events (
                        timer_id, seq, event_type, race_id, ring, clock, true_time, payload_hash
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (timer_id, seq) DO NOTHING
                    """,
                    (
                        event.timer_id,
                        event.seq,
                        event.event_type,
                        event.race_id,
                        event.ring,
                        clock_iso,
                        true_iso,
                        payload_hash,
                    ),
                )
                if cur.rowcount == 0:
                    existing = conn.execute(
                        """
                        SELECT payload_hash FROM timer_events
                        WHERE timer_id = ? AND seq = ?
                        """,
                        (event.timer_id, event.seq),
                    ).fetchone()
                    if existing and existing[0] != payload_hash:
                        raise ConflictError(
                            f"Timer event ({event.timer_id}, seq={event.seq}) already exists "
                            f"with a different payload."
                        )
                    return "duplicate"
                return "inserted"

    def ingest_ring_replacement(self, record: RingReplacementRecord) -> IngestStatus:
        if record.old_ring == record.new_ring:
            return "duplicate"

        with self._lock:
            conn = self._get_conn()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO ring_replacements (old_ring, new_ring)
                    VALUES (?, ?)
                    ON CONFLICT (old_ring, new_ring) DO NOTHING
                    """,
                    (record.old_ring, record.new_ring),
                )
                return "inserted" if cur.rowcount > 0 else "duplicate"

    def get_race(self, race_id: str) -> RaceRecord | None:
        with self._lock:
            conn = self._get_conn()
            race_row = conn.execute(
                "SELECT race_id, release_at FROM races WHERE race_id = ?",
                (race_id,),
            ).fetchone()
            if race_row is None:
                return None

            dist_rows = conn.execute(
                "SELECT loft_id, distance_m FROM race_distances WHERE race_id = ?",
                (race_id,),
            ).fetchall()
            entry_rows = conn.execute(
                "SELECT ring, loft_id FROM race_entries WHERE race_id = ? ORDER BY ring ASC",
                (race_id,),
            ).fetchall()

            return RaceRecord(
                race_id=race_row[0],
                release_at=_parse_utc_iso(race_row[1]),
                entries=tuple(RaceEntryRecord(ring=r, loft_id=l) for r, l in entry_rows),
                distances_m={loft: Decimal(dist) for loft, dist in dist_rows},
            )

    def list_races(self) -> list[RaceRecord]:
        with self._lock:
            conn = self._get_conn()
            race_rows = conn.execute(
                "SELECT race_id, release_at FROM races ORDER BY release_at ASC, race_id ASC"
            ).fetchall()
            if not race_rows:
                return []

            dist_rows = conn.execute(
                "SELECT race_id, loft_id, distance_m FROM race_distances"
            ).fetchall()
            entry_rows = conn.execute(
                "SELECT race_id, ring, loft_id FROM race_entries ORDER BY ring ASC"
            ).fetchall()

            dists_by_race: dict[str, dict[str, Decimal]] = {r[0]: {} for r in race_rows}
            for r_id, loft_id, dist in dist_rows:
                if r_id in dists_by_race:
                    dists_by_race[r_id][loft_id] = Decimal(dist)

            entries_by_race: dict[str, list[RaceEntryRecord]] = {r[0]: [] for r in race_rows}
            for r_id, ring, loft_id in entry_rows:
                if r_id in entries_by_race:
                    entries_by_race[r_id].append(RaceEntryRecord(ring=ring, loft_id=loft_id))

            return [
                RaceRecord(
                    race_id=r_id,
                    release_at=_parse_utc_iso(release_at),
                    entries=tuple(entries_by_race[r_id]),
                    distances_m=dists_by_race[r_id],
                )
                for r_id, release_at in race_rows
            ]

    def get_events_for_race_scoring(self, race_id: str) -> dict[str, list[TimerEventRecord]]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                WITH target_timers AS (
                    SELECT DISTINCT timer_id
                    FROM timer_events
                    WHERE race_id = ? AND event_type = 'arrival'
                )
                SELECT timer_id, seq, event_type, race_id, ring, clock, true_time
                FROM timer_events
                WHERE (race_id = ? AND event_type = 'arrival')
                   OR (
                       timer_id IN (SELECT timer_id FROM target_timers)
                       AND event_type IN ('power_on', 'clock_check')
                   )
                ORDER BY timer_id ASC, seq ASC
                """,
                (race_id, race_id),
            ).fetchall()
            return _group_timer_rows(rows)

    def get_all_timer_events(self) -> dict[str, list[TimerEventRecord]]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT timer_id, seq, event_type, race_id, ring, clock, true_time
                FROM timer_events
                ORDER BY timer_id ASC, seq ASC
                """
            ).fetchall()
            return _group_timer_rows(rows)

    def get_all_ring_replacements(self) -> list[RingReplacementRecord]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                "SELECT old_ring, new_ring FROM ring_replacements ORDER BY id ASC"
            ).fetchall()
            return [RingReplacementRecord(old_ring=o, new_ring=n) for o, n in rows]

    def get_timer_cursors(self) -> dict[str, int]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                "SELECT timer_id, MAX(seq) FROM timer_events GROUP BY timer_id"
            ).fetchall()
            return {timer_id: int(max_seq) for timer_id, max_seq in rows}


def create_repository(database_url: str) -> ClubRepository:
    if database_url.startswith(("postgresql://", "postgres://")):
        return PostgresClubRepository(database_url)
    if database_url.startswith("sqlite://"):
        return SqliteClubRepository(database_url)
    raise ValueError(f"Unsupported DATABASE_URL scheme: {database_url}")