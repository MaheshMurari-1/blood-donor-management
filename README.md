# HemaCare — Blood Donor & Blood Bank Management System

A self-contained, full-stack **Blood Donor Management & Blood Bank Inventory System** built with Python 3.11+ standard library, SQLite (ACID `BEGIN IMMEDIATE` transactions + WAL mode), and a responsive zero-dependency HTML/CSS/JavaScript web dashboard.

## Features

- **Operations Dashboard**: Real-time KPIs, 8-group ABO/Rh stock health matrix (`Healthy` / `Low` / `Critical`), open urgent hospital requests, expiring-within-7-days alerts, and activity feed.
- **Donor Registry & Automated Clinical Eligibility Engine**:
  - Evaluates age (`18–65`), minimum weight (`>= 50 kg`), hemoglobin (`>= 12.5 g/dL`), minimum 56-day inter-donation interval, and active medical deferrals.
  - Displays exact deferral reasons and next eligible date per donor.
- **Donation Recording & Bag Lifecycle**:
  - Prevents donations from ineligible donors or cancelled camps.
  - Automatically generates a tracked blood unit (`BAG-YYYY-XXXX`) with component-specific shelf life (`Whole Blood`: 35 days, `Packed RBC`: 42 days, `Platelets`: 5 days, `Fresh Frozen Plasma`: 365 days).
  - Enforces lab screening workflow (`Pending` -> `Cleared` or `Reactive`), permanently quarantining/discarding reactive units.
- **ABO/Rh Compatibility Matcher & FEFO Allocation**:
  - Component-aware compatibility rules (RBC/Whole Blood rules vs. Fresh Frozen Plasma ABO rules).
  - Ranks available, cleared, non-expired units by **exact blood group match first, then FEFO (First-Expiring, First-Out)**.
  - Atomically issues selected units inside SQLite `BEGIN IMMEDIATE` transactions to prevent double-allocation.
- **Donation Camps & Drives**: Schedule community drives and track collected units against target goals.
- **Role-Based Staff Authentication & Audit Trail**:
  - PBKDF2-HMAC-SHA256 salted password hashes and HMAC-SHA256 signed `HttpOnly` session cookies.
  - Roles: `admin`, `coordinator`, `technician`.
  - Complete audit log and one-click CSV exports (`donors`, `units`, `requests`, `donations`).

## Project Structure

```text
blood-donor-management/
├── pyproject.toml
├── README.md
├── run.py
├── src/
│   └── blood_donor_management/
│       ├── __init__.py
│       ├── __main__.py
│       ├── cli.py            # CLI commands: serve, seed, expire-check, stats
│       ├── config.py         # Runtime config & environment overrides
│       ├── database.py       # SQLite schema, WAL setup, transactions
│       ├── domain.py         # Eligibility rules, shelf-life, ABO/Rh compatibility
│       ├── repositories.py   # SQL data access layer
│       ├── security.py       # PBKDF2 hashing & signed session cookies
│       ├── seed.py           # Idempotent demo data seeder
│       ├── server.py         # ThreadingHTTPServer REST API & static files
│       ├── services.py       # Business workflows, validation, RBAC, CSV export
│       └── static/
│           ├── index.html
│           ├── styles.css
│           └── app.js
└── tests/
    ├── test_domain.py
    ├── test_services.py
    └── test_api.py
```

## Quick Start

No external packages are required — it runs directly on Python 3.11+:

```powershell
# Start the web server and seed sample data on first run
python run.py
```

Then open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser.

### Demo Staff Accounts (Seeded)

| Role | Username | Password | Capabilities |
| :--- | :--- | :--- | :--- |
| Administrator | `admin` | `Admin@2026` | Full access to all modules & controls |
| Coordinator | `coordinator` | `Coord@2026` | Donors, donations, camps, requests, FEFO issuance |
| Lab Technician | `tech` | `Tech@2026` | Donors, donations, lab screening clearance/quarantine |

### CLI Commands

```powershell
# Seed sample data without starting the web server
python run.py seed

# Start server on a custom port/database
python run.py --db ./data/custom.db serve --host 127.0.0.1 --port 9000 --seed

# Print stock & donor summary in the terminal
python run.py stats

# Run expiry scan across inventory
python run.py expire-check
```

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
