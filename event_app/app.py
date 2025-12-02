from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from datetime import datetime, timedelta
import os
import io
import qrcode
import csv
from io import BytesIO, StringIO
import smtplib
from email.message import EmailMessage

# Base directory of this file
BASEDIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config['SECRET_KEY'] = 'change-this-secret'  # change in production
# Use absolute path for SQLite DB to avoid "unable to open database file" errors
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASEDIR, 'instance', 'app.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Simple mail configuration (set environment variables in real use)
app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', '')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', '587'))
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_SENDER'] = os.environ.get('MAIL_SENDER', '')

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)


# ----------------- MODELS -----------------

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default='student')  # 'admin' or 'student'

    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50))  # Technical, Cultural, Sports, etc.
    date = db.Column(db.DateTime, nullable=False)
    venue = db.Column(db.String(200), nullable=False)
    max_seats = db.Column(db.Integer, nullable=False)
    price = db.Column(db.Integer, default=0)  # simple integer amount
    completed = db.Column(db.Boolean, default=False)  # mark true when event is over
    banner_image = db.Column(db.String(255))  # filename in static/uploads
    registrations = db.relationship('Registration', backref='event', lazy=True)


class Registration(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reg_code = db.Column(db.String(20), unique=True, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)

    # extra details collected at registration time
    phone = db.Column(db.String(20))
    college = db.Column(db.String(120))
    department = db.Column(db.String(120))
    year = db.Column(db.String(20))
    questions = db.Column(db.Text)  # free-form answers

    # simple payment simulation
    account_number = db.Column(db.String(30))
    status = db.Column(db.String(20), default='pending')  # pending / paid / cancelled

    # notification tracking
    registration_email_sent = db.Column(db.Boolean, default=False)
    payment_email_sent = db.Column(db.Boolean, default=False)

    # lab / course session tracking
    lab_start_time = db.Column(db.DateTime)
    lab_end_time = db.Column(db.DateTime)
    lab_completed = db.Column(db.Boolean, default=False)

    # certificate tracking (so admin can see who downloaded)
    certificate_downloaded = db.Column(db.Boolean, default=False)

    user = db.relationship('User', backref='registrations')


class Feedback(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    rating = db.Column(db.Integer, nullable=False)  # 1–5
    comment = db.Column(db.Text)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)


# ----------------- SIMPLE AUTH HELPERS -----------------

def login_required(f):
    from functools import wraps

    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash("Please log in first.", "warning")
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return wrapper


def admin_required(f):
    from functools import wraps

    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'admin':
            flash("Admin access only.", "danger")
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return wrapper


def send_email(to_email, subject, body):
    """Send a simple text email if mail settings are configured.

    Returns True if it looks like the email was sent, False otherwise.
    """
    server = app.config.get('MAIL_SERVER')
    port = app.config.get('MAIL_PORT')
    username = app.config.get('MAIL_USERNAME')
    password = app.config.get('MAIL_PASSWORD')
    sender = app.config.get('MAIL_SENDER')

    if not (server and port and username and password and sender and to_email):
        # Email not configured; skip sending
        print('Email not sent: mail configuration or recipient missing.')
        return False

    try:
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = sender
        msg['To'] = to_email
        msg.set_content(body)

        with smtplib.SMTP(server, port) as smtp:
            if app.config.get('MAIL_USE_TLS', True):
                smtp.starttls()
            smtp.login(username, password)
            smtp.send_message(msg)
        return True
    except Exception as e:
        # In dev, just print the error; do not crash the app
        print('Error sending email:', e)
        return False


# ----------------- AUTH ROUTES -----------------

@app.route('/register', methods=['GET', 'POST'])
def user_register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email'].lower()
        password = request.form['password']

        # reserve admin email so students cannot register with it
        if email == 'admin@admin.com':
            flash("This email is reserved for admin.", "danger")
            return redirect(url_for('user_register'))

        if User.query.filter_by(email=email).first():
            flash("Email already registered", "danger")
            return redirect(url_for('user_register'))

        pw_hash = bcrypt.generate_password_hash(password).decode('utf-8')
        user = User(name=name, email=email, password_hash=pw_hash, role='student')
        db.session.add(user)
        db.session.commit()
        flash("Registration successful. Please login.", "success")
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].lower()
        password = request.form['password']

        # hard-coded single admin account (not from DB)
        if email == 'admin@admin.com' and password == 'admin123':
            session['user_id'] = None
            session['role'] = 'admin'
            session['name'] = 'Admin'
            flash("Admin logged in.", "success")
            return redirect(url_for('admin_dashboard'))

        # normal student login from DB
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            session['user_id'] = user.id
            session['role'] = user.role
            session['name'] = user.name
            flash("Logged in successfully", "success")
            return redirect(url_for('list_events'))
        else:
            flash("Invalid credentials", "danger")
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash("Logged out", "info")
    return redirect(url_for('login'))


# ----------------- USER SIDE: LIST & REGISTER EVENTS -----------------

@app.route('/')
def index():
    return render_template('home.html')


@app.route('/events')
def list_events():
    search = request.args.get('search', '')
    category = request.args.get('category', '')
    events_query = Event.query

    if search:
        events_query = events_query.filter(Event.title.ilike(f"%{search}%"))
    if category:
        events_query = events_query.filter_by(category=category)

    events = events_query.order_by(Event.date.asc()).all()
    now = datetime.utcnow()
    return render_template('events.html', events=events, now=now, role=session.get('role'))


@app.route('/event/<int:event_id>/register', methods=['GET', 'POST'])
@login_required
def register_event(event_id):
    """Registration + fake payment page for a single event.

    This only collects details + account number. Admin must mark payment as paid
    before the user can start the lab and get a certificate.
    """
    event = Event.query.get_or_404(event_id)

    # seat check
    current_count = Registration.query.filter_by(event_id=event.id).count()
    if current_count >= event.max_seats:
        flash("Registration Closed – seats full.", "danger")
        return redirect(url_for('list_events'))

    # if already registered, send to ticket or my-events
    existing = Registration.query.filter_by(
        event_id=event.id,
        user_id=session['user_id']
    ).first()
    if existing:
        if existing.status == 'paid':
            flash("You are already registered and payment is confirmed.", "info")
            return redirect(url_for('view_ticket', reg_code=existing.reg_code))
        else:
            flash("You already submitted registration. Waiting for payment confirmation.", "info")
            return redirect(url_for('my_events'))

    if request.method == 'POST':
        phone = request.form.get('phone')
        college = request.form.get('college')
        department = request.form.get('department')
        year = request.form.get('year')
        questions = request.form.get('questions')

        # payment details
        card_name = request.form.get('card_name')
        card_type = request.form.get('card_type')
        account_number = request.form.get('account_number')
        payment_pin = request.form.get('payment_pin')

        # basic validation for required fields
        if not phone or not college or not card_name or not card_type or not account_number or not payment_pin:
            flash("Please fill all required fields, including payment details.", "danger")
            return render_template('event_register.html', event=event)

        # account number must be exactly 12 digits
        if not account_number.isdigit() or len(account_number) != 12:
            flash("Account number must be exactly 12 digits.", "danger")
            return render_template('event_register.html', event=event)

        # simple PIN check (4 digits) - not stored, only validated for demo
        if not payment_pin.isdigit() or len(payment_pin) != 4:
            flash("PIN must be a 4-digit number.", "danger")
            return render_template('event_register.html', event=event)

        # Generate a simple REG ID: EV<eventid><count+1>
        reg_code = f"EV{event.id}{current_count+1:03d}"

        reg = Registration(
            reg_code=reg_code,
            user_id=session['user_id'],
            event_id=event.id,
            phone=phone,
            college=college,
            department=department,
            year=year,
            questions=questions,
            account_number=account_number,
            status='pending',  # admin will confirm payment
        )
        db.session.add(reg)
        db.session.commit()

        # Send confirmation email to student (if email configured)
        user = User.query.get(session['user_id'])
        if user:
            subject = f"Registration received for {event.title}"
            body = (
                f"Hello {user.name},\n\n"
                f"Your registration for '{event.title}' has been received.\n"
                f"Registration ID: {reg.reg_code}\n"
                f"Amount: ₹{event.price}\n\n"
                "You will be notified once the admin confirms your payment."
            )
            sent = send_email(user.email, subject, body)
            if sent:
                reg.registration_email_sent = True
                db.session.commit()

        flash("Registration submitted. Wait for admin to confirm your payment.", "success")
        return redirect(url_for('my_events'))

    return render_template('event_register.html', event=event)


# ----------------- USER: VIEW OWN REGISTRATIONS -----------------

@app.route('/my-events')
@login_required
def my_events():
    """Show events the current user has registered for."""
    regs = (
        Registration.query
        .filter_by(user_id=session['user_id'])
        .order_by(Registration.timestamp.desc())
        .all()
    )
    return render_template('my_events.html', regs=regs)


# ----------------- LAB / COURSE SESSION -----------------

# Change this value to control how long an event/lab runs for each user.
LAB_DURATION_MINUTES = 10


@app.route('/lab/<int:reg_id>/start')
@login_required
def start_lab(reg_id):
    reg = Registration.query.get_or_404(reg_id)
    # only owner can start their lab
    if reg.user_id != session.get('user_id'):
        flash("Not authorized to start this lab.", "danger")
        return redirect(url_for('my_events'))
    # require payment first
    if reg.status != 'paid':
        flash("Please wait until admin confirms your payment before starting the lab.", "warning")
        return redirect(url_for('my_events'))

    now = datetime.utcnow()
    # initialize lab window if first time
    if not reg.lab_start_time or not reg.lab_end_time:
        reg.lab_start_time = now
        reg.lab_end_time = now + timedelta(minutes=LAB_DURATION_MINUTES)
        db.session.commit()

    return render_template('lab.html', reg=reg, duration=LAB_DURATION_MINUTES)


@app.route('/lab/<int:reg_id>/complete', methods=['POST'])
@login_required
def complete_lab(reg_id):
    """Mark the lab as completed when the student clicks End Lab.

    After this, the student is redirected to My Registrations where they
    will see the "Download Certificate" button for this event.
    """
    reg = Registration.query.get_or_404(reg_id)
    if reg.user_id != session.get('user_id'):
        flash("Not authorized.", "danger")
        return redirect(url_for('my_events'))

    now = datetime.utcnow()
    if not reg.lab_start_time:
        reg.lab_start_time = now
    if not reg.lab_end_time:
        reg.lab_end_time = now

    reg.lab_completed = True
    db.session.commit()

    flash("Lab completed. You can now download your certificate.", "success")
    return redirect(url_for('my_events'))


# ----------------- TICKET + QR CODE -----------------

@app.route('/ticket/<reg_code>')
@login_required
def view_ticket(reg_code):
    reg = Registration.query.filter_by(reg_code=reg_code).first_or_404()
    # Ensure only owner or admin can view
    if session.get('role') != 'admin' and reg.user_id != session.get('user_id'):
        flash("Not authorized to view this ticket.", "danger")
        return redirect(url_for('list_events'))

    if reg.status != 'paid':
        flash("Ticket is available only after payment is confirmed by admin.", "warning")
        return redirect(url_for('my_events'))

    return render_template('ticket.html', reg=reg)


@app.route('/ticket/<reg_code>/qr')
@login_required
def ticket_qr(reg_code):
    reg = Registration.query.filter_by(reg_code=reg_code).first_or_404()
    if session.get('role') != 'admin' and reg.user_id != session.get('user_id'):
        flash("Not authorized.", "danger")
        return redirect(url_for('list_events'))

    data = f"REG:{reg.reg_code};USER:{reg.user.name};EVENT:{reg.event.title}"
    img = qrcode.make(data)
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return send_file(buf, mimetype='image/png')


# ----------------- FEEDBACK -----------------

@app.route('/event/<int:event_id>/feedback', methods=['POST'])
@login_required
def submit_feedback(event_id):
    rating = int(request.form['rating'])
    comment = request.form.get('comment', '')

    fb = Feedback(
        rating=rating,
        comment=comment,
        user_id=session['user_id'],
        event_id=event_id
    )
    db.session.add(fb)
    db.session.commit()
    flash("Feedback submitted. Thank you!", "success")
    return redirect(url_for('list_events'))


# ----------------- ADMIN: DASHBOARD & EVENT CRUD -----------------

@app.route('/admin')
@admin_required
def admin_dashboard():
    total_events = Event.query.count()
    total_participants = Registration.query.count()
    upcoming_events = Event.query.filter(Event.date >= datetime.utcnow()).count()

    from sqlalchemy import func
    top_events = db.session.query(
        Event, func.count(Registration.id).label('reg_count')
    ).outerjoin(Registration).group_by(Event.id).order_by(
        func.count(Registration.id).desc()
    ).limit(5).all()

    recent_regs = (
        Registration.query
        .order_by(Registration.timestamp.desc())
        .limit(5)
        .all()
    )

    # certificate / lab summary for admin "Manage Certificates" section
    completed_labs = Registration.query.filter_by(lab_completed=True).count()
    downloaded_certs = Registration.query.filter_by(certificate_downloaded=True).count()

    return render_template(
        'admin.html',
        total_events=total_events,
        total_participants=total_participants,
        upcoming_events=upcoming_events,
        top_events=top_events,
        recent_regs=recent_regs,
        completed_labs=completed_labs,
        downloaded_certs=downloaded_certs,
    )


@app.route('/admin/events')
@admin_required
def admin_events():
    events = Event.query.order_by(Event.date.desc()).all()
    return render_template('admin_events.html', events=events)


@app.route('/admin/events/create', methods=['GET', 'POST'])
@admin_required
def create_event():
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        category = request.form['category']
        date_str = request.form['date']  # '2025-12-10 10:00'
        venue = request.form['venue']
        max_seats = int(request.form['max_seats'])

        date = datetime.strptime(date_str, "%Y-%m-%d %H:%M")
        event = Event(
            title=title,
            description=description,
            category=category,
            date=date,
            venue=venue,
            max_seats=max_seats,
            price=int(request.form.get('price', 0) or 0),
            completed=('completed' in request.form),
        )
        db.session.add(event)
        db.session.commit()
        flash("Event created", "success")
        return redirect(url_for('admin_events'))

    return render_template('admin_event_form.html', event=None)


@app.route('/admin/events/<int:event_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_event(event_id):
    event = Event.query.get_or_404(event_id)
    if request.method == 'POST':
        event.title = request.form['title']
        event.description = request.form['description']
        event.category = request.form['category']
        event.date = datetime.strptime(request.form['date'], "%Y-%m-%d %H:%M")
        event.venue = request.form['venue']
        event.max_seats = int(request.form['max_seats'])
        event.price = int(request.form.get('price', 0) or 0)
        event.completed = ('completed' in request.form)
        db.session.commit()
        flash("Event updated", "success")
        return redirect(url_for('admin_events'))
    return render_template('admin_event_form.html', event=event)


@app.route('/admin/events/<int:event_id>/delete', methods=['POST'])
@admin_required
def delete_event(event_id):
    event = Event.query.get_or_404(event_id)
    db.session.delete(event)
    db.session.commit()
    flash("Event deleted", "info")
    return redirect(url_for('admin_events'))


@app.route('/admin/events/<int:event_id>/participants')
@admin_required
def event_participants(event_id):
    event = Event.query.get_or_404(event_id)
    regs = Registration.query.filter_by(event_id=event.id).order_by(Registration.timestamp.desc()).all()
    feedbacks = Feedback.query.filter_by(event_id=event.id).order_by(Feedback.id.desc()).all()
    return render_template('event_participants.html', event=event, regs=regs, feedbacks=feedbacks)


@app.route('/admin/registrations/<int:reg_id>/confirm', methods=['POST'])
@admin_required
def admin_confirm_registration(reg_id):
    """Mark a registration as paid/confirmed."""
    reg = Registration.query.get_or_404(reg_id)
    reg.status = 'paid'
    db.session.commit()

    # Email student about payment confirmation
    user = reg.user
    event = reg.event
    subject = f"Payment confirmed for {event.title}"
    body = (
        f"Hello {user.name},\n\n"
        f"Your payment for '{event.title}' has been confirmed.\n"
        f"Registration ID: {reg.reg_code}\n"
        f"Account: {reg.account_number or 'N/A'}\n\n"
        "You can now start your lab session and later download your certificate."
    )
    sent = send_email(user.email, subject, body)
    if sent:
        reg.payment_email_sent = True
        db.session.commit()

    flash(f"Payment confirmed for {reg.user.name} ({reg.reg_code}).", "success")
    return redirect(url_for('event_participants', event_id=reg.event_id))


@app.route('/admin/registrations')
@admin_required
def admin_all_registrations():
    regs = Registration.query.order_by(Registration.timestamp.desc()).all()
    return render_template('admin_registrations.html', regs=regs)


@app.route('/admin/certificates')
@admin_required
def admin_certificates():
    regs = Registration.query.order_by(Registration.timestamp.desc()).all()
    return render_template('admin_certificates.html', regs=regs)


@app.route('/admin/events/<int:event_id>/participants/csv')
@admin_required
def event_participants_csv(event_id):
    event = Event.query.get_or_404(event_id)
    regs = Registration.query.filter_by(event_id=event.id).all()

    si = StringIO()
    writer = csv.writer(si)
    writer.writerow(["RegCode", "Name", "Email", "Event", "Date"])
    for r in regs:
        writer.writerow([
            r.reg_code,
            r.user.name,
            r.user.email,
            event.title,
            event.date.strftime('%Y-%m-%d %H:%M')
        ])

    output = BytesIO()
    output.write(si.getvalue().encode('utf-8'))
    output.seek(0)

    filename = f"participants_event_{event.id}.csv"
    return send_file(output, as_attachment=True,
                     download_name=filename,
                     mimetype='text/csv')


# ----------------- CERTIFICATES -----------------

@app.route('/admin/events/<int:event_id>/certificate/<int:reg_id>')
@admin_required
def generate_certificate(event_id, reg_id):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    reg = Registration.query.get_or_404(reg_id)
    user = reg.user
    event = reg.event

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(100, 700, "Certificate of Participation")
    c.setFont("Helvetica", 14)
    c.drawString(100, 650, f"This is to certify that {user.name}")
    c.drawString(100, 630, f"participated in the event '{event.title}'.")
    c.showPage()
    c.save()
    buffer.seek(0)

    filename = f"certificate_{event.id}_{user.id}.pdf"
    return send_file(buffer, as_attachment=True,
                     download_name=filename, mimetype='application/pdf')


@app.route('/certificate/<int:reg_id>')
@login_required
def user_certificate(reg_id):
    """Allow user to download their certificate after completing lab and payment.

    Also marks certificate_downloaded=True so admin can see completion.
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    reg = Registration.query.get_or_404(reg_id)
    if reg.user_id != session.get('user_id'):
        flash("Not authorized.", "danger")
        return redirect(url_for('my_events'))

    if reg.status != 'paid' or not reg.lab_completed:
        flash("Complete the lab and payment before downloading certificate.", "warning")
        return redirect(url_for('my_events'))

    # mark certificate as downloaded for admin visibility
    if not reg.certificate_downloaded:
        reg.certificate_downloaded = True
        db.session.commit()

    user = reg.user
    event = reg.event

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(100, 700, "Certificate of Participation")
    c.setFont("Helvetica", 14)
    c.drawString(100, 650, f"This is to certify that {user.name}")
    c.drawString(100, 630, f"successfully completed the online event '{event.title}'.")
    c.setFont("Helvetica", 12)
    c.drawString(100, 600, f"Mode: Online")
    c.drawString(100, 580, f"Date: {datetime.utcnow().strftime('%Y-%m-%d')}")
    c.showPage()
    c.save()
    buffer.seek(0)

    filename = f"certificate_{event.id}_{user.id}.pdf"
    return send_file(buffer, as_attachment=True,
                     download_name=filename, mimetype='application/pdf')


# ----------------- INIT -----------------

if __name__ == '__main__':
    # Ensure instance directory exists next to this file
    os.makedirs(os.path.join(BASEDIR, 'instance'), exist_ok=True)
    with app.app_context():
        db.create_all()

        # seed a few sample events if none exist
        if Event.query.count() == 0:
            now = datetime.utcnow()
            sample_events = [
                Event(
                    title='Python Bootcamp',
                    description='Hands-on workshop covering Python basics and Flask.',
                    category='Workshops',
                    date=now.replace(hour=10, minute=0) + timedelta(days=3),
                    venue='Lab 101',
                    max_seats=50,
                    price=500,
                ),
                Event(
                    title='Technical Quiz',
                    description='Compete in a fast-paced technical quiz.',
                    category='Technical',
                    date=now.replace(hour=14, minute=0) + timedelta(days=5),
                    venue='Auditorium',
                    max_seats=100,
                    price=200,
                ),
                Event(
                    title='Cultural Night',
                    description='Music, dance and performances by students.',
                    category='Cultural',
                    date=now.replace(hour=18, minute=0) + timedelta(days=7),
                    venue='Open Air Theatre',
                    max_seats=200,
                    price=300,
                ),
                Event(
                    title='Web Development Workshop',
                    description='HTML, CSS, JavaScript basics for beginners.',
                    category='Workshops',
                    date=now.replace(hour=9, minute=30) + timedelta(days=4),
                    venue='Lab 102',
                    max_seats=40,
                    price=400,
                ),
                Event(
                    title='AI & ML Seminar',
                    description='Introduction to AI and Machine Learning applications.',
                    category='Seminars',
                    date=now.replace(hour=11, minute=0) + timedelta(days=6),
                    venue='Seminar Hall A',
                    max_seats=120,
                    price=350,
                ),
                Event(
                    title='Hackathon 24hr',
                    description='24 hour coding hackathon for innovative solutions.',
                    category='Technical',
                    date=now.replace(hour=8, minute=0) + timedelta(days=10),
                    venue='Innovation Lab',
                    max_seats=60,
                    price=800,
                ),
                Event(
                    title='Robotics Challenge',
                    description='Line follower and robo-soccer competitions.',
                    category='Technical',
                    date=now.replace(hour=13, minute=0) + timedelta(days=9),
                    venue='Mechanical Block',
                    max_seats=80,
                    price=600,
                ),
                Event(
                    title='Cricket Tournament',
                    description='Inter-department cricket matches.',
                    category='Sports',
                    date=now.replace(hour=8, minute=0) + timedelta(days=12),
                    venue='Main Ground',
                    max_seats=150,
                    price=250,
                ),
                Event(
                    title='Football League',
                    description='7-a-side football league.',
                    category='Sports',
                    date=now.replace(hour=16, minute=0) + timedelta(days=13),
                    venue='Sports Complex',
                    max_seats=140,
                    price=250,
                ),
                Event(
                    title='Basketball Cup',
                    description='Knockout basketball tournament.',
                    category='Sports',
                    date=now.replace(hour=15, minute=0) + timedelta(days=11),
                    venue='Basketball Court',
                    max_seats=100,
                    price=200,
                ),
                Event(
                    title='Dance Competition',
                    description='Solo and group dance performances.',
                    category='Cultural',
                    date=now.replace(hour=18, minute=30) + timedelta(days=8),
                    venue='Auditorium',
                    max_seats=250,
                    price=300,
                ),
                Event(
                    title='Singing Idol',
                    description='Solo singing contest.',
                    category='Cultural',
                    date=now.replace(hour=17, minute=0) + timedelta(days=8),
                    venue='Mini Auditorium',
                    max_seats=150,
                    price=200,
                ),
                Event(
                    title='Photography Walk',
                    description='Campus photowalk and contest.',
                    category='Cultural',
                    date=now.replace(hour=7, minute=0) + timedelta(days=9),
                    venue='Campus',
                    max_seats=60,
                    price=150,
                ),
                Event(
                    title='Startup Pitch Day',
                    description='Pitch your startup ideas to mentors.',
                    category='Seminars',
                    date=now.replace(hour=10, minute=0) + timedelta(days=14),
                    venue='Incubation Centre',
                    max_seats=80,
                    price=500,
                ),
                Event(
                    title='Resume & Interview Workshop',
                    description='How to build a strong resume and crack interviews.',
                    category='Workshops',
                    date=now.replace(hour=9, minute=0) + timedelta(days=2),
                    venue='Training Room',
                    max_seats=70,
                    price=300,
                ),
                Event(
                    title='Cloud Computing 101',
                    description='Basics of AWS, Azure and cloud concepts.',
                    category='Seminars',
                    date=now.replace(hour=11, minute=0) + timedelta(days=15),
                    venue='Seminar Hall B',
                    max_seats=110,
                    price=400,
                ),
                Event(
                    title='Cyber Security Talk',
                    description='Best practices to stay safe online.',
                    category='Seminars',
                    date=now.replace(hour=15, minute=0) + timedelta(days=3),
                    venue='Conference Hall',
                    max_seats=130,
                    price=250,
                ),
                Event(
                    title='Chess Championship',
                    description='Blitz and rapid chess games.',
                    category='Sports',
                    date=now.replace(hour=10, minute=0) + timedelta(days=5),
                    venue='Recreation Room',
                    max_seats=60,
                    price=150,
                ),
                Event(
                    title='Art & Sketching Workshop',
                    description='Basics of drawing and sketching.',
                    category='Workshops',
                    date=now.replace(hour=14, minute=0) + timedelta(days=4),
                    venue='Art Room',
                    max_seats=40,
                    price=200,
                ),
                Event(
                    title='Yoga and Wellness Session',
                    description='Morning yoga and breathing exercises.',
                    category='Cultural',
                    date=now.replace(hour=6, minute=30) + timedelta(days=6),
                    venue='Indoor Stadium',
                    max_seats=100,
                    price=100,
                ),
            ]
            db.session.add_all(sample_events)
            db.session.commit()
            print('Seeded sample events.')
    app.run(debug=True)
