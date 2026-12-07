# CAIPSD Intern Operations Platform

A Django application for team membership, intern profiles, availability, task allocation, assignments, notifications, and audit history. The product scope and policy defaults are documented in `DOC/CAIPSD_Intern_Platform_Complete_Plan_A_to_Z.pdf`.

## Local development

Python 3.12 is recommended. SQLite is the local default; set `DATABASE_URL` to switch to PostgreSQL. From this directory:

1. Create and activate a virtual environment: `python3 -m venv .venv` and `source .venv/bin/activate`.
2. Install dependencies: `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env` and set a random local `DJANGO_SECRET_KEY`.
4. Apply migrations: `python manage.py migrate`.
5. Create an admin: `python manage.py createsuperuser` (email is the login identifier).
6. Run checks and tests: `python manage.py check` and `pytest`.
7. Start the server: `python manage.py runserver`.

The first screen is at `/`, sign-in at `/accounts/login/`, and Django administration at `/admin/`.

Run `python manage.py seed_demo_data` to create local-only admin, four team leads, and 3–5 interns under each lead, plus realistic team skills, tasks, offers, and assignments. It generates fresh passwords and writes them to `~/.config/caipsd/demo_credentials.txt` outside the repository with owner-only permissions, so credentials cannot be pushed to GitHub. Each run resets demo lead passwords and creates fresh intern passwords as needed. Never use these accounts in production.

## Deployment notes

Set `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=false`, `DJANGO_ALLOWED_HOSTS`, and a PostgreSQL `DATABASE_URL` in the hosting provider's secret environment. Run `python manage.py migrate` and `python manage.py collectstatic --noinput` as release steps; serve the app with Gunicorn. HTTPS, secure cookies, HSTS, and WhiteNoise static assets are configured for non-debug mode. Confirm CAIPSD privacy, retention, working-hour, and hosting policies before onboarding real users.

## Project apps

`accounts`, `teams`, `interns`, `availability`, `tasks`, `allocation`, `assignments`, `notifications`, and `audit`. The MVP will be delivered in vertical, tested slices; allocation must never bypass hard availability, skill, or capacity constraints.
