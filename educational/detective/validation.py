"""Input normalization, validation, and safe image upload checks."""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime
from typing import Any
from werkzeug.datastructures import FileStorage

CATEGORIES: tuple[str, ...] = (
    "Electronics",
    "ID & Cards",
    "Keys",
    "Wallets & Bags",
    "Bottles & Drinkware",
    "Notebooks & Books",
    "Umbrellas & Gear",
    "Other",
)

LOCATIONS: tuple[str, ...] = (
    "Main Library",
    "Student Union",
    "Science Hall",
    "Engineering Quad",
    "Athletics Center",
    "Cafeteria & Dining Hall",
    "Lecture Hall A-C",
    "North Bus Stop",
    "Campus Bookstore",
    "Outdoor Courtyard",
)

LIFECYCLE_STATUSES: tuple[str, ...] = (
    "Open",
    "Possible match",
    "Awaiting claimant response",
    "Awaiting moderator review",
    "Ready for handoff",
    "Returned",
    "Closed",
)

ALLOWED_ROLES: tuple[str, ...] = ("reporter", "finder", "claimant", "moderator")

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB limit
ALLOWED_IMAGE_EXTENSIONS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

_DATE_FORMAT = "%Y-%m-%dT%H:%M"
_DATE_ONLY_FORMAT = "%Y-%m-%d"


def normalize_text(value: str | None, max_len: int = 500) -> str:
    """Trim whitespace, collapse internal runs, and bound length."""
    if not value:
        return ""
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned[:max_len]


def parse_event_datetime(raw_value: str | None) -> tuple[str | None, str | None]:
    """Validate an approximate event date/time string (YYYY-MM-DDTHH:MM or YYYY-MM-DD)."""
    cleaned = normalize_text(raw_value, max_len=40)
    if not cleaned:
        return None, "Please provide an approximate date and time."

    parsed: datetime | None = None
    for fmt in (_DATE_FORMAT, _DATE_ONLY_FORMAT):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            if fmt == _DATE_ONLY_FORMAT:
                cleaned = parsed.strftime("%Y-%m-%dT12:00")
            break
        except ValueError:
            continue

    if parsed is None:
        return None, "Enter a valid date and time (YYYY-MM-DDTHH:MM)."

    # Reject implausibly old dates or far-future dates
    if parsed.year < 2020 or parsed.year > 2035:
        return None, "Date must be between 2020 and 2035."

    return cleaned, None


def validate_image_upload(
    file_storage: FileStorage | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate optional uploaded image by extension, magic bytes, and size."""
    if file_storage is None or not file_storage.filename:
        return None, None

    filename = os.path.basename(file_storage.filename)
    _, ext = os.path.splitext(filename.lower())
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, "Image must be a PNG, JPG, JPEG, or WebP file."

    stream = file_storage.stream
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)

    if size == 0:
        return None, "Uploaded image file is empty."
    if size > MAX_IMAGE_BYTES:
        return None, "Image file must be 2 MB or smaller."

    header = stream.read(16)
    stream.seek(0)
    if not _matches_image_magic(ext, header):
        return None, "File contents do not match a valid PNG, JPEG, or WebP image."

    safe_name = f"{uuid.uuid4().hex}{ext}"
    return {"safe_filename": safe_name, "size": size, "mimetype": ALLOWED_IMAGE_EXTENSIONS[ext]}, None


def _matches_image_magic(ext: str, header: bytes) -> bool:
    """Verify binary magic bytes so spoofed text/HTML files cannot masquerade as images."""
    if ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def validate_lost_report(form: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate and normalize a lost-item report submission."""
    errors: dict[str, str] = {}
    item_name = normalize_text(form.get("item_name"), 120)
    category = normalize_text(form.get("category"), 60)
    description = normalize_text(form.get("description"), 800)
    location = normalize_text(form.get("location"), 100)
    contact = normalize_text(form.get("private_contact"), 160)
    event_at, date_err = parse_event_datetime(form.get("event_at"))

    if len(item_name) < 2:
        errors["item_name"] = "Enter an item name (at least 2 characters)."
    if category not in CATEGORIES:
        errors["category"] = "Select a valid item category."
    if len(description) < 10:
        errors["description"] = "Provide a brief public description (at least 10 characters)."
    if date_err:
        errors["event_at"] = date_err
    if location not in LOCATIONS:
        errors["location"] = "Select a valid campus or venue area."
    if contact and len(contact) < 4:
        errors["private_contact"] = "Contact details must be at least 4 characters if provided."

    cleaned = {
        "report_type": "lost",
        "item_name": item_name,
        "category": category,
        "description": description,
        "event_at": event_at or "",
        "location": location,
        "private_contact": contact,
    }
    return cleaned, errors


def validate_found_report(
    form: dict[str, Any],
    questions: list[str],
    expected_answers: list[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate and normalize a found-item report along with private ownership clues."""
    errors: dict[str, str] = {}
    item_name = normalize_text(form.get("item_name"), 120)
    category = normalize_text(form.get("category"), 60)
    description = normalize_text(form.get("description"), 800)
    location = normalize_text(form.get("location"), 100)
    contact = normalize_text(form.get("private_contact"), 200)
    event_at, date_err = parse_event_datetime(form.get("event_at"))

    if len(item_name) < 2:
        errors["item_name"] = "Enter an item name or short label (at least 2 characters)."
    if category not in CATEGORIES:
        errors["category"] = "Select a valid item category."
    if len(description) < 10:
        errors["description"] = "Provide a public description without revealing private clues (at least 10 characters)."
    if date_err:
        errors["event_at"] = date_err
    if location not in LOCATIONS:
        errors["location"] = "Select a valid campus or venue area."
    if len(contact) < 4:
        errors["private_contact"] = "Provide private finder contact or desk handoff details."

    qa_pairs: list[dict[str, str]] = []
    for q_raw, a_raw in zip(questions, expected_answers):
        q = normalize_text(q_raw, 200)
        a = normalize_text(a_raw, 200)
        if q and a:
            qa_pairs.append({"question": q, "expected_answer": a})
        elif q or a:
            errors["verification_qa"] = "Each verification question must include a matching expected answer."

    if not qa_pairs and "verification_qa" not in errors:
        errors["verification_qa"] = (
            "Add at least one private ownership-verification question and expected answer."
        )

    cleaned = {
        "report_type": "found",
        "item_name": item_name,
        "category": category,
        "description": description,
        "event_at": event_at or "",
        "location": location,
        "private_contact": contact,
        "verification_qa": qa_pairs,
    }
    return cleaned, errors


def validate_claim_submission(
    answers: list[str],
    expected_count: int,
    claimant_contact: str | None,
    claimant_note: str | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate claimant verification answers and private contact method."""
    errors: dict[str, str] = {}
    cleaned_answers = [normalize_text(ans, 240) for ans in answers[:expected_count]]
    if len(cleaned_answers) < expected_count or any(len(a) < 1 for a in cleaned_answers):
        errors["answers"] = "Please answer every verification question."

    contact = normalize_text(claimant_contact, 160)
    if len(contact) < 4:
        errors["claimant_contact"] = "Provide a private contact method so a moderator can coordinate return."

    note = normalize_text(claimant_note, 400)
    return {
        "answers": cleaned_answers,
        "claimant_contact": contact,
        "claimant_note": note,
    }, errors

