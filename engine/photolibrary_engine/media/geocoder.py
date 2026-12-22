"""100% offline reverse geocoding (GPS -> Country / State / City) via bundled GeoNames."""

from __future__ import annotations

import threading
from dataclasses import dataclass

_GEO_LOCK = threading.Lock()


@dataclass(frozen=True)
class GeoLocation:
    country: str | None
    state: str | None
    city: str | None
    locality: str | None = None


def format_geo_text(
    country: str | None,
    state: str | None,
    city: str | None,
    locality: str | None = None,
) -> str:
    """Concatenate distinct non-empty location parts for SQLite FTS5 indexing."""
    parts: list[str] = []
    seen: set[str] = set()
    for part in (country, state, city, locality):
        if part:
            cleaned = part.strip()
            key = cleaned.lower()
            if cleaned and key not in seen:
                seen.add(key)
                parts.append(cleaned)
    return " ".join(parts)


def reverse_geocode_coords(lat: float | None, lon: float | None) -> GeoLocation | None:
    """Map decimal GPS coordinates to Country / State / City completely offline."""
    if lat is None or lon is None:
        return None
    if abs(lat) > 90.0 or abs(lon) > 180.0:
        return None
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:
        # Null-island (0, 0) usually indicates unset camera GPS
        return None

    try:
        import reverse_geocode

        with _GEO_LOCK:
            result = reverse_geocode.get((float(lat), float(lon)))
        if not isinstance(result, dict):
            return None
        country = str(result.get("country") or "").strip() or None
        state = str(result.get("state") or "").strip() or None
        city = str(result.get("city") or "").strip() or None
        county = str(result.get("county") or "").strip() or None
        locality = county if county and county != state and county != city else None
        if not any((country, state, city, locality)):
            return None
        return GeoLocation(country=country, state=state, city=city, locality=locality)
    except Exception:
        return None
