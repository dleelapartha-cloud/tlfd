"""SQLite database schema, connection helpers, and fictional demo seeding."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

from detective.matching import score_report_pair

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_code TEXT NOT NULL UNIQUE,
    report_type TEXT NOT NULL CHECK(report_type IN ('lost', 'found')),
    item_name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    event_at TEXT NOT NULL,
    location TEXT NOT NULL,
    image_path TEXT NOT NULL DEFAULT '',
    private_contact TEXT NOT NULL DEFAULT '',
    lifecycle_status TEXT NOT NULL DEFAULT 'Open',
    public_handoff_note TEXT NOT NULL DEFAULT '',
    internal_moderator_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    found_report_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    expected_answer TEXT NOT NULL,
    FOREIGN KEY (found_report_id) REFERENCES reports(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lost_report_id INTEGER NOT NULL,
    found_report_id INTEGER NOT NULL,
    score INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    explanation TEXT NOT NULL,
    match_status TEXT NOT NULL DEFAULT 'suggested' CHECK(match_status IN ('suggested', 'rejected', 'verified')),
    updated_at TEXT NOT NULL,
    UNIQUE(lost_report_id, found_report_id),
    FOREIGN KEY (lost_report_id) REFERENCES reports(id) ON DELETE CASCADE,
    FOREIGN KEY (found_report_id) REFERENCES reports(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    found_report_id INTEGER NOT NULL,
    match_id INTEGER,
    claimant_contact TEXT NOT NULL,
    claimant_note TEXT NOT NULL DEFAULT '',
    answers_json TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending', 'approved', 'rejected', 'needs_info')),
    moderator_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    reviewed_at TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (found_report_id) REFERENCES reports(id) ON DELETE CASCADE,
    FOREIGN KEY (match_id) REFERENCES matches(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS moderation_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved', 'dismissed')),
    moderator_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def get_connection(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str, seed: bool = True) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        count = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
        if seed and count == 0:
            seed_sample_data(conn)
        conn.commit()
    finally:
        conn.close()


def _next_code(conn: sqlite3.Connection, report_type: str) -> str:
    prefix = "LST" if report_type == "lost" else "FND"
    row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM reports").fetchone()
    return f"{prefix}-{1001 + int(row['max_id'])}"


def insert_report(
    conn: sqlite3.Connection,
    data: dict[str, Any],
    image_path: str = "",
    lifecycle_status: str = "Open",
    public_handoff_note: str = "",
    internal_moderator_note: str = "",
    created_at: str | None = None,
) -> int:
    code = _next_code(conn, data["report_type"])
    cur = conn.execute(
        """
        INSERT INTO reports (
            report_code, report_type, item_name, category, description,
            event_at, location, image_path, private_contact,
            lifecycle_status, public_handoff_note, internal_moderator_note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            data["report_type"],
            data["item_name"],
            data["category"],
            data["description"],
            data["event_at"],
            data["location"],
            image_path,
            data.get("private_contact", ""),
            lifecycle_status,
            public_handoff_note,
            internal_moderator_note,
            created_at or utc_now_iso(),
        ),
    )
    report_id = int(cur.lastrowid)

    for qa in data.get("verification_qa", []):
        conn.execute(
            """
            INSERT INTO verification_questions (found_report_id, question, expected_answer)
            VALUES (?, ?, ?)
            """,
            (report_id, qa["question"], qa["expected_answer"]),
        )
    return report_id


def refresh_matches_for_report(conn: sqlite3.Connection, report_id: int) -> list[dict[str, Any]]:
    """Compute and persist deterministic matches for a newly created or updated report."""
    target_row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if not target_row:
        return []
    target = dict(target_row)
    opposite_type = "found" if target["report_type"] == "lost" else "lost"
    candidates = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM reports WHERE report_type = ? AND lifecycle_status NOT IN ('Returned', 'Closed')",
            (opposite_type,),
        ).fetchall()
    ]

    created_or_updated: list[dict[str, Any]] = []
    for candidate in candidates:
        lost_rep = target if target["report_type"] == "lost" else candidate
        found_rep = candidate if target["report_type"] == "lost" else target
        scored = score_report_pair(lost_rep, found_rep)
        if not scored:
            continue

        existing = conn.execute(
            "SELECT id, match_status FROM matches WHERE lost_report_id = ? AND found_report_id = ?",
            (scored["lost_report_id"], scored["found_report_id"]),
        ).fetchone()
        if existing:
            # Preserve moderator rejection or verification decisions
            if existing["match_status"] in ("rejected", "verified"):
                continue
            conn.execute(
                """
                UPDATE matches
                SET score = ?, confidence = ?, reasons_json = ?, explanation = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    scored["score"],
                    scored["confidence"],
                    json.dumps(scored["reasons"]),
                    scored["explanation"],
                    utc_now_iso(),
                    existing["id"],
                ),
            )
            scored["id"] = existing["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO matches (
                    lost_report_id, found_report_id, score, confidence,
                    reasons_json, explanation, match_status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'suggested', ?)
                """,
                (
                    scored["lost_report_id"],
                    scored["found_report_id"],
                    scored["score"],
                    scored["confidence"],
                    json.dumps(scored["reasons"]),
                    scored["explanation"],
                    utc_now_iso(),
                ),
            )
            scored["id"] = int(cur.lastrowid)

        created_or_updated.append(scored)

        # Promote Open reports to Possible match when a plausible match exists
        for rep in (lost_rep, found_rep):
            if rep["lifecycle_status"] == "Open":
                conn.execute(
                    "UPDATE reports SET lifecycle_status = 'Possible match' WHERE id = ? AND lifecycle_status = 'Open'",
                    (rep["id"],),
                )

    created_or_updated.sort(key=lambda m: m["score"], reverse=True)
    return created_or_updated


def seed_sample_data(conn: sqlite3.Connection) -> None:
    """Populate realistic fictional campus records with varied outcomes."""
    # 1 & 2: Strong possible match (Wireless Headphones)
    lost_hp_id = insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Matte Black Wireless Headphones",
            "category": "Electronics",
            "description": "Over-ear Bluetooth noise-cancelling headphones in a dark zip pouch, left near a second-floor study carrel.",
            "event_at": "2026-12-08T14:30",
            "location": "Main Library",
            "private_contact": "demo.reporter.alex@campus-example.edu",
        },
        lifecycle_status="Possible match",
        created_at="2026-12-08 15:10 UTC",
    )
    found_hp_id = insert_report(
        conn,
        {
            "report_type": "found",
            "item_name": "Black Wireless Over-Ear Headphones",
            "category": "Electronics",
            "description": "Found dark wireless Bluetooth headphones with a zippered pouch on a quiet study table. Distinctive case detail kept private.",
            "event_at": "2026-12-08T15:15",
            "location": "Main Library",
            "private_contact": "Library Help Desk (Staff Demo #12)",
            "verification_qa": [
                {
                    "question": "What small sticker or emblem is tucked inside the headphone pouch?",
                    "expected_answer": "Silver owl sticker",
                },
                {
                    "question": "What color is the short charging cable in the side pocket?",
                    "expected_answer": "Bright orange",
                },
            ],
        },
        lifecycle_status="Possible match",
        created_at="2026-12-08 15:40 UTC",
    )

    # 3 & 4: Claim awaiting moderator review (Brown Leather Wallet)
    lost_wallet_id = insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Brown Leather Bifold Wallet",
            "category": "Wallets & Bags",
            "description": "Worn brown leather wallet misplaced after lunch near the dining seating area.",
            "event_at": "2026-12-07T12:45",
            "location": "Student Union",
            "private_contact": "demo.claimant.sam@campus-example.edu",
        },
        lifecycle_status="Awaiting moderator review",
        created_at="2026-12-07 14:00 UTC",
    )
    found_wallet_id = insert_report(
        conn,
        {
            "report_type": "found",
            "item_name": "Brown Leather Wallet",
            "category": "Wallets & Bags",
            "description": "Found a brown bifold leather wallet by the south dining tables. Card and photo details kept private for ownership check.",
            "event_at": "2026-12-07T13:10",
            "location": "Cafeteria & Dining Hall",
            "private_contact": "Student Union Lost & Found Bin #4",
            "verification_qa": [
                {
                    "question": "What transit or library card color is visible in the clear slot?",
                    "expected_answer": "Green city metro card",
                },
                {
                    "question": "What initials are embossed on the inside corner?",
                    "expected_answer": "S.R.",
                },
            ],
        },
        lifecycle_status="Awaiting moderator review",
        created_at="2026-12-07 13:30 UTC",
    )

    # 5 & 6: Weak or rejected match (Water Bottle)
    lost_bottle_id = insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Blue Insulated Water Bottle",
            "category": "Bottles & Drinkware",
            "description": "32 oz cobalt blue stainless steel bottle with screw-top loop lid.",
            "event_at": "2026-12-04T17:00",
            "location": "Athletics Center",
            "private_contact": "demo.reporter.priya@campus-example.edu",
        },
        lifecycle_status="Open",
        created_at="2026-12-04 18:20 UTC",
    )
    found_bottle_id = insert_report(
        conn,
        {
            "report_type": "found",
            "item_name": "Navy Blue Reusable Bottle",
            "category": "Bottles & Drinkware",
            "description": "Small 18 oz dark navy metal water bottle with straw cap picked up near bench.",
            "event_at": "2026-12-06T09:15",
            "location": "Outdoor Courtyard",
            "private_contact": "Campus Bookstore Reception",
            "verification_qa": [
                {
                    "question": "What club logo is printed near the base?",
                    "expected_answer": "Rowing Club",
                }
            ],
        },
        lifecycle_status="Open",
        internal_moderator_note="Rejected candidate match: bottle capacity (18 oz vs 32 oz) and cap style do not align.",
        created_at="2026-12-06 09:45 UTC",
    )

    # 7 & 8: Completed return (Keys)
    lost_keys_id = insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Silver Keychain with Brass Key",
            "category": "Keys",
            "description": "Ring with two silver keys and one brass key on a woven lanyard.",
            "event_at": "2026-12-02T10:15",
            "location": "Science Hall",
            "private_contact": "demo.reporter.jordan@campus-example.edu",
        },
        lifecycle_status="Returned",
        public_handoff_note="Returned via moderated campus desk pickup.",
        internal_moderator_note="Claimant verified lanyard color and brass mailbox tag. Returned 2026-12-03.",
        created_at="2026-12-02 11:00 UTC",
    )
    found_keys_id = insert_report(
        conn,
        {
            "report_type": "found",
            "item_name": "Keychain with Brass & Silver Keys",
            "category": "Keys",
            "description": "Set of keys on a fabric lanyard found outside Room 204 lab.",
            "event_at": "2026-12-02T10:40",
            "location": "Science Hall",
            "private_contact": "Science Hall Security Desk",
            "verification_qa": [
                {
                    "question": "What color is the woven lanyard and what tag is attached?",
                    "expected_answer": "Teal lanyard with brass 4B tag",
                }
            ],
        },
        lifecycle_status="Returned",
        public_handoff_note="Returned via moderated campus desk pickup.",
        internal_moderator_note="Verified and handed back to owner at Science Hall desk.",
        created_at="2026-12-02 11:15 UTC",
    )

    # 9: No plausible match (Umbrella)
    insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Clear Compact Umbrella with Wooden Handle",
            "category": "Umbrellas & Gear",
            "description": "Foldable clear dome umbrella with curved light wood handle left near bus shelter.",
            "event_at": "2026-12-09T08:15",
            "location": "North Bus Stop",
            "private_contact": "demo.reporter.taylor@campus-example.edu",
        },
        lifecycle_status="Open",
        created_at="2026-12-09 09:00 UTC",
    )

    # 10: Student ID card (Open Found report)
    found_id_card = insert_report(
        conn,
        {
            "report_type": "found",
            "item_name": "Campus Student ID Card",
            "category": "ID & Cards",
            "description": "Found a laminated campus student ID card in a clear sleeve near the bookstore entrance. Name and number withheld for privacy.",
            "event_at": "2026-12-09T11:20",
            "location": "Campus Bookstore",
            "private_contact": "Bookstore Customer Counter",
            "verification_qa": [
                {
                    "question": "What full name and graduation year are printed on the ID card?",
                    "expected_answer": "Maya Lin, Class of 2028",
                }
            ],
        },
        lifecycle_status="Open",
        created_at="2026-12-09 11:45 UTC",
    )

    # 11: Spiral Notebook (Open Lost report)
    insert_report(
        conn,
        {
            "report_type": "lost",
            "item_name": "Green Spiral Engineering Notebook",
            "category": "Notebooks & Books",
            "description": "Graph-paper spiral notebook for Circuits 201 with handwritten lab diagrams.",
            "event_at": "2026-12-09T13:00",
            "location": "Engineering Quad",
            "private_contact": "demo.reporter.dev@campus-example.edu",
        },
        lifecycle_status="Open",
        created_at="2026-12-09 14:10 UTC",
    )

    # Compute matches for active items
    refresh_matches_for_report(conn, lost_hp_id)
    refresh_matches_for_report(conn, lost_wallet_id)
    refresh_matches_for_report(conn, lost_bottle_id)

    # Mark the weak water bottle match as explicitly rejected by a moderator
    conn.execute(
        """
        UPDATE matches
        SET match_status = 'rejected'
        WHERE lost_report_id = ? AND found_report_id = ?
        """,
        (lost_bottle_id, found_bottle_id),
    )
    conn.execute(
        "UPDATE reports SET lifecycle_status = 'Open' WHERE id IN (?, ?)",
        (lost_bottle_id, found_bottle_id),
    )

    # Insert verified match & approved claim for completed return (Keys)
    scored_keys = score_report_pair(
        dict(conn.execute("SELECT * FROM reports WHERE id = ?", (lost_keys_id,)).fetchone()),
        dict(conn.execute("SELECT * FROM reports WHERE id = ?", (found_keys_id,)).fetchone()),
    )
    if scored_keys:
        cur = conn.execute(
            """
            INSERT INTO matches (
                lost_report_id, found_report_id, score, confidence,
                reasons_json, explanation, match_status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'verified', ?)
            """,
            (
                lost_keys_id,
                found_keys_id,
                scored_keys["score"],
                scored_keys["confidence"],
                json.dumps(scored_keys["reasons"]),
                scored_keys["explanation"],
                "2026-12-03 10:00 UTC",
            ),
        )
        keys_match_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO claims (
                found_report_id, match_id, claimant_contact, claimant_note,
                answers_json, decision, moderator_note, created_at, reviewed_at
            ) VALUES (?, ?, ?, ?, ?, 'approved', ?, ?, ?)
            """,
            (
                found_keys_id,
                keys_match_id,
                "demo.reporter.jordan@campus-example.edu",
                "Left lab at 10:15 before heading to Calculus.",
                json.dumps(
                    [
                        {
                            "question": "What color is the woven lanyard and what tag is attached?",
                            "answer": "Teal lanyard with brass tag 4B",
                        }
                    ]
                ),
                "Expected answer matched. Coordinated return at Science Hall desk.",
                "2026-12-02 14:00 UTC",
                "2026-12-03 10:00 UTC",
            ),
        )

    # Insert pending claim awaiting moderator review (Wallet)
    wallet_match = conn.execute(
        "SELECT id FROM matches WHERE lost_report_id = ? AND found_report_id = ?",
        (lost_wallet_id, found_wallet_id),
    ).fetchone()
    conn.execute(
        """
        INSERT INTO claims (
            found_report_id, match_id, claimant_contact, claimant_note,
            answers_json, decision, moderator_note, created_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', '', ?)
        """,
        (
            found_wallet_id,
            int(wallet_match["id"]) if wallet_match else None,
            "demo.claimant.sam@campus-example.edu",
            "I ate lunch near the south window around 12:40.",
            json.dumps(
                [
                    {
                        "question": "What transit or library card color is visible in the clear slot?",
                        "answer": "Green metro card",
                    },
                    {
                        "question": "What initials are embossed on the inside corner?",
                        "answer": "S.R.",
                    },
                ]
            ),
            "2026-12-07 16:05 UTC",
        ),
    )

    # Sample open moderation/privacy check request on the Student ID card
    conn.execute(
        """
        INSERT INTO moderation_requests (report_id, reason, status, created_at)
        VALUES (?, ?, 'open', ?)
        """,
        (
            found_id_card,
            "Please confirm no full student ID number appears in any attachment.",
            "2026-12-09 12:15 UTC",
        ),
    )

