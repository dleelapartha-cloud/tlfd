"""Strict public/private data projections to prevent leakage of sensitive fields."""

from __future__ import annotations

from typing import Any


def to_public_report(row: dict[str, Any]) -> dict[str, Any]:
    """Return only non-sensitive public fields for a lost or found report.

    Explicitly omits private_contact, verification_qa expected answers,
    internal moderator notes, and exact handoff details.
    """
    return {
        "id": row["id"],
        "report_code": row["report_code"],
        "report_type": row["report_type"],
        "item_name": row["item_name"],
        "category": row["category"],
        "description": row["description"],
        "event_at": row["event_at"],
        "location": row["location"],
        "has_image": bool(row.get("image_path")),
        "image_path": row.get("image_path") or "",
        "lifecycle_status": row["lifecycle_status"],
        "handoff_summary": row.get("public_handoff_note") or "",
        "created_at": row["created_at"],
    }


def to_public_verification_prompt(row: dict[str, Any], questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a found report's public details plus question prompts ONLY (never expected answers)."""
    public_data = to_public_report(row)
    public_data["verification_questions"] = [
        {"id": q["id"], "question": q["question"]} for q in questions
    ]
    return public_data


def to_public_match(match_row: dict[str, Any], lost_row: dict[str, Any], found_row: dict[str, Any]) -> dict[str, Any]:
    """Return a privacy-safe representation of a candidate lost/found match."""
    return {
        "id": match_row["id"],
        "score": match_row["score"],
        "confidence": match_row["confidence"],
        "reasons": match_row["reasons"],
        "explanation": match_row["explanation"],
        "match_status": match_row["match_status"],
        "is_verified_ownership": match_row["match_status"] == "verified",
        "lost_report": to_public_report(lost_row),
        "found_report": to_public_report(found_row),
    }

