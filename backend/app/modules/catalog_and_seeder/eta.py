from __future__ import annotations

import math


EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)

    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_KM * c


def compute_travel_mins(user_lat: float, user_lng: float, rest_lat: float, rest_lng: float) -> int:
    """Urban scooter ETA model per Module 02 spec: ceil((km * 1.25) / 0.45) + 3."""
    dist_km = haversine_km(user_lat, user_lng, rest_lat, rest_lng)
    return math.ceil((dist_km * 1.25) / 0.45) + 3


def compute_eta_mins(prep_minutes: int, travel_mins: int) -> int:
    return int(prep_minutes) + int(travel_mins)
