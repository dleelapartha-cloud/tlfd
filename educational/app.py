"""The Lost & Found Detective — Flask web application."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from detective.campus_map import ZONE_COORDS, build_map_pins
from detective.db import get_connection, init_db, insert_report, refresh_matches_for_report, utc_now_iso
from detective.privacy import to_public_match, to_public_report, to_public_verification_prompt
from detective.validation import (
    ALLOWED_ROLES,
    CATEGORIES,
    LIFECYCLE_STATUSES,
    LOCATIONS,
    MAX_IMAGE_BYTES,
    normalize_text,
    validate_claim_submission,
    validate_found_report,
    validate_image_upload,
    validate_lost_report,
)

load_dotenv()

ROLE_LABELS: dict[str, str] = {
    "reporter": "Reporter (Lost Item)",
    "finder": "Finder / Staff",
    "claimant": "Claimant",
    "moderator": "Moderator (Demo)",
}


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Application factory for local run and isolated unit/integration testing."""
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    default_db = os.environ.get(
        "LOST_FOUND_DB_PATH", os.path.join(app.instance_path, "lost_found.db")
    )
    default_uploads = os.path.join(app.instance_path, "uploads")

    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY", "student-demo-dev-key-change-me"),
        DATABASE=default_db,
        UPLOAD_FOLDER=default_uploads,
        MAX_CONTENT_LENGTH=MAX_IMAGE_BYTES + (256 * 1024),
        SEED_DATA=True,
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    init_db(app.config["DATABASE"], seed=bool(app.config["SEED_DATA"]))

    def get_db():
        if "db" not in g:
            g.db = get_connection(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc: BaseException | None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        role = session.get("demo_role", "reporter")
        if role not in ALLOWED_ROLES:
            role = "reporter"
        return {
            "demo_role": role,
            "role_labels": ROLE_LABELS,
            "categories": CATEGORIES,
            "locations": LOCATIONS,
            "lifecycle_statuses": LIFECYCLE_STATUSES,
        }

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    def _safe_next_url(candidate: str | None, fallback_endpoint: str = "home") -> str:
        if candidate:
            parsed = urlparse(candidate)
            if not parsed.scheme and not parsed.netloc and candidate.startswith("/") and not candidate.startswith("//"):
                return candidate
        return url_for(fallback_endpoint)

    def _save_upload(file_storage) -> tuple[str, str | None]:
        meta, err = validate_image_upload(file_storage)
        if err:
            return "", err
        if not meta:
            return "", None
        dest = os.path.join(app.config["UPLOAD_FOLDER"], meta["safe_filename"])
        file_storage.save(dest)
        return meta["safe_filename"], None

    @app.route("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.route("/")
    def home():
        db = get_db()
        open_reports = db.execute(
            "SELECT COUNT(*) FROM reports WHERE lifecycle_status NOT IN ('Returned', 'Closed')"
        ).fetchone()[0]
        possible_matches = db.execute(
            "SELECT COUNT(*) FROM matches WHERE match_status = 'suggested'"
        ).fetchone()[0]
        returned_items = db.execute(
            "SELECT COUNT(*) FROM reports WHERE lifecycle_status = 'Returned'"
        ).fetchone()[0]
        recent_rows = [
            to_public_report(dict(r))
            for r in db.execute(
                "SELECT * FROM reports ORDER BY id DESC LIMIT 4"
            ).fetchall()
        ]
        return render_template(
            "home.html",
            metrics={
                "open_reports": open_reports,
                "possible_matches": possible_matches,
                "returned_items": returned_items,
            },
            recent_reports=recent_rows,
        )

    @app.route("/demo-role", methods=["POST"])
    def switch_demo_role():
        requested = request.form.get("role", "reporter")
        if requested in ALLOWED_ROLES:
            session["demo_role"] = requested
            flash(f"Demo view switched to {ROLE_LABELS[requested]} (no real authentication).", "info")
        return redirect(_safe_next_url(request.form.get("next")))

    @app.route("/report/lost", methods=["GET", "POST"])
    def report_lost():
        form_data = {
            "item_name": "",
            "category": "",
            "description": "",
            "event_at": "",
            "location": "",
            "private_contact": "",
        }
        errors: dict[str, str] = {}

        if request.method == "POST":
            form_data = {
                "item_name": request.form.get("item_name", ""),
                "category": request.form.get("category", ""),
                "description": request.form.get("description", ""),
                "event_at": request.form.get("event_at", ""),
                "location": request.form.get("location", ""),
                "private_contact": request.form.get("private_contact", ""),
            }
            cleaned, errors = validate_lost_report(form_data)
            image_name = ""
            if not errors:
                image_name, img_err = _save_upload(request.files.get("image"))
                if img_err:
                    errors["image"] = img_err

            if not errors:
                db = get_db()
                report_id = insert_report(db, cleaned, image_path=image_name)
                matches = refresh_matches_for_report(db, report_id)
                db.commit()
                if matches:
                    flash(
                        f"Lost-item report saved. {len(matches)} possible match lead(s) found—private verification is required before any return.",
                        "success",
                    )
                else:
                    flash(
                        "Lost-item report saved. No plausible match was found yet, so your report is now listed for future comparisons.",
                        "success",
                    )
                return redirect(url_for("report_detail", report_id=report_id))

        return render_template("report_lost.html", form_data=form_data, errors=errors)

    @app.route("/report/found", methods=["GET", "POST"])
    def report_found():
        form_data = {
            "item_name": "",
            "category": "",
            "description": "",
            "event_at": "",
            "location": "",
            "private_contact": "",
            "questions": [""],
            "expected_answers": [""],
        }
        errors: dict[str, str] = {}

        if request.method == "POST":
            questions = request.form.getlist("question")
            expected_answers = request.form.getlist("expected_answer")
            form_data = {
                "item_name": request.form.get("item_name", ""),
                "category": request.form.get("category", ""),
                "description": request.form.get("description", ""),
                "event_at": request.form.get("event_at", ""),
                "location": request.form.get("location", ""),
                "private_contact": request.form.get("private_contact", ""),
                "questions": questions or [""],
                "expected_answers": expected_answers or [""],
            }
            cleaned, errors = validate_found_report(form_data, questions, expected_answers)
            image_name = ""
            if not errors:
                image_name, img_err = _save_upload(request.files.get("image"))
                if img_err:
                    errors["image"] = img_err

            if not errors:
                db = get_db()
                report_id = insert_report(db, cleaned, image_path=image_name)
                matches = refresh_matches_for_report(db, report_id)
                db.commit()
                if matches:
                    flash(
                        f"Found-item report saved with private ownership clues. {len(matches)} possible match lead(s) detected.",
                        "success",
                    )
                else:
                    flash(
                        "Found-item report saved with private ownership clues. No matching lost report exists yet.",
                        "success",
                    )
                return redirect(url_for("report_detail", report_id=report_id))

        return render_template("report_found.html", form_data=form_data, errors=errors)

    def _query_public_reports(args) -> tuple[list[dict[str, Any]], dict[str, str]]:
        filters = {
            "q": normalize_text(args.get("q"), 100),
            "type": normalize_text(args.get("type"), 20),
            "category": normalize_text(args.get("category"), 60),
            "location": normalize_text(args.get("location"), 100),
            "status": normalize_text(args.get("status"), 40),
            "date_from": normalize_text(args.get("date_from"), 20),
            "date_to": normalize_text(args.get("date_to"), 20),
        }
        sql = "SELECT * FROM reports WHERE 1=1"
        params: list[Any] = []

        if filters["q"]:
            like = f"%{filters['q']}%"
            sql += " AND (item_name LIKE ? OR description LIKE ? OR location LIKE ? OR report_code LIKE ?)"
            params.extend([like, like, like, like])
        if filters["type"] in ("lost", "found"):
            sql += " AND report_type = ?"
            params.append(filters["type"])
        if filters["category"] in CATEGORIES:
            sql += " AND category = ?"
            params.append(filters["category"])
        if filters["location"] in LOCATIONS:
            sql += " AND location = ?"
            params.append(filters["location"])
        if filters["status"] in LIFECYCLE_STATUSES:
            sql += " AND lifecycle_status = ?"
            params.append(filters["status"])
        if filters["date_from"]:
            sql += " AND substr(event_at, 1, 10) >= ?"
            params.append(filters["date_from"])
        if filters["date_to"]:
            sql += " AND substr(event_at, 1, 10) <= ?"
            params.append(filters["date_to"])

        sql += " ORDER BY id DESC"
        db = get_db()
        rows = [to_public_report(dict(r)) for r in db.execute(sql, params).fetchall()]
        return rows, filters

    @app.route("/reports")
    def reports_list():
        rows, filters = _query_public_reports(request.args)
        return render_template("reports.html", reports=rows, filters=filters)

    @app.route("/map")
    def campus_map_view():
        report_type = normalize_text(request.args.get("type"), 20)
        db = get_db()
        sql = "SELECT * FROM reports WHERE lifecycle_status NOT IN ('Closed')"
        params: list[Any] = []
        if report_type in ("lost", "found"):
            sql += " AND report_type = ?"
            params.append(report_type)
        sql += " ORDER BY id DESC"
        rows = [to_public_report(dict(r)) for r in db.execute(sql, params).fetchall()]
        pins = build_map_pins(rows)
        return render_template(
            "map.html",
            pins=pins,
            zone_coords=ZONE_COORDS,
            selected_type=report_type,
        )

    @app.route("/reports/<int:report_id>")
    def report_detail(report_id: int):
        db = get_db()
        row = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not row:
            abort(404)
        report_dict = dict(row)
        public_report = to_public_report(report_dict)

        # Fetch public matches associated with this report
        if report_dict["report_type"] == "lost":
            match_rows = db.execute(
                "SELECT * FROM matches WHERE lost_report_id = ? AND match_status != 'rejected' ORDER BY score DESC",
                (report_id,),
            ).fetchall()
        else:
            match_rows = db.execute(
                "SELECT * FROM matches WHERE found_report_id = ? AND match_status != 'rejected' ORDER BY score DESC",
                (report_id,),
            ).fetchall()

        public_matches = []
        for m in match_rows:
            m_dict = dict(m)
            m_dict["reasons"] = json.loads(m_dict["reasons_json"])
            lost_r = dict(db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["lost_report_id"],)).fetchone())
            found_r = dict(db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["found_report_id"],)).fetchone())
            public_matches.append(to_public_match(m_dict, lost_r, found_r))

        has_questions = False
        if report_dict["report_type"] == "found":
            q_count = db.execute(
                "SELECT COUNT(*) FROM verification_questions WHERE found_report_id = ?",
                (report_id,),
            ).fetchone()[0]
            has_questions = q_count > 0

        return render_template(
            "report_detail.html",
            report=public_report,
            matches=public_matches,
            has_questions=has_questions,
            map_pins=build_map_pins(
                [public_report]
                + [
                    (m["found_report"] if public_report["report_type"] == "lost" else m["lost_report"])
                    for m in public_matches
                ]
            ),
            zone_coords=ZONE_COORDS,
        )

    @app.route("/reports/<int:report_id>/flag", methods=["POST"])
    def flag_report(report_id: int):
        db = get_db()
        row = db.execute("SELECT id FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not row:
            abort(404)
        reason = normalize_text(request.form.get("reason"), 400)
        if len(reason) < 6:
            flash("Please provide a short reason (at least 6 characters) for the moderation request.", "error")
            return redirect(url_for("report_detail", report_id=report_id))

        db.execute(
            "INSERT INTO moderation_requests (report_id, reason, status, created_at) VALUES (?, ?, 'open', ?)",
            (report_id, reason, utc_now_iso()),
        )
        db.commit()
        flash("Your removal or privacy moderation request has been sent to the demo moderator queue.", "success")
        return redirect(url_for("report_detail", report_id=report_id))

    @app.route("/matches")
    def matches_view():
        db = get_db()
        show_all = request.args.get("show_all") == "1"
        sql = "SELECT * FROM matches"
        if not show_all:
            sql += " WHERE match_status != 'rejected'"
        sql += " ORDER BY CASE match_status WHEN 'suggested' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END, score DESC"

        match_rows = db.execute(sql).fetchall()
        public_matches = []
        for m in match_rows:
            m_dict = dict(m)
            m_dict["reasons"] = json.loads(m_dict["reasons_json"])
            lost_r = db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["lost_report_id"],)).fetchone()
            found_r = db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["found_report_id"],)).fetchone()
            if lost_r and found_r:
                public_matches.append(to_public_match(m_dict, dict(lost_r), dict(found_r)))

        return render_template("matches.html", matches=public_matches, show_all=show_all)

    @app.route("/verify/<int:found_report_id>", methods=["GET", "POST"])
    def verify_ownership(found_report_id: int):
        db = get_db()
        found_row = db.execute(
            "SELECT * FROM reports WHERE id = ? AND report_type = 'found'", (found_report_id,)
        ).fetchone()
        if not found_row:
            abort(404)

        question_rows = [
            dict(q)
            for q in db.execute(
                "SELECT id, question FROM verification_questions WHERE found_report_id = ? ORDER BY id ASC",
                (found_report_id,),
            ).fetchall()
        ]
        # Note: expected_answer is NEVER selected or passed into this view
        public_item = to_public_verification_prompt(dict(found_row), question_rows)

        match_id_raw = request.args.get("match_id") or request.form.get("match_id")
        match_id: int | None = int(match_id_raw) if match_id_raw and match_id_raw.isdigit() else None

        errors: dict[str, str] = {}
        form_values = {
            "answers": [""] * len(question_rows),
            "claimant_contact": "",
            "claimant_note": "",
        }
        submitted_claim = False

        if request.method == "POST":
            answers = request.form.getlist("answer")
            claimant_contact = request.form.get("claimant_contact", "")
            claimant_note = request.form.get("claimant_note", "")
            form_values = {
                "answers": answers,
                "claimant_contact": claimant_contact,
                "claimant_note": claimant_note,
            }
            cleaned, errors = validate_claim_submission(
                answers, len(question_rows), claimant_contact, claimant_note
            )
            if not errors:
                qa_payload = [
                    {"question": q["question"], "answer": a}
                    for q, a in zip(question_rows, cleaned["answers"])
                ]
                db.execute(
                    """
                    INSERT INTO claims (
                        found_report_id, match_id, claimant_contact, claimant_note,
                        answers_json, decision, moderator_note, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', '', ?)
                    """,
                    (
                        found_report_id,
                        match_id,
                        cleaned["claimant_contact"],
                        cleaned["claimant_note"],
                        json.dumps(qa_payload),
                        utc_now_iso(),
                    ),
                )
                db.execute(
                    "UPDATE reports SET lifecycle_status = 'Awaiting moderator review' WHERE id = ? AND lifecycle_status NOT IN ('Ready for handoff', 'Returned', 'Closed')",
                    (found_report_id,),
                )
                if match_id:
                    match_row = db.execute("SELECT lost_report_id FROM matches WHERE id = ?", (match_id,)).fetchone()
                    if match_row:
                        db.execute(
                            "UPDATE reports SET lifecycle_status = 'Awaiting moderator review' WHERE id = ? AND lifecycle_status NOT IN ('Ready for handoff', 'Returned', 'Closed')",
                            (match_row["lost_report_id"],),
                        )
                db.commit()
                submitted_claim = True

        return render_template(
            "verify.html",
            item=public_item,
            match_id=match_id,
            errors=errors,
            form_values=form_values,
            submitted_claim=submitted_claim,
        )

    @app.route("/moderator")
    def moderator_dashboard():
        role = session.get("demo_role", "reporter")
        if role != "moderator":
            return render_template("moderator.html", authorized_demo=False)

        db = get_db()
        claim_rows = db.execute("SELECT * FROM claims ORDER BY CASE decision WHEN 'pending' THEN 0 WHEN 'needs_info' THEN 1 ELSE 2 END, id DESC").fetchall()
        claims_enriched: list[dict[str, Any]] = []
        for c in claim_rows:
            c_dict = dict(c)
            found_r = dict(db.execute("SELECT * FROM reports WHERE id = ?", (c_dict["found_report_id"],)).fetchone())
            expected_qs = [
                dict(q)
                for q in db.execute(
                    "SELECT question, expected_answer FROM verification_questions WHERE found_report_id = ? ORDER BY id ASC",
                    (c_dict["found_report_id"],),
                ).fetchall()
            ]
            claimant_answers = json.loads(c_dict["answers_json"])
            match_info = None
            if c_dict["match_id"]:
                m = db.execute("SELECT * FROM matches WHERE id = ?", (c_dict["match_id"],)).fetchone()
                if m:
                    m_dict = dict(m)
                    lost_r = db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["lost_report_id"],)).fetchone()
                    match_info = {
                        "id": m_dict["id"],
                        "score": m_dict["score"],
                        "confidence": m_dict["confidence"],
                        "match_status": m_dict["match_status"],
                        "explanation": m_dict["explanation"],
                        "lost_report": dict(lost_r) if lost_r else None,
                    }

            claims_enriched.append(
                {
                    "claim": c_dict,
                    "found_report": found_r,
                    "expected_qs": expected_qs,
                    "claimant_answers": claimant_answers,
                    "match_info": match_info,
                }
            )

        all_reports = [dict(r) for r in db.execute("SELECT * FROM reports ORDER BY id DESC").fetchall()]
        flag_rows = [
            dict(r)
            for r in db.execute(
                """
                SELECT mr.*, rep.report_code, rep.item_name, rep.report_type
                FROM moderation_requests mr
                JOIN reports rep ON rep.id = mr.report_id
                ORDER BY CASE mr.status WHEN 'open' THEN 0 ELSE 1 END, mr.id DESC
                """
            ).fetchall()
        ]
        all_matches = []
        for m in db.execute("SELECT * FROM matches ORDER BY id DESC").fetchall():
            m_dict = dict(m)
            m_dict["reasons"] = json.loads(m_dict["reasons_json"])
            lost_r = db.execute("SELECT id, report_code, item_name FROM reports WHERE id = ?", (m_dict["lost_report_id"],)).fetchone()
            found_r = db.execute("SELECT id, report_code, item_name FROM reports WHERE id = ?", (m_dict["found_report_id"],)).fetchone()
            if lost_r and found_r:
                m_dict["lost_report"] = dict(lost_r)
                m_dict["found_report"] = dict(found_r)
                all_matches.append(m_dict)

        return render_template(
            "moderator.html",
            authorized_demo=True,
            claims=claims_enriched,
            reports=all_reports,
            flags=flag_rows,
            matches=all_matches,
        )

    @app.route("/moderator/claims/<int:claim_id>", methods=["POST"])
    def moderator_decide_claim(claim_id: int):
        if session.get("demo_role") != "moderator":
            abort(403)
        db = get_db()
        claim = db.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if not claim:
            abort(404)

        action = request.form.get("action", "")
        mod_note = normalize_text(request.form.get("moderator_note"), 400)
        handoff_note = normalize_text(request.form.get("public_handoff_note"), 200)

        if action not in ("approve", "reject", "needs_info", "mark_returned"):
            flash("Invalid claim moderation action.", "error")
            return redirect(url_for("moderator_dashboard"))

        found_id = claim["found_report_id"]
        match_id = claim["match_id"]
        lost_id = None
        if match_id:
            m_row = db.execute("SELECT lost_report_id FROM matches WHERE id = ?", (match_id,)).fetchone()
            if m_row:
                lost_id = m_row["lost_report_id"]

        if action == "approve":
            db.execute(
                "UPDATE claims SET decision = 'approved', moderator_note = ?, reviewed_at = ? WHERE id = ?",
                (mod_note, utc_now_iso(), claim_id),
            )
            if match_id:
                db.execute("UPDATE matches SET match_status = 'verified', updated_at = ? WHERE id = ?", (utc_now_iso(), match_id))
            handoff_text = handoff_note or "Claim approved by moderator. Coordinate safe pickup through the campus lost-and-found desk."
            for rid in [r for r in (found_id, lost_id) if r]:
                db.execute(
                    "UPDATE reports SET lifecycle_status = 'Ready for handoff', public_handoff_note = ? WHERE id = ?",
                    (handoff_text, rid),
                )
            flash("Claim approved and marked Ready for handoff.", "success")

        elif action == "mark_returned":
            db.execute(
                "UPDATE claims SET decision = 'approved', moderator_note = ?, reviewed_at = ? WHERE id = ?",
                (mod_note, utc_now_iso(), claim_id),
            )
            if match_id:
                db.execute("UPDATE matches SET match_status = 'verified', updated_at = ? WHERE id = ?", (utc_now_iso(), match_id))
            handoff_text = handoff_note or "Returned via moderated campus handoff."
            for rid in [r for r in (found_id, lost_id) if r]:
                db.execute(
                    "UPDATE reports SET lifecycle_status = 'Returned', public_handoff_note = ? WHERE id = ?",
                    (handoff_text, rid),
                )
            flash("Return completed and marked Returned.", "success")

        elif action == "reject":
            db.execute(
                "UPDATE claims SET decision = 'rejected', moderator_note = ?, reviewed_at = ? WHERE id = ?",
                (mod_note, utc_now_iso(), claim_id),
            )
            if match_id:
                db.execute("UPDATE matches SET match_status = 'rejected', updated_at = ? WHERE id = ?", (utc_now_iso(), match_id))
            for rid in [r for r in (found_id, lost_id) if r]:
                db.execute(
                    "UPDATE reports SET lifecycle_status = 'Open' WHERE id = ? AND lifecycle_status = 'Awaiting moderator review'",
                    (rid,),
                )
            flash("Claim rejected and match lead dismissed.", "info")

        elif action == "needs_info":
            db.execute(
                "UPDATE claims SET decision = 'needs_info', moderator_note = ?, reviewed_at = ? WHERE id = ?",
                (mod_note, utc_now_iso(), claim_id),
            )
            for rid in [r for r in (found_id, lost_id) if r]:
                db.execute(
                    "UPDATE reports SET lifecycle_status = 'Awaiting claimant response' WHERE id = ?",
                    (rid,),
                )
            flash("Status updated to Awaiting claimant response.", "info")

        db.commit()
        return redirect(url_for("moderator_dashboard"))

    @app.route("/moderator/reports/<int:report_id>/status", methods=["POST"])
    def moderator_update_report(report_id: int):
        if session.get("demo_role") != "moderator":
            abort(403)
        db = get_db()
        row = db.execute("SELECT id FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not row:
            abort(404)

        new_status = request.form.get("lifecycle_status", "")
        internal_note = normalize_text(request.form.get("internal_moderator_note"), 400)
        handoff_note = normalize_text(request.form.get("public_handoff_note"), 200)

        if new_status not in LIFECYCLE_STATUSES:
            flash("Invalid lifecycle status selected.", "error")
            return redirect(url_for("moderator_dashboard"))

        db.execute(
            """
            UPDATE reports
            SET lifecycle_status = ?, internal_moderator_note = ?, public_handoff_note = ?
            WHERE id = ?
            """,
            (new_status, internal_note, handoff_note, report_id),
        )
        db.commit()
        flash(f"Report status updated to {new_status}.", "success")
        return redirect(url_for("moderator_dashboard"))

    @app.route("/moderator/flags/<int:flag_id>", methods=["POST"])
    def moderator_resolve_flag(flag_id: int):
        if session.get("demo_role") != "moderator":
            abort(403)
        db = get_db()
        flag = db.execute("SELECT * FROM moderation_requests WHERE id = ?", (flag_id,)).fetchone()
        if not flag:
            abort(404)

        action = request.form.get("action", "resolved")
        note = normalize_text(request.form.get("moderator_note"), 300)
        if action == "close_report":
            db.execute("UPDATE reports SET lifecycle_status = 'Closed' WHERE id = ?", (flag["report_id"],))
            db.execute(
                "UPDATE moderation_requests SET status = 'resolved', moderator_note = ? WHERE id = ?",
                (note or "Report closed by moderator.", flag_id),
            )
            flash("Moderation request resolved and report marked Closed.", "success")
        elif action in ("resolved", "dismissed"):
            db.execute(
                "UPDATE moderation_requests SET status = ?, moderator_note = ? WHERE id = ?",
                (action, note, flag_id),
            )
            flash(f"Moderation request marked {action}.", "info")
        db.commit()
        return redirect(url_for("moderator_dashboard"))

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        safe = os.path.basename(filename)
        if safe != filename:
            abort(404)
        return send_from_directory(app.config["UPLOAD_FOLDER"], safe)

    @app.route("/api/public/reports")
    def api_public_reports():
        rows, _ = _query_public_reports(request.args)
        return jsonify({"reports": rows})

    @app.route("/api/public/matches")
    def api_public_matches():
        db = get_db()
        match_rows = db.execute(
            "SELECT * FROM matches WHERE match_status != 'rejected' ORDER BY score DESC"
        ).fetchall()
        results = []
        for m in match_rows:
            m_dict = dict(m)
            m_dict["reasons"] = json.loads(m_dict["reasons_json"])
            lost_r = db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["lost_report_id"],)).fetchone()
            found_r = db.execute("SELECT * FROM reports WHERE id = ?", (m_dict["found_report_id"],)).fetchone()
            if lost_r and found_r:
                results.append(to_public_match(m_dict, dict(lost_r), dict(found_r)))
        return jsonify({"matches": results})

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("error.html", code=403, title="Demo Moderator Role Required", message="Switch to the Demo Moderator role in the top bar to view moderator-only workflows."), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("error.html", code=404, title="Page or Report Not Found", message="We couldn't find the requested report or page."), 404

    @app.errorhandler(413)
    def too_large(_err):
        return render_template("error.html", code=413, title="Uploaded File Too Large", message="Uploaded images must be 2 MB or smaller."), 413

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=int(os.environ.get("PORT", "5050")))

