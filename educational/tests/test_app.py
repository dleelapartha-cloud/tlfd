"""Comprehensive unit and integration tests for The Lost & Found Detective."""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import unittest
from html.parser import HTMLParser

from app import create_app
from detective.matching import score_report_pair


class FormAccessibilityParser(HTMLParser):
    """Lightweight HTML parser to inspect <label for=...> bindings and form controls."""

    def __init__(self) -> None:
        super().__init__()
        self.labels_for: set[str] = set()
        self.control_ids: list[tuple[str, str]] = []
        self.has_skip_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "a" and attr_map.get("class") == "skip-link" and attr_map.get("href") == "#main-content":
            self.has_skip_link = True
        if tag == "label" and attr_map.get("for"):
            self.labels_for.add(attr_map["for"])
        if tag in ("input", "select", "textarea"):
            input_type = (attr_map.get("type") or "").lower()
            if input_type not in ("hidden", "submit", "button"):
                cid = attr_map.get("id") or ""
                self.control_ids.append((tag, cid))


class LostFoundDetectiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.upload_dir = os.path.join(self.tmpdir.name, "uploads")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.db_path,
                "UPLOAD_FOLDER": self.upload_dir,
                "SEED_DATA": True,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_1_submit_valid_lost_report_succeeds(self) -> None:
        res = self.client.post(
            "/report/lost",
            data={
                "item_name": "Graphite Stylus Pen",
                "category": "Electronics",
                "description": "Slim dark gray tablet stylus with matte clip left in lecture row.",
                "event_at": "2026-12-09T10:15",
                "location": "Lecture Hall A-C",
                "private_contact": "test.student@campus-example.edu",
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("Graphite Stylus Pen", body)
        self.assertIn("Lost-item report saved", body)

    def test_2_submit_valid_found_report_succeeds(self) -> None:
        res = self.client.post(
            "/report/found",
            data={
                "item_name": "Silver Laptop Charger",
                "category": "Electronics",
                "description": "Found a USB-C laptop power brick near wall outlet.",
                "event_at": "2026-12-09T11:30",
                "location": "Main Library",
                "private_contact": "Desk Staff #9",
                "question": ["What color tape is wrapped around the plug?"],
                "expected_answer": ["Neon green electrical tape"],
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("Silver Laptop Charger", body)
        self.assertIn("Found-item report saved with private ownership clues", body)
        # Expected answer must NOT appear on public report detail page
        self.assertNotIn("Neon green electrical tape", body)

    def test_3_missing_fields_invalid_dates_and_bad_uploads_rejected(self) -> None:
        res = self.client.post(
            "/report/lost",
            data={
                "item_name": "",
                "category": "InvalidCategory",
                "description": "Too short",
                "event_at": "not-a-date",
                "location": "",
                "private_contact": "ab",
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("Enter an item name", body)
        self.assertIn("Select a valid item category", body)
        self.assertIn("Enter a valid date and time", body)
        self.assertIn("Select a valid campus or venue area", body)

        # Spoofed text file with .png extension must be rejected by magic-byte check
        res_img = self.client.post(
            "/report/lost",
            data={
                "item_name": "Black Backpack",
                "category": "Wallets & Bags",
                "description": "Standard black canvas backpack with two side mesh pockets.",
                "event_at": "2026-12-09T12:00",
                "location": "Student Union",
                "private_contact": "user@campus-example.edu",
                "image": (io.BytesIO(b"<html>not a png</html>"), "fake.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res_img.status_code, 200)
        self.assertIn("File contents do not match a valid PNG, JPEG, or WebP image", res_img.get_data(as_text=True))

    def test_4_search_and_filters_work_accurately(self) -> None:
        # Keyword search
        res_q = self.client.get("/reports?q=Headphones")
        self.assertEqual(res_q.status_code, 200)
        body_q = res_q.get_data(as_text=True)
        self.assertIn("Wireless Headphones", body_q)
        self.assertNotIn("Clear Compact Umbrella", body_q)
        self.assertNotIn("&amp;#", body_q)

        # Verify exact JSON filter result count
        api_q = json.loads(self.client.get("/api/public/reports?q=Headphones").get_data(as_text=True))
        self.assertEqual(len(api_q["reports"]), 2)

        # Status (lost/found) + category + location + date filters
        res_filtered = self.client.get(
            "/reports?type=lost&category=Umbrellas+%26+Gear&location=North+Bus+Stop&date_from=2026-12-09&date_to=2026-12-09"
        )
        body_f = res_filtered.get_data(as_text=True)
        self.assertIn("Clear Compact Umbrella", body_f)
        self.assertNotIn("Matte Black Wireless Headphones", body_f)

        # Empty state when nothing matches
        res_empty = self.client.get("/reports?q=NonexistentQuantumGizmo")
        self.assertIn("No Reports Match Your Filters", res_empty.get_data(as_text=True))

    def test_5_similar_lost_and_found_produce_explainable_match(self) -> None:
        lost = {
            "id": 101,
            "report_type": "lost",
            "item_name": "Matte Black Wireless Headphones",
            "category": "Electronics",
            "description": "Bluetooth noise-cancelling headphones in a dark zip case near second floor study tables.",
            "event_at": "2026-12-09T14:00",
            "location": "Main Library",
            "image_path": "",
        }
        found = {
            "id": 102,
            "report_type": "found",
            "item_name": "Black Wireless Headphones",
            "category": "Electronics",
            "description": "Found dark Bluetooth headphones with zip pouch at study table.",
            "event_at": "2026-12-09T14:45",
            "location": "Main Library",
            "image_path": "",
        }
        match = score_report_pair(lost, found)
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match["score"], 72)
        self.assertEqual(match["confidence"], "High")
        factors = {r["factor"] for r in match["reasons"]}
        self.assertIn("Category", factors)
        self.assertIn("Location", factors)
        self.assertIn("Private ownership verification and moderator review are still required", match["explanation"])

    def test_6_clearly_dissimilar_reports_do_not_match(self) -> None:
        lost_umbrella = {
            "id": 201,
            "report_type": "lost",
            "item_name": "Clear Dome Umbrella",
            "category": "Umbrellas & Gear",
            "description": "Transparent folding umbrella with wooden handle.",
            "event_at": "2026-12-09T08:00",
            "location": "North Bus Stop",
            "image_path": "",
        }
        found_headphones = {
            "id": 202,
            "report_type": "found",
            "item_name": "Black Wireless Headphones",
            "category": "Electronics",
            "description": "Over-ear wireless headphones found in library.",
            "event_at": "2026-12-09T15:00",
            "location": "Main Library",
            "image_path": "",
        }
        self.assertIsNone(score_report_pair(lost_umbrella, found_headphones))

        # Same broad category, totally different items
        lost_laptop = {
            "id": 203,
            "report_type": "lost",
            "item_name": "Silver 14-inch Laptop",
            "category": "Electronics",
            "description": "Aluminum ultrabook in padded sleeve.",
            "event_at": "2026-12-09T09:00",
            "location": "Science Hall",
            "image_path": "",
        }
        found_mouse = {
            "id": 204,
            "report_type": "found",
            "item_name": "White Wired Mouse",
            "category": "Electronics",
            "description": "Small desktop optical mouse with braided cord.",
            "event_at": "2026-12-01T09:00",
            "location": "Athletics Center",
            "image_path": "",
        }
        self.assertIsNone(score_report_pair(lost_laptop, found_mouse))

    def test_7_private_answers_contacts_and_notes_never_leak_publicly(self) -> None:
        # Submit a found item with unique secret markers
        res_post = self.client.post(
            "/report/found",
            data={
                "item_name": "Red Hardcover Sketchbook",
                "category": "Notebooks & Books",
                "description": "Found a red A5 sketchbook on a courtyard bench.",
                "event_at": "2026-12-09T16:00",
                "location": "Outdoor Courtyard",
                "private_contact": "SECRET_FINDER_PHONE_555_0199",
                "question": ["What animal is drawn on page 1?"],
                "expected_answer": ["SECRET_BLUE_GIRAFFE_ANSWER"],
            },
            follow_redirects=True,
        )
        self.assertEqual(res_post.status_code, 200)

        # Find the created report ID from public API
        api_res = self.client.get("/api/public/reports?q=Sketchbook")
        payload = json.loads(api_res.get_data(as_text=True))
        self.assertEqual(len(payload["reports"]), 1)
        report_id = payload["reports"][0]["id"]
        api_text = api_res.get_data(as_text=True)

        self.assertNotIn("SECRET_FINDER_PHONE_555_0199", api_text)
        self.assertNotIn("SECRET_BLUE_GIRAFFE_ANSWER", api_text)
        self.assertNotIn("private_contact", payload["reports"][0])
        self.assertNotIn("internal_moderator_note", payload["reports"][0])

        # Check public endpoints & verify endpoint HTML
        for path in ("/reports", f"/reports/{report_id}", "/matches", f"/verify/{report_id}", "/api/public/matches"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertNotIn("SECRET_FINDER_PHONE_555_0199", html, f"Leaked contact in {path}")
            self.assertNotIn("SECRET_BLUE_GIRAFFE_ANSWER", html, f"Leaked answer in {path}")

        # Seeded private values must also never appear in public endpoints
        public_all = self.client.get("/reports").get_data(as_text=True)
        self.assertNotIn("Silver owl sticker", public_all)
        self.assertNotIn("demo.reporter.alex@campus-example.edu", public_all)
        self.assertNotIn("Maya Lin, Class of 2028", public_all)

    def test_8_match_never_marked_verified_before_moderator_approval(self) -> None:
        # Locate seeded headphones match
        matches_json = json.loads(self.client.get("/api/public/matches").get_data(as_text=True))["matches"]
        hp_match = next(m for m in matches_json if "Headphones" in m["found_report"]["item_name"])
        self.assertFalse(hp_match["is_verified_ownership"])
        self.assertEqual(hp_match["match_status"], "suggested")

        found_id = hp_match["found_report"]["id"]
        match_id = hp_match["id"]

        # Claimant submits exact matching verification answers
        verify_res = self.client.post(
            f"/verify/{found_id}",
            data={
                "match_id": str(match_id),
                "answer": ["Silver owl sticker", "Bright orange"],
                "claimant_contact": "claimant.test@campus-example.edu",
                "claimant_note": "I study on the 2nd floor.",
            },
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertIn("Verification Submitted for Moderator Review", verify_res.get_data(as_text=True))

        # Match must STILL NOT be verified before moderator acts
        matches_after = json.loads(self.client.get("/api/public/matches").get_data(as_text=True))["matches"]
        hp_after = next(m for m in matches_after if m["id"] == match_id)
        self.assertFalse(hp_after["is_verified_ownership"])
        self.assertEqual(hp_after["match_status"], "suggested")
        self.assertEqual(hp_after["found_report"]["lifecycle_status"], "Awaiting moderator review")

    def test_9_return_coordination_status_transitions_via_moderator(self) -> None:
        # Non-moderator cannot access moderator POST action
        forbidden = self.client.post("/moderator/claims/2", data={"action": "approve"})
        self.assertEqual(forbidden.status_code, 403)

        # Switch to demo moderator role
        self.client.post("/demo-role", data={"role": "moderator", "next": "/moderator"})
        mod_page = self.client.get("/moderator").get_data(as_text=True)
        self.assertIn("Green city metro card", mod_page)  # Seeded expected answer visible to moderator
        self.assertIn("Green metro card", mod_page)       # Seeded claimant answer visible to moderator

        # Find pending claim ID for the seeded wallet (claim #2)
        m = re.search(r'action="/moderator/claims/(\d+)"', mod_page)
        self.assertIsNotNone(m)
        claim_id = m.group(1)

        # Step 1: Request more info -> Awaiting claimant response
        self.client.post(
            f"/moderator/claims/{claim_id}",
            data={"action": "needs_info", "moderator_note": "Confirm card bank name.", "public_handoff_note": ""},
        )
        reports_after_info = json.loads(self.client.get("/api/public/reports?q=Wallet").get_data(as_text=True))["reports"]
        self.assertTrue(all(r["lifecycle_status"] == "Awaiting claimant response" for r in reports_after_info))

        # Step 2: Approve -> Ready for handoff + match verified
        self.client.post(
            f"/moderator/claims/{claim_id}",
            data={
                "action": "approve",
                "moderator_note": "Initials and transit card confirmed.",
                "public_handoff_note": "Ready for moderated desk pickup.",
            },
        )
        reports_after_approve = json.loads(self.client.get("/api/public/reports?q=Wallet").get_data(as_text=True))["reports"]
        self.assertTrue(all(r["lifecycle_status"] == "Ready for handoff" for r in reports_after_approve))

        # Step 3: Mark Returned -> Returned
        self.client.post(
            f"/moderator/claims/{claim_id}",
            data={
                "action": "mark_returned",
                "moderator_note": "Picked up with photo ID.",
                "public_handoff_note": "Returned via campus desk.",
            },
        )
        reports_after_return = json.loads(self.client.get("/api/public/reports?q=Wallet").get_data(as_text=True))["reports"]
        self.assertTrue(all(r["lifecycle_status"] == "Returned" for r in reports_after_return))

        # Internal moderator note must never leak to public API
        self.assertNotIn("Picked up with photo ID", json.dumps(reports_after_return))

    def test_10_accessible_form_labels_controls_and_xss_escaping(self) -> None:
        self.client.post("/demo-role", data={"role": "moderator", "next": "/"})
        for path in ("/report/lost", "/report/found", "/reports", "/verify/2", "/moderator"):
            html = self.client.get(path).get_data(as_text=True)
            parser = FormAccessibilityParser()
            parser.feed(html)
            self.assertTrue(parser.has_skip_link, f"Missing skip link on {path}")
            for tag, cid in parser.control_ids:
                self.assertTrue(cid, f"Form control <{tag}> missing id on {path}")
                self.assertIn(cid, parser.labels_for, f"Control #{cid} missing matching <label for> on {path}")

        # Verify XSS payload in report description is safely escaped, not rendered raw
        xss_payload = '<script>window.__xss=1;</script>'
        res = self.client.post(
            "/report/lost",
            data={
                "item_name": "Blue Pen",
                "category": "Other",
                "description": f"Lost pen {xss_payload} near study hall.",
                "event_at": "2026-12-09T09:00",
                "location": "Main Library",
                "private_contact": "",
            },
            follow_redirects=True,
        )
        body = res.get_data(as_text=True)
        self.assertNotIn(xss_payload, body)
        self.assertIn("&lt;script&gt;window.__xss=1;&lt;/script&gt;", body)


if __name__ == "__main__":
    unittest.main()
