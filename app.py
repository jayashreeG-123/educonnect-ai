import requests
import os
from datetime import datetime, date
from functools import wraps
from io import BytesIO

from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, session, send_file
)
from flask_mysqldb import MySQL
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def translate_notice(title, body, language):

    language_codes = {
        "English": "en",
        "Kannada": "kn",
        "Hindi": "hi"
    }

    if language not in language_codes:
        raise ValueError("Unsupported language")

    if language == "English":
        return title, body

    target = language_codes[language]

    def translate_text(text):
        url = "https://api.mymemory.translated.net/get"

        params = {
            "q": text,
            "langpair": f"en|{target}"
        }

        response = requests.get(
            url,
            params=params,
            timeout=20
        )

        response.raise_for_status()
        data = response.json()

        if data.get("responseStatus") != 200:
            raise Exception(data.get("responseDetails", "Translation failed"))

        return data["responseData"]["translatedText"]

    translated_title = translate_text(title)
    translated_body = translate_text(body)

    return translated_title, translated_body


# --------------------------------------------------
# APP CONFIGURATION
# --------------------------------------------------

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-key")

app.config["MYSQL_HOST"] = os.getenv("MYSQL_HOST", "localhost")
app.config["MYSQL_USER"] = os.getenv("MYSQL_USER", "root")
app.config["MYSQL_PASSWORD"] = os.getenv("MYSQL_PASSWORD", "")
app.config["MYSQL_DB"] = os.getenv("MYSQL_DB", "educonnect_ai")
app.config["MYSQL_CURSORCLASS"] = "DictCursor"

mysql = MySQL(app)


# --------------------------------------------------
# DATABASE HELPER
# --------------------------------------------------

def query(sql, args=None, one=False, commit=False):
    cur = mysql.connection.cursor()

    try:
        cur.execute(sql, args or ())

        if commit:
            mysql.connection.commit()

        result = cur.fetchone() if one else cur.fetchall()
        return result

    except Exception:
        if commit:
            mysql.connection.rollback()
        raise

    finally:
        cur.close()


# --------------------------------------------------
# LOGIN AND ROLE PROTECTION
# --------------------------------------------------

def login_required(role=None):

    def decorator(fn):

        @wraps(fn)
        def wrapper(*args, **kwargs):

            if "user_id" not in session:
                return redirect(url_for("login"))

            if role and session.get("role") not in (role, "admin"):
                flash("You do not have permission to access that page.", "danger")
                return redirect(url_for("dashboard"))

            return fn(*args, **kwargs)

        return wrapper

    return decorator


# --------------------------------------------------
# HOME
# --------------------------------------------------

@app.route("/")
def home():

    if "user_id" in session:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))


# --------------------------------------------------
# REGISTRATION
# --------------------------------------------------

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        role = request.form["role"]

        if role not in ("teacher", "volunteer"):
            flash("Choose a valid account type.", "danger")
            return redirect(url_for("register"))

        if not name or not email or not password:
            flash("Please fill all required fields.", "danger")
            return redirect(url_for("register"))

        exists = query(
            "SELECT id FROM users WHERE email=%s",
            (email,),
            one=True
        )

        if exists:
            flash("Email already registered.", "warning")
            return redirect(url_for("register"))

        status = "pending" if role == "volunteer" else "active"

        query("""
            INSERT INTO users
            (name, email, password_hash, role, status)
            VALUES (%s, %s, %s, %s, %s)
        """, (
            name,
            email,
            generate_password_hash(password),
            role,
            status
        ), commit=True)

        if role == "volunteer":
            flash(
                "Registration submitted. Admin approval is required.",
                "success"
            )
        else:
            flash("Registration successful. Please log in.", "success")

        return redirect(url_for("login"))

    return render_template("register.html")


# --------------------------------------------------
# LOGIN
# --------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form["email"].strip().lower()
        password = request.form["password"]

        user = query(
            "SELECT * FROM users WHERE email=%s",
            (email,),
            one=True
        )

        if user and check_password_hash(user["password_hash"], password):

            if user["status"] != "active":
                flash(
                    "Your account is pending approval or inactive. Contact admin.",
                    "warning"
                )
                return redirect(url_for("login"))

            session.clear()

            session.update(
                user_id=user["id"],
                name=user["name"],
                role=user["role"]
            )

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "danger")

    return render_template("login.html")


# --------------------------------------------------
# LOGOUT
# --------------------------------------------------

@app.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("login"))


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@app.route("/dashboard")
@login_required()
def dashboard():

    if session.get("role") == "volunteer":
        return redirect(url_for("tasks"))

    stats = {
        "students": query(
            "SELECT COUNT(*) n FROM students", one=True
        )["n"],

        "parents": query(
            "SELECT COUNT(*) n FROM parents", one=True
        )["n"],

        "teachers": query("""
            SELECT COUNT(*) n FROM users
            WHERE role='teacher' AND status='active'
        """, one=True)["n"],

        "volunteers": query("""
            SELECT COUNT(*) n FROM users
            WHERE role='volunteer' AND status='active'
        """, one=True)["n"],

        "offline": query("""
            SELECT COUNT(*) n FROM parents
            WHERE phone_type='none'
            OR reading_ability='cannot_read'
        """, one=True)["n"],

        "pending": query("""
            SELECT COUNT(*) n FROM followups
            WHERE status='pending'
        """, one=True)["n"]
    }

    analysis = query("""
        SELECT recommended_method, COUNT(*) total
        FROM parents
        GROUP BY recommended_method
    """)

    recent = query("""
        SELECT f.id, s.student_name, f.task_type,
               f.status, u.name assignee
        FROM followups f
        JOIN students s ON s.id=f.student_id
        LEFT JOIN users u ON u.id=f.assigned_to
        ORDER BY f.created_at DESC
        LIMIT 6
    """)

    return render_template(
        "dashboard.html",
        stats=stats,
        analysis=analysis,
        recent=recent
    )


# --------------------------------------------------
# ADMIN AI ASSISTANT (explainable decision support)
# --------------------------------------------------



@app.route("/admin-ai", methods=["GET", "POST"])
@login_required("admin")
def admin_ai():
    """Summarise parent access needs and prepare a reviewable contact plan.

    This is an explainable AI-style rules assistant. It does not claim to send
    messages; provider delivery is tracked separately in communication_queue.
    """

    if request.method == "POST":
        enabled = 1 if request.form.get("dispatch_enabled") == "1" else 0

        query("""
            INSERT INTO communication_settings
                (id, dispatch_enabled, updated_by)
            VALUES (1, %s, %s)
            ON DUPLICATE KEY UPDATE
                dispatch_enabled=VALUES(dispatch_enabled),
                updated_by=VALUES(updated_by),
                updated_at=NOW()
        """, (enabled, session["user_id"]), commit=True)

        flash("Communication control preference saved.", "success")
        return redirect(url_for("admin_ai"))

    setting = query(
        "SELECT * FROM communication_settings WHERE id=1",
        one=True
    )

    if not setting:
        query("""
            INSERT INTO communication_settings (id, dispatch_enabled)
            VALUES (1, 0)
        """, commit=True)

        setting = query(
            "SELECT * FROM communication_settings WHERE id=1",
            one=True
        )

    insights = query("""
        SELECT
            p.id AS parent_id,
            p.parent_name,
            p.phone,
            p.phone_type,
            p.internet_access,
            p.whatsapp,
            p.reading_ability,
            p.preferred_language,
            p.preferred_method,
            p.recommended_method,
            p.priority,
            p.support_needed,
            p.support_type,
            GROUP_CONCAT(
                s.student_name
                ORDER BY s.student_name SEPARATOR ', '
            ) AS students
        FROM parents p
        LEFT JOIN students s ON s.parent_id = p.id
        GROUP BY p.id
        ORDER BY FIELD(p.priority, 'high', 'medium', 'low'),
                 p.parent_name
    """)

    summary = query("""
        SELECT
            COUNT(*) AS parents,
            SUM(phone_type='smartphone') AS smartphones,
            SUM(phone_type='basic') AS basic_phones,
            SUM(phone_type='none') AS no_phone,
            SUM(internet_access IN ('no','limited')) AS limited_internet,
            SUM(reading_ability='cannot_read') AS voice_support,
            SUM(support_needed=1) AS physical_support
        FROM parents
    """, one=True)

    queue = query("""
        SELECT
            q.*,
            p.parent_name,
            s.student_name
        FROM communication_queue q
        JOIN parents p ON p.id = q.parent_id
        LEFT JOIN students s ON s.id = q.student_id
        ORDER BY q.created_at DESC
        LIMIT 15
    """)

    # Advanced Communication Analytics
    queue_summary = query("""
        SELECT
            COUNT(*) AS total,
            SUM(status='queued') AS queued,
            SUM(status='held_for_approval') AS held,
            SUM(status='sent') AS sent,
            SUM(status='delivered') AS delivered,
            SUM(status='failed') AS failed,
            SUM(channel='sms') AS sms,
            SUM(channel='whatsapp') AS whatsapp,
            SUM(channel='voice_call') AS voice_call
        FROM communication_queue
    """, one=True)

    suggestions = []

    for row in insights:

        if row.get("phone_type") == "none":
            advice = (
                "Arrange printed notice and teacher/volunteer follow-up; "
                "no phone is recorded."
            )

        elif row.get("reading_ability") == "cannot_read":
            advice = (
                "Prefer a voice call in the parent's language; "
                "do not rely on text alone."
            )

        elif row.get("phone_type") == "basic":
            advice = (
                "Use SMS or a voice call; app-based communication "
                "may not be accessible."
            )

        elif (
            row.get("whatsapp") == "yes"
            and row.get("internet_access") == "yes"
        ):
            advice = (
                "WhatsApp is suitable; retain SMS/call as a fallback "
                "and verify delivery."
            )

        else:
            advice = (
                "Use the parent's selected channel and verify "
                "whether it was received."
            )

        suggestions.append({
            **row,
            "ai_advice": advice
        })

    return render_template(
        "admin_ai.html",
        summary=summary,
        suggestions=suggestions,
        setting=setting,
        queue=queue,
        queue_summary=queue_summary
    )


@app.route("/admin-ai/queue/<int:queue_id>/status", methods=["POST"])
@login_required("admin")
def update_communication_status(queue_id):

    status = request.form.get("status")

    if status not in ("sent", "delivered", "failed"):
        flash("Choose a valid delivery status.", "danger")
        return redirect(url_for("admin_ai"))

    exists = query("""
        SELECT id
        FROM communication_queue
        WHERE id=%s
    """, (queue_id,), one=True)

    if not exists:
        flash("Communication record not found.", "danger")
        return redirect(url_for("admin_ai"))

    note = request.form.get("provider_response", "").strip()

    query("""
        UPDATE communication_queue
        SET
            status=%s,
            provider_response=%s,
            updated_at=NOW()
        WHERE id=%s
    """, (
        status,
        note or "Status updated by admin",
        queue_id
    ), commit=True)

    flash(
        "Communication status updated. Use Delivered only when "
        "you have confirmation.",
        "success"
    )

    return redirect(url_for("admin_ai"))


@app.route("/admin-ai/queue", methods=["POST"])
@login_required("admin")
def queue_communication():

    parent_id = request.form.get("parent_id", type=int)
    channel = request.form.get("channel", "")
    message = request.form.get("message", "").strip()
    student_id = request.form.get("student_id", type=int) or None

    if (
        channel not in ("sms", "whatsapp", "voice_call")
        or not parent_id
        or not message
    ):
        flash("Choose a parent, channel and message.", "danger")
        return redirect(url_for("admin_ai"))

    parent = query("""
        SELECT id, phone_type, phone, whatsapp
        FROM parents
        WHERE id=%s
    """, (parent_id,), one=True)

    if not parent:
        flash("Parent not found.", "danger")
        return redirect(url_for("admin_ai"))

    if (
        channel == "whatsapp"
        and (
            parent["phone_type"] != "smartphone"
            or parent["whatsapp"] != "yes"
        )
    ):
        flash(
            "This parent profile is not marked as WhatsApp-capable. "
            "Choose SMS or voice call.",
            "warning"
        )
        return redirect(url_for("admin_ai"))

    setting = query("""
        SELECT dispatch_enabled
        FROM communication_settings
        WHERE id=1
    """, one=True)

    # Requests remain queued for review because no provider is configured.
    status = (
        "queued"
        if setting and setting["dispatch_enabled"]
        else "held_for_approval"
    )

    query("""
        INSERT INTO communication_queue
        (
            parent_id,
            student_id,
            created_by,
            channel,
            message_body,
            status,
            provider_response
        )
        VALUES (%s,%s,%s,%s,%s,%s,%s)
    """, (
        parent_id,
        student_id,
        session["user_id"],
        channel,
        message,
        status,
        "Provider integration not configured; no message was sent."
    ), commit=True)

    query("""
        INSERT INTO communication_history
            (student_id, performed_by, method, outcome, remarks)
        SELECT
            s.id,
            %s,
            %s,
            %s,
            %s
        FROM students s
        WHERE
            (%s IS NOT NULL AND s.id=%s)
            OR
            (%s IS NULL AND s.parent_id=%s)
        LIMIT 1
    """, (
        session["user_id"],
        channel,
        status,
        "Queued from Admin AI; provider delivery not yet confirmed.",
        student_id,
        student_id,
        student_id,
        parent_id
    ), commit=True)

    flash(
        "Communication request recorded. Delivery is not confirmed; "
        "connect a provider to send it.",
        "warning"
    )

    return redirect(url_for("admin_ai"))

# --------------------------------------------------
# PARENT COMMUNICATION
# --------------------------------------------------

@app.route("/parents", methods=["GET", "POST"])
@login_required("admin")
def parents():

    if request.method == "POST":

        f = request.form

        phone_type = f["phone_type"]
        internet = f["internet_access"]
        language = f["preferred_language"]
        whatsapp = f["whatsapp"]
        reading = f["reading_ability"]
        preference = f["preferred_method"]

        method, reason, priority = classify_parent(
            phone_type,
            internet,
            whatsapp,
            reading,
            preference
        )

        notes = f.get("notes", "")

        query("""
            INSERT INTO parents
            (
                parent_name, phone, email, phone_type,
                internet_access, preferred_language,
                whatsapp, reading_ability, preferred_method,
                recommended_method, priority, notes, support_needed, support_type
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            f["parent_name"],
            f["phone"],
            f["email"],
            phone_type,
            internet,
            language,
            whatsapp,
            reading,
            preference,
            method,
            priority,
            reason + ("; " + notes if notes else ""),
            1 if f.get("support_needed") == "yes" else 0,
            f.get("support_type", "") or None
        ), commit=True)

        flash(
            "Parent profile saved and communication recommendation generated.",
            "success"
        )

        return redirect(url_for("parents"))

    rows = query("""
        SELECT * FROM parents
        ORDER BY created_at DESC
    """)

    return render_template("parents.html", parents=rows)


def classify_parent(phone_type, internet, whatsapp, reading, preference):

    if phone_type == "none":
        return (
            "Printed notice + approved volunteer/teacher follow-up",
            "No personal phone recorded; offline support suggested",
            "high"
        )

    if reading == "cannot_read":
        return (
            "Voice call / IVR with language assistance",
            "Reading support selected; spoken communication suggested",
            "high"
        )

    if phone_type == "basic":
        return (
            "SMS / voice call",
            "Basic phone; use accessible non-app channels",
            "medium"
        )

    if whatsapp == "yes" and internet == "yes" and preference in ("whatsapp", "any"):
        return (
            "WhatsApp (with SMS fallback)",
            "WhatsApp and internet available; confirm delivery",
            "low"
        )

    if internet == "yes" and preference == "email":
        return (
            "Email (with SMS fallback)",
            "Email selected; confirm delivery",
            "low"
        )

    return (
        "SMS / phone call",
        "Use SMS or call according to parent preference",
        "medium"
    )


# --------------------------------------------------
# STUDENTS
# --------------------------------------------------

@app.route("/students", methods=["GET", "POST"])
@login_required()
def students():

    if request.method == "POST":

        if session.get("role") != "admin":
            flash("Only the admin can add students.", "danger")
            return redirect(url_for("students"))

        f = request.form

        query("""
            INSERT INTO students
            (student_name, class_name, section, parent_id, teacher_id)
            VALUES (%s, %s, %s, %s, %s)
        """, (
            f["student_name"],
            f["class_name"],
            f["section"],
            f["parent_id"] or None,
            f.get("teacher_id") or None
        ), commit=True)

        flash("Student added.", "success")

        return redirect(url_for("students"))

    if session.get("role") == "teacher":

        rows = query("""
            SELECT s.*, p.parent_name, p.phone, p.phone_type, p.internet_access,
                   p.whatsapp, p.preferred_language, p.recommended_method,
                   p.priority, p.support_needed, p.support_type
            FROM students s
            LEFT JOIN parents p ON p.id=s.parent_id
            WHERE s.teacher_id=%s
            ORDER BY s.created_at DESC
        """, (session["user_id"],))

    elif session.get("role") == "admin":

        rows = query("""
            SELECT s.*, p.parent_name, p.phone, p.phone_type, p.internet_access,
                   p.whatsapp, p.preferred_language, p.recommended_method,
                   p.priority, p.support_needed, p.support_type
            FROM students s
            LEFT JOIN parents p ON p.id=s.parent_id
            ORDER BY s.created_at DESC
        """)

    else:

        flash("You do not have permission to view students.", "danger")
        return redirect(url_for("dashboard"))

    parent_rows = query("""
        SELECT id, parent_name FROM parents ORDER BY parent_name
    """)
    teacher_rows = query("""
        SELECT id, name FROM users WHERE role='teacher' AND status='active' ORDER BY name
    """) if session.get("role") == "admin" else []

    return render_template("students.html", students=rows,
                           parents=parent_rows, teachers=teacher_rows)


# --------------------------------------------------
# PHYSICAL SUPPORT REQUESTS
# --------------------------------------------------

@app.route("/physical-support", methods=["GET", "POST"])
@login_required()
def physical_support():

    role = session.get("role")

    if request.method == "POST":

        if role not in ("teacher", "admin"):
            flash("You cannot submit this request.", "danger")
            return redirect(url_for("dashboard"))

        student_id = request.form.get("student_id")
        details = request.form.get("details", "").strip()

        if not student_id or not details:
            flash("Select a student and enter support details.", "danger")
            return redirect(url_for("physical_support"))

        # Check whether this student already has a request.
        existing = query("""
            SELECT id FROM physical_support_requests
            WHERE student_id=%s
        """, (student_id,), one=True)

        if existing:
            flash(
                "A physical support request already exists for this student.",
                "warning"
            )
            return redirect(url_for("physical_support"))

        # Teachers can request support only for their assigned students.
        if role == "teacher":

            student = query("""
                SELECT id FROM students
                WHERE id=%s AND teacher_id=%s
            """, (student_id, session["user_id"]), one=True)

            if not student:
                flash("You can request support only for your assigned students.", "danger")
                return redirect(url_for("physical_support"))

        else:

            student = query("""
                SELECT id FROM students WHERE id=%s
            """, (student_id,), one=True)

            if not student:
                flash("Student not found.", "danger")
                return redirect(url_for("physical_support"))

        query("""
            INSERT INTO physical_support_requests
            (student_id, requested_by, details, status)
            VALUES (%s, %s, %s, 'pending')
        """, (
            student_id,
            session["user_id"],
            details
        ), commit=True)

        flash("Physical support request submitted.", "success")

        return redirect(url_for("physical_support"))

    # Admin sees every request.
    if role == "admin":

        rows = query("""
            SELECT ps.*, s.student_name, s.class_name,
                   u.name AS requester
            FROM physical_support_requests ps
            JOIN students s ON s.id=ps.student_id
            LEFT JOIN users u ON u.id=ps.requested_by
            ORDER BY ps.created_at DESC
        """)

        students_list = query("""
            SELECT id, student_name, class_name
            FROM students
            ORDER BY student_name
        """)

    # Teacher sees only their own requests and assigned students.
    elif role == "teacher":

        rows = query("""
            SELECT ps.*, s.student_name, s.class_name
            FROM physical_support_requests ps
            JOIN students s ON s.id=ps.student_id
            WHERE ps.requested_by=%s
            ORDER BY ps.created_at DESC
        """, (session["user_id"],))

        students_list = query("""
            SELECT id, student_name, class_name
            FROM students
            WHERE teacher_id=%s
            ORDER BY student_name
        """, (session["user_id"],))

    else:

        flash("You do not have permission.", "danger")
        return redirect(url_for("dashboard"))

    return render_template(
        "physical_support.html",
        requests=rows,
        students=students_list
    )


# --------------------------------------------------
# ADMIN APPROVES OR REJECTS PHYSICAL SUPPORT
# --------------------------------------------------

@app.route(
    "/physical-support/<int:request_id>/<action>",
    methods=["POST"]
)
@login_required("admin")
def update_physical_support(request_id, action):

    if action not in ("approved", "rejected"):
        flash("Invalid action.", "danger")
        return redirect(url_for("physical_support"))

    existing = query("""
        SELECT id FROM physical_support_requests
        WHERE id=%s
    """, (request_id,), one=True)

    if not existing:
        flash("Physical support request not found.", "danger")
        return redirect(url_for("physical_support"))

    query("""
        UPDATE physical_support_requests
        SET status=%s,
            reviewed_by=%s,
            reviewed_at=NOW()
        WHERE id=%s
    """, (
        action,
        session["user_id"],
        request_id
    ), commit=True)

    flash("Physical support request " + action + ".", "success")

    return redirect(url_for("physical_support"))


# --------------------------------------------------
# TASK MANAGEMENT AND VOLUNTEER ASSIGNMENT
# --------------------------------------------------

@app.route("/tasks", methods=["GET", "POST"])
@login_required()
def tasks():

    role = session.get("role")

    # ADMIN CREATES TASKS
    if request.method == "POST":

        if role != "admin":
            flash("Only admin can assign tasks.", "danger")
            return redirect(url_for("tasks"))

        f = request.form

        student_id = f.get("student_id")
        assigned_to = f.get("assigned_to") or None
        task_type = f.get("task_type")
        details = f.get("details", "").strip()
        due_date = f.get("due_date") or None

        if not student_id or not task_type or not details:
            flash("Please complete all required task details.", "danger")
            return redirect(url_for("tasks"))

        student = query("""
            SELECT id FROM students WHERE id=%s
        """, (student_id,), one=True)

        if not student:
            flash("Selected student does not exist.", "danger")
            return redirect(url_for("tasks"))

        # Validate assigned staff.
        if assigned_to:

            staff_member = query("""
                SELECT id, role, status
                FROM users
                WHERE id=%s
            """, (assigned_to,), one=True)

            if not staff_member or staff_member["status"] != "active":
                flash("Select an active staff member.", "danger")
                return redirect(url_for("tasks"))

            if task_type == "home_visit" and staff_member["role"] != "volunteer":
                flash("Home visits must be assigned to a volunteer.", "danger")
                return redirect(url_for("tasks"))

            if task_type != "home_visit" and staff_member["role"] not in ("teacher", "volunteer"):
                flash("Invalid staff selection.", "danger")
                return redirect(url_for("tasks"))

        # Home visits require an approved physical-support request.
        if task_type == "home_visit":

            support = query("""
                SELECT id FROM physical_support_requests
                WHERE student_id=%s AND status='approved'
            """, (student_id,), one=True)

            if not support:
                flash(
                    "Approve the physical support request before assigning a home visit.",
                    "warning"
                )
                return redirect(url_for("tasks"))

            if not assigned_to:
                flash("Select a volunteer for the home visit.", "danger")
                return redirect(url_for("tasks"))

        query("""
            INSERT INTO followups
            (student_id, assigned_to, task_type, details, due_date, status)
            VALUES (%s, %s, %s, %s, %s, 'pending')
        """, (student_id, assigned_to, task_type, details, due_date), commit=True)
        new_task = query("SELECT LAST_INSERT_ID() AS id", one=True)
        if assigned_to:
            query("""
                INSERT INTO task_notifications (task_id, recipient_id, message)
                VALUES (%s, %s, %s)
            """, (new_task["id"], assigned_to,
                  "A physical-support task has been assigned to you." if task_type == "home_visit"
                  else "A new school follow-up task has been assigned to you."), commit=True)

        flash("Task assigned successfully. The assignee will see a notification on their task page.", "success")

        return redirect(url_for("tasks"))

    # VOLUNTEER: SHOW PHYSICAL-SUPPORT ASSIGNMENTS FROM volunteer_assignments
    if role == "volunteer":

        rows = query("""
            SELECT
                va.id AS id,
                va.id AS assignment_id,
                va.status AS status,
                va.status AS assignment_status,
                va.assigned_at,
                va.completed_at,
                va.completion_notes,
                ps.student_id,
                ps.details,
                s.student_name,
                s.class_name,
                s.section,
                u.name AS assignee
            FROM volunteer_assignments va
            JOIN physical_support_requests ps ON ps.id=va.request_id
            JOIN students s ON s.id=ps.student_id
            JOIN users u ON u.id=va.volunteer_id
            WHERE va.volunteer_id=%s
            ORDER BY va.assigned_at DESC
        """, (session["user_id"],))

        # Assignment records also appear as notifications, even if the
        # task_notifications table has no matching row.
        notifications = query("""
            SELECT
                va.id,
                CONCAT('A physical-support task has been assigned to you. Status: ',
                       va.status) AS message,
                va.assigned_at AS created_at,
                va.status AS task_status,
                s.student_name
            FROM volunteer_assignments va
            JOIN physical_support_requests ps ON ps.id=va.request_id
            JOIN students s ON s.id=ps.student_id
            WHERE va.volunteer_id=%s
            ORDER BY va.assigned_at DESC
            LIMIT 10
        """, (session["user_id"],))

        return render_template(
            "my_support.html",
            tasks=rows,
            notifications=notifications
        )

    # TEACHER: ASSIGNED AND UNASSIGNED TASKS
    elif role == "teacher":

        rows = query("""
            SELECT
                f.*,
                s.student_name,
                s.class_name,
                u.name AS assignee
            FROM followups f
            JOIN students s ON s.id=f.student_id
            LEFT JOIN users u ON u.id=f.assigned_to
            WHERE f.assigned_to=%s
               OR f.assigned_to IS NULL
            ORDER BY f.created_at DESC
        """, (session["user_id"],))

        return render_template(
            "tasks.html",
            tasks=rows,
            students=[],
            staff=[],
            can_assign=False
        )

    # ADMIN: ALL TASKS
    else:

        rows = query("""
            SELECT
                f.*,
                s.student_name,
                s.class_name,
                u.name AS assignee
            FROM followups f
            JOIN students s ON s.id=f.student_id
            LEFT JOIN users u ON u.id=f.assigned_to
            ORDER BY f.created_at DESC
        """)

        student_rows = query("""
            SELECT id, student_name, class_name
            FROM students
            ORDER BY student_name
        """)

        staff = query("""
            SELECT id, name, role
            FROM users
            WHERE role IN ('teacher', 'volunteer')
              AND status='active'
            ORDER BY name
        """)

        return render_template(
            "tasks.html",
            tasks=rows,
            students=student_rows,
            staff=staff,
            can_assign=True
        )


# --------------------------------------------------
# UPDATE TASK STATUS
# --------------------------------------------------

@app.route("/tasks/<int:task_id>/status", methods=["POST"])
@login_required()
def update_task(task_id):

    # Volunteer updates are saved in volunteer_assignments, not followups.
    if session.get("role") == "volunteer":
        assignment = query("""
            SELECT va.id, va.volunteer_id, ps.student_id
            FROM volunteer_assignments va
            JOIN physical_support_requests ps ON ps.id=va.request_id
            WHERE va.id=%s AND va.volunteer_id=%s
        """, (task_id, session["user_id"]), one=True)

        if not assignment:
            flash("Assignment not found or it does not belong to you.", "danger")
            return redirect(url_for("tasks"))

        status = request.form.get("status")
        # The original template uses "pending"; the table uses "assigned".
        if status == "pending":
            status = "assigned"

        if status not in ("assigned", "in_progress", "completed"):
            flash("Invalid assignment status.", "danger")
            return redirect(url_for("tasks"))

        remarks = request.form.get("remarks", "").strip()
        query("""
            UPDATE volunteer_assignments
            SET status=%s,
                completed_at=%s,
                completion_notes=%s
            WHERE id=%s AND volunteer_id=%s
        """, (
            status,
            datetime.now() if status == "completed" else None,
            remarks,
            task_id,
            session["user_id"]
        ), commit=True)

        query("""
            INSERT INTO communication_history
            (student_id, performed_by, method, outcome, remarks)
            VALUES (%s, %s, 'Physical support assignment', %s, %s)
        """, (
            assignment["student_id"],
            session["user_id"],
            status,
            remarks or "Volunteer updated assignment status."
        ), commit=True)

        flash("Physical-support assignment updated successfully.", "success")
        return redirect(url_for("tasks"))

    task = query("""
        SELECT * FROM followups
        WHERE id=%s
    """, (task_id,), one=True)

    if not task:
        flash("Task not found.", "danger")
        return redirect(url_for("tasks"))

    if not (
        session["role"] == "admin"
        or task["assigned_to"] == session["user_id"]
    ):
        flash("You can update only your assigned tasks.", "danger")
        return redirect(url_for("tasks"))

    status = request.form.get("status")

    if status not in ("pending", "in_progress", "completed"):
        flash("Invalid task status.", "danger")
        return redirect(url_for("tasks"))

    query("""
        UPDATE followups
        SET status=%s
        WHERE id=%s
    """, (status, task_id), commit=True)

    if status == "completed":
        admins = query("SELECT id FROM users WHERE role='admin' AND status='active'")
        for admin_user in admins:
            query("""
                INSERT INTO task_notifications (task_id, recipient_id, message)
                VALUES (%s, %s, %s)
            """, (task_id, admin_user["id"],
                  "An assigned task was marked completed. Please review the remarks."), commit=True)

    query("""
        INSERT INTO communication_history
        (student_id, performed_by, method, outcome, remarks)
        VALUES (%s, %s, 'Follow-up task', %s, %s)
    """, (
        task["student_id"],
        session["user_id"],
        status,
        request.form.get("remarks", "")
    ), commit=True)

    flash("Task status updated successfully.", "success")

    return redirect(url_for("tasks"))


# Allow the updated my_support.html template to use this endpoint name.
@app.route("/volunteer-assignment/<int:assignment_id>/status", methods=["POST"])
@login_required("volunteer")
def update_volunteer_assignment(assignment_id):
    return update_task(assignment_id)


# --------------------------------------------------
# VOLUNTEER MANAGEMENT
# --------------------------------------------------

@app.route("/volunteers")
@login_required("admin")
def volunteers():

    rows = query("""
        SELECT id, name, email, status, created_at
        FROM users
        WHERE role='volunteer'
        ORDER BY created_at DESC
    """)

    return render_template(
        "volunteers.html",
        volunteers=rows
    )


# --------------------------------------------------
# APPROVE VOLUNTEER
# --------------------------------------------------

@app.route("/volunteers/<int:user_id>/approve", methods=["POST"])
@login_required("admin")
def approve_volunteer(user_id):

    volunteer = query("""
        SELECT id FROM users
        WHERE id=%s AND role='volunteer'
    """, (user_id,), one=True)

    if not volunteer:
        flash("Volunteer not found.", "danger")
        return redirect(url_for("volunteers"))

    query("""
        UPDATE users
        SET status='active'
        WHERE id=%s AND role='volunteer'
    """, (user_id,), commit=True)

    flash("Volunteer account approved.", "success")

    return redirect(url_for("volunteers"))


# --------------------------------------------------
# NOTICES
# --------------------------------------------------

@app.route("/notices", methods=["GET", "POST"])
@login_required()
def notices():

    if session.get("role") == "volunteer":
        flash(
            "Volunteer accounts can access only their assigned physical-support tasks.",
            "warning"
        )
        return redirect(url_for("tasks"))

    preview = None

    if request.method == "POST":

        f = request.form
        action = f.get("action")

        # STEP 1: TRANSLATE AND PREVIEW
        if action == "preview":

            original_title = f.get("title", "").strip()
            original_body = f.get("body", "").strip()
            language = f.get("language", "English")

            if not original_title or not original_body:
                flash("Please enter both title and message.", "warning")

            else:
                try:
                    translated_title, translated_body = translate_notice(
    original_title,
    original_body,
    language
)

                    preview = {
                        "original_title": original_title,
                        "original_body": original_body,
                        "title": translated_title,
                        "body": translated_body,
                        "language": language
                    }

                except Exception as error:
                    print("TRANSLATION ERROR:", repr(error))

                    flash(
                        f"Translation failed: {str(error)}",
                        "danger"
                    )


        # STEP 2: SAVE APPROVED NOTICE
        elif action == "save":

            original_title = f.get("original_title", "").strip()
            original_body = f.get("original_body", "").strip()
            translated_title = f.get("translated_title", "").strip()
            translated_body = f.get("translated_body", "").strip()
            language = f.get("language", "English")

            if not all([
                original_title,
                original_body,
                translated_title,
                translated_body
            ]):
                flash("Please complete all notice fields.", "warning")

            else:
                query("""
                    INSERT INTO notices
                    (
                        title,
                        body,
                        language,
                        created_by,
                        original_title,
                        original_body
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (
                    translated_title,
                    translated_body,
                    language,
                    session["user_id"],
                    original_title,
                    original_body
                ), commit=True)

                flash(
                    "Notice approved and saved successfully!",
                    "success"
                )

                return redirect(url_for("notices"))

    rows = query("""
        SELECT n.*, u.name creator
        FROM notices n
        LEFT JOIN users u ON u.id = n.created_by
        ORDER BY n.created_at DESC
    """)

    return render_template(
        "notices.html",
        notices=rows,
        preview=preview
    )

# --------------------------------------------------
# NOTICE PDF
# --------------------------------------------------

@app.route("/notices/<int:notice_id>/pdf")
@login_required()
def notice_pdf(notice_id):

    notice = query("""
        SELECT * FROM notices WHERE id=%s
    """, (notice_id,), one=True)

    if not notice:
        flash("Notice not found.", "danger")
        return redirect(url_for("notices"))

    buffer = BytesIO()

    pdf = canvas.Canvas(buffer, pagesize=A4)

    pdf.setTitle(notice["title"])

    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(50, 790, notice["title"][:80])

    pdf.setFont("Helvetica", 11)
    pdf.drawString(50, 765, "Language: " + notice["language"])

    y = 730

    for line in notice["body"].splitlines():

        if y < 60:
            pdf.showPage()
            pdf.setFont("Helvetica", 11)
            y = 790

        pdf.drawString(50, y, line[:110])
        y -= 18

    pdf.save()

    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name="educonnect_notice.pdf",
        mimetype="application/pdf"
    )

# --------------------------------------------------
# DELETE NOTICE
# --------------------------------------------------

@app.route("/notices/<int:notice_id>/delete", methods=["POST"])
@login_required()
def delete_notice(notice_id):

    if session.get("role") != "admin":
        flash("Only admin can delete notices.", "danger")
        return redirect(url_for("notices"))

    notice = query(
        "SELECT id FROM notices WHERE id=%s",
        (notice_id,),
        one=True
    )

    if not notice:
        flash("Notice not found.", "warning")
        return redirect(url_for("notices"))

    query(
        "DELETE FROM notices WHERE id=%s",
        (notice_id,),
        commit=True
    )

    flash("Notice deleted successfully!", "success")

    return redirect(url_for("notices"))



# --------------------------------------------------
# REPORTS
# --------------------------------------------------

@app.route("/reports")
@login_required()
def reports():

    total = query(
        "SELECT COUNT(*) n FROM parents",
        one=True
    )["n"]

    categories = query("""
        SELECT recommended_method, COUNT(*) total
        FROM parents
        GROUP BY recommended_method
    """)

    priorities = query("""
        SELECT priority, COUNT(*) total
        FROM parents
        GROUP BY priority
    """)

    task_status = query("""
        SELECT status, COUNT(*) total
        FROM followups
        GROUP BY status
    """)

    return render_template(
        "reports.html",
        total=total,
        categories=categories,
        priorities=priorities,
        task_status=task_status
    )


# --------------------------------------------------
# COMMUNICATION HISTORY
# --------------------------------------------------

@app.route("/history", methods=["GET", "POST"])
@login_required()
def history():

    if session.get("role") == "volunteer":
        flash("Communication history is restricted to school staff.", "danger")
        return redirect(url_for("tasks"))

    if request.method == "POST":

        f = request.form

        query("""
            INSERT INTO communication_history
            (student_id, performed_by, method, outcome, remarks)
            VALUES (%s, %s, %s, %s, %s)
        """, (
            f["student_id"],
            session["user_id"],
            f["method"],
            f["outcome"],
            f["remarks"]
        ), commit=True)

        flash("Communication history saved.", "success")

        return redirect(url_for("history"))

    rows = query("""
        SELECT h.*, s.student_name,
               u.name staff_name
        FROM communication_history h
        JOIN students s ON s.id=h.student_id
        LEFT JOIN users u ON u.id=h.performed_by
        ORDER BY h.created_at DESC
    """)

    student_rows = query("""
        SELECT id, student_name
        FROM students
        ORDER BY student_name
    """)

    return render_template(
        "history.html",
        history=rows,
        students=student_rows
    )

# --------------------------------------------------
# DELETE COMMUNICATION HISTORY
# --------------------------------------------------

@app.route("/history/<int:history_id>/delete", methods=["POST"])
@login_required()
def delete_history(history_id):

    if session.get("role") != "admin":
        flash("Only admin can delete communication history.", "danger")
        return redirect(url_for("history"))

    record = query("""
        SELECT id FROM communication_history
        WHERE id=%s
    """, (history_id,), one=True)

    if not record:
        flash("Communication record not found.", "warning")
        return redirect(url_for("history"))

    query("""
        DELETE FROM communication_history
        WHERE id=%s
    """, (history_id,), commit=True)

    flash("Communication history deleted successfully!", "success")

    return redirect(url_for("history"))


# --------------------------------------------------
# INITIAL ADMIN SETUP
# --------------------------------------------------

@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():

    count = query("""
        SELECT COUNT(*) n
        FROM users
        WHERE role='admin'
    """, one=True)["n"]

    if count:
        return (
            "An admin account already exists. "
            "Remove or disable this route after setup."
        )

    if request.method == "POST":

        f = request.form

        query("""
            INSERT INTO users
            (name, email, password_hash, role, status)
            VALUES (%s, %s, %s, 'admin', 'active')
        """, (
            f["name"],
            f["email"].strip().lower(),
            generate_password_hash(f["password"])
        ), commit=True)

        flash("Admin created. Please log in.", "success")

        return redirect(url_for("login"))

    return render_template("setup_admin.html")


# --------------------------------------------------
# RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True)
