"""Campus/venue zone coordinates for privacy-safe public map visualization."""

from __future__ import annotations

from typing import Any

# Normalized coordinates on an 800x460 campus map canvas (public zones only)
ZONE_COORDS: dict[str, tuple[int, int]] = {
    "Main Library": (240, 175),
    "Student Union": (395, 215),
    "Science Hall": (160, 295),
    "Engineering Quad": (275, 330),
    "Athletics Center": (645, 130),
    "Cafeteria & Dining Hall": (525, 255),
    "Lecture Hall A-C": (135, 190),
    "North Bus Stop": (455, 85),
    "Campus Bookstore": (540, 170),
    "Outdoor Courtyard": (390, 325),
}


def build_map_pins(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert public reports into map pins with deterministic per-report offset."""
    pins: list[dict[str, Any]] = []
    zone_counts: dict[str, int] = {}

    for r in reports:
        loc = r.get("location", "")
        base_x, base_y = ZONE_COORDS.get(loc, (400, 230))
        idx = zone_counts.get(loc, 0)
        zone_counts[loc] = idx + 1

        # Slight deterministic spiral/grid offset so multiple pins in one zone remain clickable
        offset_x = ((idx % 3) - 1) * 18
        offset_y = ((idx // 3) % 3 - 1) * 16

        pins.append(
            {
                "id": r["id"],
                "report_code": r["report_code"],
                "report_type": r["report_type"],
                "item_name": r["item_name"],
                "category": r["category"],
                "location": loc,
                "lifecycle_status": r["lifecycle_status"],
                "event_at": r["event_at"],
                "x": base_x + offset_x,
                "y": base_y + offset_y,
            }
        )
    return pins

