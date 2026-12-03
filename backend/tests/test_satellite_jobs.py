import json

import pytest
from fastapi import HTTPException

from backend import database
from backend.services import satellite_jobs as jobs
from backend.services import satellite_observations as satellite


def test_job_recovers_and_schedules_refresh(tmp_path, monkeypatch):
    path = tmp_path / "jobs.db"
    monkeypatch.setattr(database, "DB_PATH", path)
    now = 1000
    monkeypatch.setattr(jobs.time, "time", lambda: now)
    with database.get_connection() as conn:
        conn.executescript(database.SCHEMA_SQL)
        conn.execute(
            """INSERT INTO claims VALUES (
               1, 'TEST', 'Org', 'Community', 'Site', 'Region', '2023-01-01',
               1, '{}', 0, 0, 0, '')"""
        )
        jobs.queue_claim(conn, "TEST")
        jobs.queue_claim(conn, "TEST")

    token, claims = jobs._lease_batch()
    assert [row["claim_code"] for row in claims] == ["TEST"]
    assert jobs.get_fetch_status("TEST", False) == "fetching"
    assert jobs._lease_batch()[1] == []
    jobs._finish_batch(token, claims, {}, 20)
    assert jobs.get_fetch_status("TEST", False) == "retrying"
    assert jobs._lease_batch()[1] == []

    now += 15
    token, claims = jobs._lease_batch()
    jobs._finish_batch(token, claims, {"TEST": {"fetch_status": "ready"}}, 30)
    assert jobs.get_fetch_status("TEST", True) == "ready"
    with database.get_connection() as conn:
        row = conn.execute("SELECT * FROM satellite_fetch_jobs").fetchone()
    assert row["next_run"] == now + jobs._REFRESH_DELAY
    assert row["completed_runs"] == 2
    assert row["recovered_runs"] == 1


def test_empty_legacy_cache_is_retried_and_failed_search_is_distinct(tmp_path, monkeypatch):
    cache_path = tmp_path / "imagery.json"
    monkeypatch.setattr(satellite, "CACHE_PATH", cache_path)
    polygon = {
        "type": "Polygon",
        "coordinates": [[[79.77, 11.41], [79.771, 11.41], [79.771, 11.411],
                         [79.77, 11.411], [79.77, 11.41]]],
    }
    claim = {"claim_code": "TEST", "geometry_geojson": polygon}
    cache_path.write_text(json.dumps({
        "TEST": {"geometry_hash": satellite.geometry_hash(polygon), "observations": []}
    }), encoding="utf-8")
    monkeypatch.setattr(satellite, "_search_stac_seasonal_scenes", lambda *a, **k: ([], True))
    assert satellite.fetch_and_cache_batch_observations([claim])["TEST"]["fetch_status"] == "retrying"
    monkeypatch.setattr(satellite, "_search_stac_seasonal_scenes", lambda *a, **k: ([], False))
    assert satellite.fetch_and_cache_batch_observations([claim])["TEST"]["fetch_status"] == "no_imagery"


def test_completed_scene_is_reused_during_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(satellite, "CACHE_PATH", tmp_path / "imagery.json")
    claim = {"claim_code": "TEST", "geometry_geojson": {
        "type": "Polygon",
        "coordinates": [[[79.77, 11.41], [79.771, 11.41], [79.771, 11.411],
                         [79.77, 11.411], [79.77, 11.41]]],
    }}
    scenes = [{"id": "first"}]
    monkeypatch.setattr(satellite, "_search_stac_seasonal_scenes", lambda *a, **k: (scenes, True))
    calls = []

    def read(item, *args):
        calls.append(item["id"])
        return {"date_ym": "2021-01", "acquisition_date": "2021-01-01", "scene_id": "first",
                "scene_cloud_cover_pct": 0}

    monkeypatch.setattr(satellite, "_extract_scene_indices_on_grid", read)
    monkeypatch.setattr(satellite, "_clip_stats_for_mask", lambda *a: {
        "clear_pixels": 1, "aoi_pixels": 1, "valid_pixel_ratio": 1, "ndvi": 0.5, "mndwi": 0.1,
    })
    first = satellite.fetch_and_cache_batch_observations([claim], refresh=True)["TEST"]
    second = satellite.fetch_and_cache_batch_observations([claim], refresh=True)["TEST"]
    assert calls == ["first"]
    assert first["observations"] == second["observations"]
    assert second["fetch_status"] == "retrying"


def test_private_claim_requires_authorization_before_queueing(monkeypatch):
    from backend.routers import claims

    queued = []
    monkeypatch.setattr(claims, "get_cached_claim_detail", lambda code: {
        "claim_id": code, "is_user_submitted": True,
        "data_origin": "insufficient_satellite_observations",
    })
    monkeypatch.setattr(claims, "get_fetch_status", lambda code, cached: queued.append((code, cached)) or "queued")
    with pytest.raises(HTTPException) as error:
        claims.get_claim_detail("TEST", user=None)
    assert error.value.status_code == 401
    assert queued == []
    detail = claims.get_claim_detail("TEST", user={"role": "field_auditor"})
    assert detail["satellite_fetch_status"] == "queued"
    assert queued == [("TEST", False)]
