import pytest

from app.attendance import geo
from app.config import settings
from tests.helpers import OFFICE

API = "/api/v1"
LAT, LNG = OFFICE["latitude"], OFFICE["longitude"]


def check_in(client, headers, **body):
    return client.post(f"{API}/attendance/check-in", json=body, headers=headers)


def test_haversine_known_distances():
    assert geo.haversine_meters(LAT, LNG, LAT, LNG) == 0
    assert geo.haversine_meters(LAT, LNG, LAT + 0.001, LNG) == pytest.approx(111.2, abs=0.5)   # 0.001 deg ~ 111 m
    assert geo.haversine_meters(0, 0, 0, 1) == pytest.approx(111_195, rel=0.001)               # 1 deg at equator


@pytest.mark.parametrize("lat_offset", [0.0, 0.0009, 0.0017, -0.0017])      # 0, ~100 m, ~189 m
def test_ATT_07_inside_200_meters_is_allowed(client, world, lat_offset):
    response = check_in(client, world.h(world.emp), work_mode="OFFICE", latitude=LAT + lat_offset, longitude=LNG)
    assert response.status_code == 201


@pytest.mark.parametrize("lat_offset", [0.0019, 0.01, -0.05])               # ~211 m and further
def test_ATT_07_outside_200_meters_is_rejected_with_distance(client, world, lat_offset):
    response = check_in(client, world.h(world.emp), work_mode="OFFICE", latitude=LAT + lat_offset, longitude=LNG)
    body = response.json()
    assert response.status_code == 422 and body["code"] == "OUTSIDE_GEOFENCE"
    assert body["details"]["allowed_meters"] == 200 and body["details"]["distance_meters"] > 200


def test_ATT_07_office_check_in_requires_coordinates(client, world):
    for body in ({}, {"latitude": LAT}, {"longitude": LNG}):
        response = check_in(client, world.h(world.emp), work_mode="OFFICE", **body)
        assert response.status_code == 422 and response.json()["code"] == "OUTSIDE_GEOFENCE"
    assert check_in(client, world.h(world.emp)).json()["code"] == "OUTSIDE_GEOFENCE"      # OFFICE is the default


@pytest.mark.parametrize("mode", ["WFH", "FIELD"])
def test_ATT_07_wfh_and_field_need_no_location(client, world, mode):
    assert check_in(client, world.h(world.emp), work_mode=mode).status_code == 201


@pytest.mark.parametrize("mode", ["WFH", "FIELD"])
def test_ATT_07_wfh_and_field_location_is_stored_even_if_far_away(client, world, db, mode):
    from app.attendance.models import AttendanceRecord
    response = check_in(client, world.h(world.emp), work_mode=mode, latitude=28.61, longitude=77.20)
    assert response.status_code == 201
    record = db.get(AttendanceRecord, response.json()["id"])
    assert (record.check_in_lat, record.check_in_lng) == (28.61, 77.20)


def test_ATT_07_rejected_check_in_leaves_no_record(client, world):
    check_in(client, world.h(world.emp), work_mode="OFFICE", latitude=LAT + 0.05, longitude=LNG)
    assert client.get(f"{API}/attendance/today", headers=world.h(world.emp)).json() == {"status": "NOT_CHECKED_IN"}
    assert check_in(client, world.h(world.emp), work_mode="OFFICE", **OFFICE).status_code == 201   # can retry


def test_ATT_07_radius_comes_from_settings(client, world, monkeypatch):
    monkeypatch.setattr(settings, "geofence_radius_meters", 50.0)
    assert check_in(client, world.h(world.emp), work_mode="OFFICE", latitude=LAT + 0.0009, longitude=LNG).status_code == 422
