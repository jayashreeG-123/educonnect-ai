# EduConnect AI – Parent Communication & Community Support System

A Flask + MySQL mini-project starter containing:
- Admin, teacher and volunteer accounts (volunteers require admin approval)
- Parent communication profiles including phone type, internet, WhatsApp, language, reading ability and physical-support need
- Student-to-parent linking and student directory with parent access information
- Explainable AI-style Admin Assistant with parent access analysis and channel recommendations
- Admin-controlled communication queue and communication status log (provider integration required for real sending)
- Transparent rule-based communication recommendations and priority
- Teacher/volunteer follow-up task assignment and status tracking
- Volunteer management
- Printable notices and PDF export
- Communication history
- Volunteer assignment notifications and admin completion notifications
- Summary analytics and reports

## 1. Requirements
- Python 3.10+
- MySQL Server (and MySQL Workbench, optional)
- A terminal / VS Code

## 2. Create database
1. Open MySQL Workbench.
2. If you already have the database, run `upgrade_existing_database.sql` first. It adds missing columns and new tables without deleting your existing records.
3. If creating a fresh database, run `schema.sql` instead.
4. Optional: run `seed_50_demo_parents.sql` to add 50 fictional parent profiles and link them to the first 50 students that do not already have a parent. Do not use this sample data as real family information.

## 3. Install Python packages
Open a terminal in this project folder:

```bash
python -m venv venv
# Windows:
venv\\Scripts\\activate
# macOS/Linux:
source venv/bin/activate

pip install -r requirements.txt
```

If `Flask-MySQLdb` fails to install on Windows, install the MySQL/MariaDB development dependencies or use a compatible Python version (3.10–3.12).

## 4. Configure database connection
Copy `.env.example` to `.env` and enter your own MySQL username and password. The shared project ZIP intentionally does not include a private `.env` file; never share database passwords.

Example:
```env
MYSQL_HOST=localhost
MYSQL_USER=root
MYSQL_PASSWORD=your_actual_password
MYSQL_DB=educonnect_ai
SECRET_KEY=use-a-long-random-value
```

## 5. Create the first admin
Run:
```bash
python app.py
```
Open `http://127.0.0.1:5000/setup-admin` and create the school admin account.
Then log in at `http://127.0.0.1:5000/login`.

Important: after creating the first admin, disable or remove the `/setup-admin` route from `app.py` before deployment.

## 6. Register users
- Teacher: register at `/register`; teacher accounts are active immediately in this demo.
- Volunteer: register at `/register`; volunteer accounts remain pending until approved in Admin → Volunteers.
- Admin: created through `/setup-admin`.

## 7. Suggested demo sequence
1. Log in as admin.
2. Add parent profiles with different phone/internet/reading preferences.
3. Add students and link them to parents.
4. Open Dashboard and Reports to see the analysis.
5. Register a volunteer in another browser/session, then approve them as admin.
6. Create follow-up tasks and assign teachers/volunteers.
7. Log in as the assigned user and update task status.
8. Create a notice and download its PDF.
9. Add communication history entries.

## 8. AI explanation for project viva
The Admin AI Assistant currently provides explainable, profile-based decision support rather than claiming to be a trained machine-learning model. It analyses phone type, internet access, WhatsApp availability, reading ability and preferred language, then recommends accessible channels. The admin reviews the recommendation and controls whether a contact request is added to the communication queue. Actual SMS, WhatsApp and voice calls require a provider API, credentials, consent and delivery callbacks; a queue entry is not proof of delivery.

## 9. Safety and limitations
- Use fictional data for demos.
- Obtain appropriate consent before collecting family contact details.
- Do not expose full parent records to volunteers. This starter keeps role-based page access basic; for a real deployment, implement per-task record-level access, CSRF protection, audit logging, password reset, rate limiting, HTTPS and stronger validation.
- PDF output uses a basic Helvetica font; Kannada/Hindi PDF font embedding must be added for correct local-language rendering.
- SMS/WhatsApp/voice-call sending is not connected to a provider. The Admin AI Assistant records contact requests and displays queue status; real sending and delivered/failed callbacks require a provider account and integration.
- This is a learning MVP, not production-ready software.
