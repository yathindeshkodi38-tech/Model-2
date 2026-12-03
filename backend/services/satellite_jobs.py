"""Persistent, bounded background work for Sentinel-2 claim imagery."""

import logging
import math
import sqlite3
import time
from collections import deque
from threading import Event, Lock, Thread
from uuid import uuid4

from backend.database import get_connection
from backend.services.evaluator import warm_cache
from backend.services.satellite_observations import fetch_and_cache_batch_observations

logger = logging.getLogger(__name__)
_RETRY_DELAYS = (15, 60, 300, 1800, 3600)
_REFRESH_DELAY = 7 * 24 * 3600
_LEASE_SECONDS = 30 * 60
_BATCH_SIZE = 4
_metrics_lock = Lock()
_fetch_times: deque[int] = deque(maxlen=200)
_cache_reads: deque[bool] = deque(maxlen=200)


def queue_claim(conn: sqlite3.Connection, claim_code: str, *, cached: bool = False) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO satellite_fetch_jobs (claim_code, status, next_run) VALUES (?, ?, ?)",
        (claim_code, "ready" if cached else "queued", time.time() + (_REFRESH_DELAY if cached else 0)),
    )


def get_fetch_status(claim_code: str, has_observations: bool) -> str:
    with _metrics_lock:
        _cache_reads.append(has_observations)
    with get_connection() as conn:
        job = conn.execute(
            "SELECT status FROM satellite_fetch_jobs WHERE claim_code = ?", (claim_code,),
        ).fetchone()
        if job is None:
            queue_claim(conn, claim_code, cached=has_observations)
        elif job["status"] == "ready" and not has_observations:
            conn.execute(
                "UPDATE satellite_fetch_jobs SET status = 'queued', next_run = ? "
                "WHERE claim_code = ? AND status = 'ready'",
                (time.time(), claim_code),
            )
            return "queued"
    if job is None:
        return "ready" if has_observations else "queued"
    return str(job["status"])


def _lease_batch() -> tuple[str, list[dict]]:
    token = uuid4().hex
    now = time.time()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT 1 FROM satellite_fetch_jobs WHERE status = 'fetching' AND next_run > ? LIMIT 1",
            (now,),
        ).fetchone()
        if active:
            return token, []
        rows = conn.execute(
            """SELECT claims.*, jobs.attempts
               FROM satellite_fetch_jobs AS jobs JOIN claims USING (claim_code)
               WHERE jobs.next_run <= ?
               ORDER BY jobs.next_run LIMIT ?""",
            (now, _BATCH_SIZE),
        ).fetchall()
        conn.executemany(
            """UPDATE satellite_fetch_jobs
               SET status = 'fetching', next_run = ?, lease_token = ?
               WHERE claim_code = ?""",
            [(now + _LEASE_SECONDS, token, row["claim_code"]) for row in rows],
        )
    return token, [dict(row) for row in rows]


def _finish_batch(token: str, claims: list[dict], results: dict, duration_ms: int) -> None:
    now = time.time()
    completed = recovered_count = 0
    with get_connection() as conn:
        for claim in claims:
            code = claim["claim_code"]
            status = results.get(code, {}).get("fetch_status", "retrying")
            attempts = claim["attempts"]
            recovered = int(attempts > 0 and status in {"ready", "no_imagery"})
            if status == "retrying":
                delay = _RETRY_DELAYS[min(attempts, len(_RETRY_DELAYS) - 1)]
                next_run = now + delay
                attempts += 1
            elif status == "invalid_plot":
                next_run = float("inf")
                attempts = 0
            else:
                next_run = now + _REFRESH_DELAY
                attempts = 0
            changed = conn.execute(
                """UPDATE satellite_fetch_jobs
                   SET status = ?, next_run = ?, attempts = ?, lease_token = NULL,
                       last_duration_ms = ?, completed_runs = completed_runs + 1,
                       recovered_runs = recovered_runs + ?
                   WHERE claim_code = ? AND lease_token = ?""",
                (status, next_run, attempts, duration_ms, recovered, code, token),
            ).rowcount
            completed += changed
            recovered_count += recovered * changed
    with _metrics_lock:
        _fetch_times.append(duration_ms)
        durations = sorted(_fetch_times)
        p50 = durations[math.ceil(len(durations) * 0.50) - 1]
        p95 = durations[math.ceil(len(durations) * 0.95) - 1]
        cache_rate = sum(_cache_reads) / max(1, len(_cache_reads))
    logger.info(
        "Satellite fetch claims=%d batch_ms=%d p50_ms=%d p95_ms=%d cache_hit_rate=%.2f recovered=%d completed=%d",
        len(claims), duration_ms, p50, p95, cache_rate, recovered_count, completed,
    )


def _run(stop: Event) -> None:
    while not stop.is_set():
        try:
            token, claims = _lease_batch()
            if not claims:
                stop.wait(2)
                continue
            start = time.monotonic()
            results: dict = {}
            try:
                results = fetch_and_cache_batch_observations(claims, refresh=True)
                warm_cache()
            except Exception:
                logger.exception("Satellite imagery job failed")
                results = {}
            _finish_batch(token, claims, results, round((time.monotonic() - start) * 1000))
        except sqlite3.Error:
            logger.exception("Satellite job queue is temporarily unavailable")
            stop.wait(2)


def start_worker() -> tuple[Event, Thread]:
    stop = Event()
    worker = Thread(target=_run, args=(stop,), name="satellite-fetch", daemon=True)
    worker.start()
    return stop, worker
