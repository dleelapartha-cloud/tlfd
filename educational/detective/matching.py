"""Deterministic, explainable local matching engine (no external AI APIs)."""

from __future__ import annotations

import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "at", "be", "by", "for", "from", "has", "have",
        "in", "into", "is", "it", "its", "lost", "found", "my", "near", "of",
        "on", "or", "some", "that", "the", "this", "to", "was", "with", "left",
        "dropped", "picked", "up", "inside", "outside", "around", "about",
    }
)

# Undirected nearby-zone groupings for campus/venue proximity scoring
NEARBY_LOCATIONS: dict[str, set[str]] = {
    "Main Library": {"Student Union", "Engineering Quad", "Outdoor Courtyard"},
    "Student Union": {"Main Library", "Cafeteria & Dining Hall", "Campus Bookstore", "Outdoor Courtyard"},
    "Science Hall": {"Engineering Quad", "Lecture Hall A-C"},
    "Engineering Quad": {"Main Library", "Science Hall", "Lecture Hall A-C"},
    "Athletics Center": {"North Bus Stop", "Outdoor Courtyard"},
    "Cafeteria & Dining Hall": {"Student Union", "Campus Bookstore"},
    "Lecture Hall A-C": {"Science Hall", "Engineering Quad"},
    "North Bus Stop": {"Athletics Center", "Campus Bookstore"},
    "Campus Bookstore": {"Student Union", "Cafeteria & Dining Hall", "North Bus Stop"},
    "Outdoor Courtyard": {"Main Library", "Student Union", "Athletics Center"},
}

MATCH_THRESHOLD = 42


def _tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) > 1 and w not in STOPWORDS]


def _parse_dt(value: str) -> datetime | None:
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except (ValueError, TypeError):
            continue
    return None


def score_report_pair(lost_report: dict[str, Any], found_report: dict[str, Any]) -> dict[str, Any] | None:
    """Compare one lost report against one found report and explain the result.

    Returns None when the pair fails minimum plausibility thresholds.
    Never treats a match score as proof of ownership.
    """
    if lost_report.get("report_type") != "lost" or found_report.get("report_type") != "found":
        return None

    reasons: list[dict[str, str]] = []
    explanation_parts: list[str] = []
    score = 0

    # 1. Category match (up to 26 pts)
    same_category = lost_report.get("category") == found_report.get("category")
    if same_category:
        score += 26
        reasons.append({"factor": "Category", "detail": f"Both reports are in {lost_report['category']}."})
        explanation_parts.append(f"both belong to the {lost_report['category']} category")

    # 2. Normalized item name similarity (up to 26 pts)
    lost_name = (lost_report.get("item_name") or "").strip().lower()
    found_name = (found_report.get("item_name") or "").strip().lower()
    lost_name_tokens = set(_tokenize(lost_name))
    found_name_tokens = set(_tokenize(found_name))
    name_overlap = lost_name_tokens & found_name_tokens
    name_union = lost_name_tokens | found_name_tokens
    name_jaccard = (len(name_overlap) / len(name_union)) if name_union else 0.0
    name_seq = SequenceMatcher(None, lost_name, found_name).ratio() if (lost_name and found_name) else 0.0
    name_sim = max(name_jaccard, name_seq * 0.9)
    name_points = round(name_sim * 26)
    score += name_points
    if name_points >= 10:
        shared_label = ", ".join(sorted(name_overlap)[:3]) if name_overlap else "similar item titles"
        reasons.append({"factor": "Item name", "detail": f"Title similarity ({shared_label})."})

    # 3. Description keyword/token overlap (up to 22 pts)
    lost_tokens = set(_tokenize(f"{lost_report.get('item_name', '')} {lost_report.get('description', '')}"))
    found_tokens = set(_tokenize(f"{found_report.get('item_name', '')} {found_report.get('description', '')}"))
    shared_keywords = sorted(lost_tokens & found_tokens)
    desc_union = lost_tokens | found_tokens
    desc_jaccard = (len(shared_keywords) / len(desc_union)) if desc_union else 0.0
    # Reward multiple shared descriptive terms even if one description is longer
    coverage = (len(shared_keywords) / max(1, min(len(lost_tokens), len(found_tokens))))
    desc_sim = min(1.0, (desc_jaccard * 0.6) + (coverage * 0.45))
    desc_points = round(desc_sim * 22)
    score += desc_points
    if shared_keywords:
        top_words = ", ".join(shared_keywords[:4])
        reasons.append({"factor": "Description overlap", "detail": f"Shared keywords: {top_words}."})
        explanation_parts.append(f"both mention {top_words}")

    # Guardrail: prevent unrelated items in different categories with weak/no text overlap from matching
    if not same_category and name_points < 12 and len(shared_keywords) < 2:
        return None
    if same_category and name_points < 6 and len(shared_keywords) == 0:
        # e.g., same broad category ("Electronics") but laptop vs USB-C charger with zero shared tokens
        return None

    # 4. Approximate date/time proximity (up to 14 pts)
    lost_dt = _parse_dt(lost_report.get("event_at", ""))
    found_dt = _parse_dt(found_report.get("event_at", ""))
    if lost_dt and found_dt:
        hours_diff = (found_dt - lost_dt).total_seconds() / 3600.0
        abs_hours = abs(hours_diff)
        # Mild tolerance if someone approximated time slightly before loss
        if hours_diff < -48:
            date_points = 0
        elif abs_hours <= 6:
            date_points = 14
            reasons.append({"factor": "Date & time", "detail": "Reported within ~6 hours of each other."})
            explanation_parts.append("occurred within the same few hours")
        elif abs_hours <= 36:
            date_points = 10
            reasons.append({"factor": "Date & time", "detail": "Reported within ~1.5 days of each other."})
            explanation_parts.append("occurred around the same day")
        elif abs_hours <= 120:
            date_points = 5
            reasons.append({"factor": "Date & time", "detail": "Reported within the same week."})
        else:
            date_points = 0
        score += date_points

    # 5. Location proximity (up to 12 pts)
    lost_loc = lost_report.get("location", "")
    found_loc = found_report.get("location", "")
    if lost_loc and found_loc:
        if lost_loc == found_loc:
            score += 12
            reasons.append({"factor": "Location", "detail": f"Same area: {lost_loc}."})
            explanation_parts.append(f"both point to {lost_loc}")
        elif found_loc in NEARBY_LOCATIONS.get(lost_loc, set()):
            score += 7
            reasons.append({"factor": "Location", "detail": f"Nearby areas: {lost_loc} and {found_loc}."})
            explanation_parts.append(f"locations ({lost_loc} / {found_loc}) are nearby")

    # 6. Optional image presence (minor supporting signal only; no visual AI claimed)
    if lost_report.get("image_path") and found_report.get("image_path"):
        score += 2
        reasons.append(
            {
                "factor": "Photo reference",
                "detail": "Both reports include an optional photo for moderator comparison (no automated image recognition).",
            }
        )

    final_score = min(100, score)
    if final_score < MATCH_THRESHOLD:
        return None

    if final_score >= 72:
        confidence = "High"
    elif final_score >= 55:
        confidence = "Medium"
    else:
        confidence = "Low"

    if explanation_parts:
        summary_text = "Suggested lead: " + "; ".join(explanation_parts).capitalize() + "."
    else:
        summary_text = "Suggested lead based on partial item details."
    summary_text += " Private ownership verification and moderator review are still required."

    return {
        "lost_report_id": lost_report["id"],
        "found_report_id": found_report["id"],
        "score": final_score,
        "confidence": confidence,
        "reasons": reasons,
        "explanation": summary_text,
    }


def find_matches_for_report(
    target_report: dict[str, Any],
    candidate_reports: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return sorted plausible matches for a single lost or found report."""
    results: list[dict[str, Any]] = []
    target_type = target_report.get("report_type")

    for candidate in candidate_reports:
        if candidate["id"] == target_report["id"]:
            continue
        if candidate.get("lifecycle_status") in ("Returned", "Closed"):
            continue
        if target_type == "lost" and candidate.get("report_type") == "found":
            scored = score_report_pair(target_report, candidate)
        elif target_type == "found" and candidate.get("report_type") == "lost":
            scored = score_report_pair(candidate, target_report)
        else:
            scored = None

        if scored is not None:
            results.append(scored)

    results.sort(key=lambda item: item["score"], reverse=True)
    return results

