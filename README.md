# UniRide: Ride-Share Hub (GIKI Ride-Share Hub)

A responsive Python / Django + Bootstrap 5 web application for coordinating campus rides between GIKI and major cities—built in accordance with the **Software Requirements Specification (SRS v1.0, Group 12)**.

## Implemented SRS Features (F1–F10)

- **F1 — Role-Based Auth & Account Security:** Email/password signup & login (`Traveler`, `Provider`, or dual roles), salted PBKDF2 hashing, 5-attempts-in-15m temporary lockout, 2-hour inactivity session expiration, disabled-account termination, self-service profile/password updates, and LG-3 account anonymization/deletion.
- **F2 — Community Identity Verification ("GIKI Verified"):** Provider verification requests without collecting ID scans or registration numbers (`SEC-7`), admin review queue, clickable `"GIKI Verified"` badge clarifying identity-only verification (`SR-2`, `BR-12`), optional timed `@giki.edu.pk` link verification, and immediate listing removal on revocation.
- **F3 — Contextual Ride Discovery & Persistent Filtering ("Join a Ride"):** Filter by campus pickup point (`GIKI Main Gate`, `Academic Block`, `Hostels`, or custom location), origin, destination, date/time (PKT), max price (`Rs. / seat`), and full-ride visibility; sort by earliest departure or lowest price; 20 rides/page pagination; persistent session filter retention across navigation; `"Clear filters"`.
- **F4 — Multi-Listing Ride Management ("Post a Ride"):** Verified providers can create, amend, and cancel multiple listings (`Active`, `Full`, `Cancelled`, `Completed`). Capacity cannot drop below confirmed seats (`BR-7`), schedule/pickup edits archive old details and notify affected travelers, and expired rides auto-complete (`BR-10`).
- **F5 — Transactional Seat Booking & Concurrency Control:** Idempotent `"Request to Book"` guarded by database partial unique constraints (`DB-2`), atomic Accept/Reject using `SELECT ... FOR UPDATE` row-level locking (`DB-3`) and 5-second PostgreSQL `lock_timeout` (`PR-6`), zero overbooking (`QA-1`), and mandatory reason when provider cancels a confirmed booking.
- **F6 — Per-Seat Pricing & Agreed-Fare Records:** Whole-PKR `"Rs. X / seat"` display, live total calculation, locked agreed fares on confirmed bookings, and explicit traveler approval workflow (`FareAgreementRecord`) for any proposed fare adjustment (`BR-8`).
- **F7 — Contextual Ride-Linked Messaging:** Private server-authorized `(ride, traveler)` threads, provider broadcasts to confirmed passengers, read-only lock when Cancelled/Completed, user blocking, message/user reporting, XSS output escaping, and ~30s polling (`TBD-2`).
- **F8 — In-App Schedule Notifications:** Instant in-app alerts on booking requests/decisions, cancellations, schedule edits (with old & new values), messages, and moderation actions; live navbar unread count badge; mark single/all read.
- **F9 — Administrative Moderation Console:** Verification queue, Reports queue (with surrounding thread context for message reports), user/ride search and enable/disable controls (ending active sessions), and an append-only immutable `AuditLog`.
- **F10 — Manual Payment-Status Marker:** Offline-only settlement tracking (`Paid` / `Unpaid`) labeled strictly as `"Recorded by provider"`.

## Local Setup (Windows / Linux / macOS)

### 1. Prerequisites
- Python 3.11+ (tested on Python 3.13.2)
- PostgreSQL 14+ (recommended for production/demo row-level locking; SQLite fallback also supported out of the box)

### 2. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Configure Environment Variables (`.env`)
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
To run with **PostgreSQL 14+/18** (SRS primary database):
1. Create a database named `uniride` in PostgreSQL (`CREATE DATABASE uniride;`).
2. In `.env`, set:
   ```ini
   DB_ENGINE=postgresql
   POSTGRES_DB=uniride
   POSTGRES_USER=postgres
   POSTGRES_PASSWORD=your_postgres_password
   POSTGRES_HOST=localhost
   POSTGRES_PORT=5432
   ```
To run immediately with zero external DB setup, leave `DB_ENGINE=sqlite` in `.env`.

### 4. Apply Migrations & Seed Synthetic Pilot Data
```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
```

### 5. Run the Development Server
```powershell
.\.venv\Scripts\python.exe manage.py runserver
```
Open http://127.0.0.1:8000/ in Chrome, Firefox, Edge, or Safari (responsive from `360px` mobile to desktop).

### Synthetic Demo Credentials (`seed_demo`)
| Role | Email | Password |
|---|---|---|
| Administrator | `admin@uniride.local` | `AdminPass123!` |
| Verified Carpool Provider | `hamza.provider@giki.edu.pk` | `DemoPass123!` |
| Verified Van Provider | `topi.express@giki.edu.pk` | `DemoPass123!` |
| Pending Provider | `sara.pending@giki.edu.pk` | `DemoPass123!` |
| Traveler 1 | `ayesha.traveler@giki.edu.pk` | `DemoPass123!` |
| Traveler 2 | `zain.traveler@giki.edu.pk` | `DemoPass123!` |

To create an additional administrator account from the server CLI:
```powershell
.\.venv\Scripts\python.exe manage.py create_admin --email mod@giki.edu.pk --name "Campus Admin" --password "StrongPassword123!"
```

## Running Automated & Concurrency Tests (QA-6, QA-7)
Run all unit, RBAC, business-rule (`BR-1`..`BR-12`), idempotency, and multithreaded concurrency tests with one command:
```powershell
.\.venv\Scripts\pytest.exe
```

## Database Backup & Restore Verification (DB-5, QA-5)
See [scripts/backup_db.ps1](scripts/backup_db.ps1) for local backup creation and restore verification (store backups outside the Git repository).

## Non-Endorsement & Privacy Notice (LG-1..LG-5, SEC-7)
UniRide is a student software engineering project for ride coordination only and is **not** officially endorsed by GIKI. No ID cards, student registration numbers, personal phone numbers, or financial/card details are collected or stored.
