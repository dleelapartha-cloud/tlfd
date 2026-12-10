# The Lost & Found Detective

A student demonstration web application for trustworthy, privacy-preserving campus and venue lost-and-found recovery.

> **Prototype Honesty Notice:** This application uses fictional sample records, local SQLite storage, and a deterministic local matching algorithm. The **Demo Role Switcher** is for demonstration only and **does not provide real authentication or account security**. No external AI API, image recognition model, email service, or Google/Firebase service is active in this demo.

---

## Features & End-to-End Flow

1. **Home / Dashboard (`/`):** Service overview, primary *"I lost something"* and *"I found something"* actions, live counts from local SQLite, and a 4-step workflow summary.
2. **Lost-Item Report Intake (`/report/lost`):** Minimal structured form with field validation, optional safe image upload (PNG/JPG/WebP, max 2 MB, magic-byte checked), and optional private contact method.
3. **Found-Item Report Intake (`/report/found`):** Collects public details while reminding finders to withhold distinctive clues, plus one or more **private ownership-verification questions and expected answers** and private finder/desk contact info.
4. **Browsable Public Report List (`/reports`):** Keyword search plus filters for report type (`Lost` / `Found`), category, campus/venue area, lifecycle status, and date range—never exposing private clues, expected answers, or contact details.
5. **Deterministic, Explainable Matching (`/matches`):** Evaluates category match, normalized title similarity, description keyword overlap, approximate date/time proximity, campus zone proximity, and optional photo presence (supporting signal only—no visual AI). Displays confidence bands (`High`, `Medium`, `Low`), structured reasons, and a plain-English summary strictly labeled as a **suggested lead**, never verified ownership.
6. **Private Ownership Verification (`/verify/<found_report_id>`):** Displays only public item details and the finder's question prompts (never expected answers). Routes claimant responses to `Awaiting moderator review` without auto-confirming ownership.
7. **Demo-Only Moderator Review & Return Coordination (`/moderator`):** Allows switching to the demo moderator role to inspect expected answers alongside claimant responses, approve/reject/request more info on claims, resolve removal/privacy flags, record hidden internal notes, and update lifecycle statuses (`Open`, `Possible match`, `Awaiting claimant response`, `Awaiting moderator review`, `Ready for handoff`, `Returned`, `Closed`).

---

## Tech Stack

- **Backend:** Python 3.13 + Flask 3.1.3 + SQLite (`sqlite3`)
- **Frontend:** Server-rendered Jinja2 HTML templates (auto-escaped for XSS safety), responsive CSS, and progressive-enhancement vanilla JavaScript
- **Testing:** Python `unittest` (`tests/test_app.py`)

---

## Local Setup & Run Commands

1. (Optional) Create and activate a virtual environment, then install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
   *(If `Flask` and `python-dotenv` are already installed in your Python environment, you can run directly with `python3`.)*

2. (Optional) Copy `.env.example` to `.env` if you want to customize `FLASK_SECRET_KEY` or `LOST_FOUND_DB_PATH`:
   ```bash
   cp .env.example .env
   ```

3. Start the application:
   ```bash
   python3 app.py
   ```
   By default it runs at `http://127.0.0.1:5050` (set `PORT` to override). On first startup, it creates `instance/lost_found.db` and seeds fictional campus sample data.

---

## Running Tests & Checks

Run the full automated test suite:
```bash
python3 -m unittest discover -s tests -v
```

Run Python syntax compilation check:
```bash
python3 -m py_compile app.py detective/*.py tests/*.py
```

---

## Privacy, Security & Demo Limitations

- **Server-side secret separation:** Expected verification answers, claimant answers, private contact details, and internal moderator notes live in SQLite on the server and are omitted by `detective/privacy.py` from public HTML views and `/api/public/*` JSON endpoints.
- **Demo role switcher limitation:** Role switching uses a signed Flask session cookie (`demo_role`) without login credentials so reviewers can explore Reporter, Finder, Claimant, and Moderator screens. Before any real-world deployment, replace this with real authentication (e.g., campus SSO or Firebase Auth) and server-side RBAC.
- **No automated notifications:** Return coordination updates appear in the app's lifecycle status and generic public handoff messages; no email/SMS service is wired up.

---

## Optional Google / Firebase Integration Path (Not Active)

No Google or Firebase credentials are configured in this workspace. To evolve this prototype into a multi-user cloud deployment:

1. **Firebase Authentication:** Require university-domain sign-in for moderators and authenticated sessions for reporters/claimants instead of the demo role switcher.
2. **Cloud Firestore + Security Rules:** Store public report projections in a `public_reports` collection and place `private_contact`, `verification_questions.expected_answer`, `claims`, and `internal_moderator_note` in restricted subcollections readable only by authenticated staff/moderator custom claims (`request.auth.token.moderator == true`).
3. **Cloud Storage for Firebase:** Store optional item photos with strict MIME/size rules and signed/moderated access.
4. Keep client config values out of hardcoded source and configure environment variables listed in `.env.example`.

