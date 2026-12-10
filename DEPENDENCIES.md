# Software Dependencies Inventory (SRS LG-4)

All libraries and front-end assets used by UniRide are free and open-source:

| Package / Asset | Version | Purpose | License |
|---|---|---|---|
| Python | 3.13.x | Application runtime | PSF License |
| Django | 5.2 LTS (`>=5.2,<5.3`) | Web framework, ORM, auth, CSRF, templates, migrations | BSD-3-Clause |
| psycopg (`psycopg[binary]`) | 3.3.x | PostgreSQL adapter with `SELECT ... FOR UPDATE` support | LGPL-3.0 |
| python-dotenv | 1.2.x | Environment variable loading from `.env` (`SEC-6`) | BSD-3-Clause |
| WhiteNoise | 6.12.x | Serving static assets cleanly under WSGI / Vercel | MIT |
| pytest & pytest-django | 9.2.x / 4.14.x | Automated unit, RBAC, and concurrency test runner (`QA-7`) | MIT |
| Bootstrap | 5.3.3 (bundled locally in `static/vendor/bootstrap/`) | Responsive UI grid and accessible components (`360px` to desktop) | MIT |
| Bootstrap Icons | 1.11.3 (bundled locally in `static/vendor/bootstrap-icons/`) | Accessible UI icons paired with text status labels | MIT |
