import os, time, smtplib, textwrap
from datetime import datetime, date
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from urllib.parse import quote_plus
from flask import (Flask, render_template, redirect, url_for, request,
                   flash, jsonify, abort)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                          login_required, current_user)
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps

# ── App & Config ──────────────────────────────────────────────────────────────
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'era-wilder-crm-secret-2026')
db_url = os.environ.get('DATABASE_URL', 'sqlite:///era_crm.db')
if db_url.startswith('postgres://'):
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'

# Simple in-memory news cache {key: (timestamp, items)}
_news_cache = {}
NEWS_TTL = 3600  # 1 hour

# ── Models ────────────────────────────────────────────────────────────────────
class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id            = db.Column(db.Integer, primary_key=True)
    name          = db.Column(db.String(100), nullable=False)
    email         = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role          = db.Column(db.String(20), default='user')
    is_active     = db.Column(db.Boolean, default=True)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    activities    = db.relationship('Activity', back_populates='user', lazy='dynamic')
    prospects     = db.relationship('Prospect', back_populates='created_by_user', lazy='dynamic')
    def set_password(self, pw):   self.password_hash = generate_password_hash(pw)
    def check_password(self, pw): return check_password_hash(self.password_hash, pw)
    @property
    def is_admin(self): return self.role == 'admin'


class Prospect(db.Model):
    __tablename__ = 'prospects'
    id              = db.Column(db.Integer, primary_key=True)
    company_name    = db.Column(db.String(200), nullable=False)
    market_city     = db.Column(db.String(150))
    biz_type        = db.Column(db.String(80))
    owner_name      = db.Column(db.String(150))
    title           = db.Column(db.String(100))
    phone_office    = db.Column(db.String(30))
    phone_mobile    = db.Column(db.String(30))
    email           = db.Column(db.String(150))
    linkedin_url    = db.Column(db.String(300))
    facebook_url    = db.Column(db.String(300))
    website         = db.Column(db.String(200))
    year_est        = db.Column(db.String(10))
    approx_agents   = db.Column(db.String(20))
    priority        = db.Column(db.String(20), default='Medium')
    campaign_status = db.Column(db.String(40), default='Active')
    current_month   = db.Column(db.Integer, default=0)
    notes           = db.Column(db.Text)
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by      = db.Column(db.Integer, db.ForeignKey('users.id'))
    created_by_user = db.relationship('User', back_populates='prospects')
    activities      = db.relationship('Activity', back_populates='prospect',
                                       cascade='all, delete-orphan', lazy='dynamic',
                                       order_by='Activity.activity_date.desc()')
    @property
    def last_contact(self):
        act = self.activities.first()
        return act.activity_date if act else None
    @property
    def activity_count(self): return self.activities.count()


class Activity(db.Model):
    __tablename__ = 'activities'
    id            = db.Column(db.Integer, primary_key=True)
    prospect_id   = db.Column(db.Integer, db.ForeignKey('prospects.id'), nullable=False)
    user_id       = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    activity_type = db.Column(db.String(40))
    month_number  = db.Column(db.Integer)
    subject       = db.Column(db.String(200))
    notes         = db.Column(db.Text)
    outcome       = db.Column(db.String(60))
    activity_date = db.Column(db.Date, default=date.today)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    prospect = db.relationship('Prospect', back_populates='activities')
    user     = db.relationship('User', back_populates='activities')


class CRMSettings(db.Model):
    """Shared CRM-wide settings — one row, admin-managed."""
    __tablename__ = 'crm_settings'
    id                = db.Column(db.Integer, primary_key=True)
    # Outlook / Microsoft 365 email
    email_smtp_server = db.Column(db.String(200), default='smtp.office365.com')
    email_smtp_port   = db.Column(db.Integer,     default=587)
    email_address     = db.Column(db.String(200), default='')
    email_password    = db.Column(db.String(500), default='')
    email_display_name= db.Column(db.String(100), default='ERA Wilder Realty')
    # Twilio SMS
    twilio_sid        = db.Column(db.String(200), default='')
    twilio_token      = db.Column(db.String(200), default='')
    twilio_phone      = db.Column(db.String(30),  default='')
    # Monthly reminder recipients (comma-separated emails)
    reminder_emails   = db.Column(db.Text, default='')
    reminders_enabled = db.Column(db.Boolean, default=False)
    updated_at        = db.Column(db.DateTime, default=datetime.utcnow)


@login_manager.user_loader
def load_user(user_id): return User.query.get(int(user_id))

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return f(*args, **kwargs)
    return decorated

# ── News helpers ──────────────────────────────────────────────────────────────
def _fetch_rss(url, max_items=6):
    """Fetch and parse an RSS feed, returns list of article dicts."""
    try:
        import feedparser
        feed = feedparser.parse(url)
        results = []
        for e in feed.entries[:max_items]:
            results.append({
                'title':     e.get('title', ''),
                'link':      e.get('link', ''),
                'published': e.get('published', ''),
                'source':    e.get('source', {}).get('title', ''),
                'summary':   e.get('summary', '')[:200] if e.get('summary') else '',
            })
        return results
    except Exception as ex:
        return []

def get_prospect_news(company_name, market_city='', max_items=5):
    key = f"prospect:{company_name}"
    now = time.time()
    if key in _news_cache and now - _news_cache[key][0] < NEWS_TTL:
        return _news_cache[key][1]
    query = f'"{company_name}" real estate'
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    items = _fetch_rss(url, max_items)
    _news_cache[key] = (now, items)
    return items

def get_ma_news(max_items=8):
    key = "ma_news"
    now = time.time()
    if key in _news_cache and now - _news_cache[key][0] < NEWS_TTL:
        return _news_cache[key][1]
    query = "South Carolina real estate brokerage merger acquisition 2026"
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    items = _fetch_rss(url, max_items)
    _news_cache[key] = (now, items)
    return items

# ── Email / SMS helpers ───────────────────────────────────────────────────────
def send_smtp_email(settings, to_email, subject, body_text, body_html=None):
    """Send email via Microsoft 365 SMTP. Returns (ok, error_msg)."""
    if not settings.email_address or not settings.email_password:
        return False, "Email not configured. Go to Settings to add your Microsoft 365 credentials."
    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From']    = f"{settings.email_display_name} <{settings.email_address}>"
        msg['To']      = to_email
        msg.attach(MIMEText(body_text, 'plain'))
        if body_html:
            msg.attach(MIMEText(body_html, 'html'))
        with smtplib.SMTP(settings.email_smtp_server, settings.email_smtp_port, timeout=15) as s:
            s.ehlo()
            s.starttls()
            s.login(settings.email_address, settings.email_password)
            s.sendmail(settings.email_address, to_email, msg.as_string())
        return True, None
    except Exception as e:
        return False, str(e)

def send_twilio_sms(settings, to_phone, body):
    """Send SMS via Twilio. Returns (ok, error_msg)."""
    if not settings.twilio_sid or not settings.twilio_token or not settings.twilio_phone:
        return False, "Twilio not configured. Go to Settings to add your credentials."
    try:
        from twilio.rest import Client
        client = Client(settings.twilio_sid, settings.twilio_token)
        msg = client.messages.create(body=body, from_=settings.twilio_phone, to=to_phone)
        return True, msg.sid
    except Exception as e:
        return False, str(e)

def get_settings():
    s = CRMSettings.query.first()
    if not s:
        s = CRMSettings()
        db.session.add(s)
        db.session.commit()
    return s

# ── Auth ──────────────────────────────────────────────────────────────────────
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user     = User.query.filter_by(email=email).first()
        if user and user.check_password(password) and user.is_active:
            login_user(user, remember=True)
            return redirect(request.args.get('next') or url_for('dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if User.query.count() > 0 and not (current_user.is_authenticated and current_user.is_admin):
        flash('Account creation is by invitation only. Contact your admin.', 'warning')
        return redirect(url_for('login'))
    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        role     = request.form.get('role', 'user')
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
        elif len(password) < 6:
            flash('Password must be at least 6 characters.', 'danger')
        else:
            if User.query.count() == 0:
                role = 'admin'
            u = User(name=name, email=email, role=role)
            u.set_password(password)
            db.session.add(u)
            db.session.commit()
            if not current_user.is_authenticated:
                login_user(u)
                return redirect(url_for('dashboard'))
            flash(f'Account created for {name}.', 'success')
            return redirect(url_for('admin_users'))
    return render_template('register.html')

# ── Dashboard ─────────────────────────────────────────────────────────────────
@app.route('/')
@login_required
def dashboard():
    total       = Prospect.query.count()
    active      = Prospect.query.filter_by(campaign_status='Active').count()
    in_neg      = Prospect.query.filter_by(campaign_status='In Negotiation').count()
    acquired    = Prospect.query.filter_by(campaign_status='Acquired').count()
    high_prio   = Prospect.query.filter_by(priority='High').count()
    recent_acts = (Activity.query.join(Prospect).join(User)
                   .order_by(Activity.created_at.desc()).limit(10).all())
    stage_counts = {m: Prospect.query.filter_by(current_month=m).count() for m in range(0, 13)}
    ma_news = get_ma_news()
    return render_template('dashboard.html', total=total, active=active,
        in_neg=in_neg, acquired=acquired, high_prio=high_prio,
        recent_acts=recent_acts, stage_counts=stage_counts, ma_news=ma_news)

# ── Prospects ─────────────────────────────────────────────────────────────────
@app.route('/prospects')
@login_required
def prospects():
    q      = request.args.get('q', '').strip()
    status = request.args.get('status', '')
    btype  = request.args.get('type', '')
    prio   = request.args.get('priority', '')
    month  = request.args.get('month', '')
    query  = Prospect.query
    if q:
        query = query.filter(db.or_(
            Prospect.company_name.ilike(f'%{q}%'),
            Prospect.owner_name.ilike(f'%{q}%'),
            Prospect.market_city.ilike(f'%{q}%')))
    if status: query = query.filter_by(campaign_status=status)
    if btype:  query = query.filter_by(biz_type=btype)
    if prio:   query = query.filter_by(priority=prio)
    if month:  query = query.filter_by(current_month=int(month))
    return render_template('prospects.html',
        prospects=query.order_by(Prospect.priority.desc(), Prospect.company_name).all(),
        q=q, status=status, btype=btype, prio=prio, month=month)

@app.route('/prospects/add', methods=['GET', 'POST'])
@login_required
def add_prospect():
    if request.method == 'POST':
        p = Prospect(
            company_name=request.form.get('company_name','').strip(),
            market_city=request.form.get('market_city','').strip(),
            biz_type=request.form.get('biz_type',''),
            owner_name=request.form.get('owner_name','').strip(),
            title=request.form.get('title','').strip(),
            phone_office=request.form.get('phone_office','').strip(),
            phone_mobile=request.form.get('phone_mobile','').strip(),
            email=request.form.get('email','').strip(),
            linkedin_url=request.form.get('linkedin_url','').strip(),
            facebook_url=request.form.get('facebook_url','').strip(),
            website=request.form.get('website','').strip(),
            year_est=request.form.get('year_est','').strip(),
            approx_agents=request.form.get('approx_agents','').strip(),
            priority=request.form.get('priority','Medium'),
            campaign_status=request.form.get('campaign_status','Active'),
            current_month=int(request.form.get('current_month',0)),
            notes=request.form.get('notes','').strip(),
            created_by=current_user.id,
        )
        db.session.add(p)
        db.session.commit()
        flash(f'Prospect "{p.company_name}" added.', 'success')
        return redirect(url_for('prospect_detail', pid=p.id))
    return render_template('prospect_form.html', prospect=None, action='Add')

@app.route('/prospects/<int:pid>')
@login_required
def prospect_detail(pid):
    p = Prospect.query.get_or_404(pid)
    news = get_prospect_news(p.company_name, p.market_city or '')
    return render_template('prospect_detail.html', p=p,
        activities=p.activities.all(), news=news)

@app.route('/prospects/<int:pid>/edit', methods=['GET', 'POST'])
@login_required
def edit_prospect(pid):
    p = Prospect.query.get_or_404(pid)
    if request.method == 'POST':
        p.company_name=request.form.get('company_name','').strip()
        p.market_city=request.form.get('market_city','').strip()
        p.biz_type=request.form.get('biz_type','')
        p.owner_name=request.form.get('owner_name','').strip()
        p.title=request.form.get('title','').strip()
        p.phone_office=request.form.get('phone_office','').strip()
        p.phone_mobile=request.form.get('phone_mobile','').strip()
        p.email=request.form.get('email','').strip()
        p.linkedin_url=request.form.get('linkedin_url','').strip()
        p.facebook_url=request.form.get('facebook_url','').strip()
        p.website=request.form.get('website','').strip()
        p.year_est=request.form.get('year_est','').strip()
        p.approx_agents=request.form.get('approx_agents','').strip()
        p.priority=request.form.get('priority','Medium')
        p.campaign_status=request.form.get('campaign_status','Active')
        p.current_month=int(request.form.get('current_month',0))
        p.notes=request.form.get('notes','').strip()
        p.updated_at=datetime.utcnow()
        db.session.commit()
        flash('Prospect updated.', 'success')
        return redirect(url_for('prospect_detail', pid=p.id))
    return render_template('prospect_form.html', prospect=p, action='Edit')

@app.route('/prospects/<int:pid>/delete', methods=['POST'])
@login_required
@admin_required
def delete_prospect(pid):
    p = Prospect.query.get_or_404(pid)
    name = p.company_name
    db.session.delete(p)
    db.session.commit()
    flash(f'"{name}" deleted.', 'info')
    return redirect(url_for('prospects'))

# ── Activities ────────────────────────────────────────────────────────────────
@app.route('/prospects/<int:pid>/activity/add', methods=['GET', 'POST'])
@login_required
def add_activity(pid):
    p = Prospect.query.get_or_404(pid)
    if request.method == 'POST':
        act = Activity(
            prospect_id=pid, user_id=current_user.id,
            activity_type=request.form.get('activity_type','Note'),
            month_number=int(request.form.get('month_number',0) or 0),
            subject=request.form.get('subject','').strip(),
            notes=request.form.get('notes','').strip(),
            outcome=request.form.get('outcome',''),
            activity_date=datetime.strptime(
                request.form.get('activity_date', str(date.today())), '%Y-%m-%d').date(),
        )
        db.session.add(act)
        if act.month_number and act.month_number > p.current_month:
            p.current_month = act.month_number
        p.updated_at = datetime.utcnow()
        db.session.commit()
        flash('Activity logged.', 'success')
        return redirect(url_for('prospect_detail', pid=pid))
    return render_template('activity_form.html', p=p, today=str(date.today()))

@app.route('/activities/<int:aid>/delete', methods=['POST'])
@login_required
def delete_activity(aid):
    act = Activity.query.get_or_404(aid)
    pid = act.prospect_id
    if act.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    db.session.delete(act)
    db.session.commit()
    flash('Activity deleted.', 'info')
    return redirect(url_for('prospect_detail', pid=pid))

# ── Send Email from CRM ───────────────────────────────────────────────────────
@app.route('/prospects/<int:pid>/send_email', methods=['POST'])
@login_required
def send_email(pid):
    p        = Prospect.query.get_or_404(pid)
    settings = get_settings()
    to_email = request.form.get('to_email', '').strip()
    subject  = request.form.get('subject', '').strip()
    body     = request.form.get('body', '').strip()
    month_num= int(request.form.get('month_number', 0) or 0)

    if not to_email:
        flash('Recipient email is required.', 'danger')
        return redirect(url_for('prospect_detail', pid=pid))

    ok, err = send_smtp_email(settings, to_email, subject, body)
    if ok:
        # Auto-log as activity
        act = Activity(prospect_id=pid, user_id=current_user.id,
            activity_type='Email', month_number=month_num,
            subject=subject, notes=body, outcome='Sent',
            activity_date=date.today())
        db.session.add(act)
        if month_num and month_num > p.current_month:
            p.current_month = month_num
        p.updated_at = datetime.utcnow()
        db.session.commit()
        flash(f'Email sent to {to_email} and logged.', 'success')
    else:
        flash(f'Email failed: {err}', 'danger')
    return redirect(url_for('prospect_detail', pid=pid))

# ── Send SMS from CRM ─────────────────────────────────────────────────────────
@app.route('/prospects/<int:pid>/send_sms', methods=['POST'])
@login_required
def send_sms(pid):
    p        = Prospect.query.get_or_404(pid)
    settings = get_settings()
    to_phone = request.form.get('to_phone', '').strip()
    body     = request.form.get('body', '').strip()
    month_num= int(request.form.get('month_number', 0) or 0)

    if not to_phone:
        flash('Phone number is required.', 'danger')
        return redirect(url_for('prospect_detail', pid=pid))

    ok, result = send_twilio_sms(settings, to_phone, body)
    if ok:
        act = Activity(prospect_id=pid, user_id=current_user.id,
            activity_type='SMS', month_number=month_num,
            subject=f'SMS to {to_phone}', notes=body, outcome='Sent',
            activity_date=date.today())
        db.session.add(act)
        if month_num and month_num > p.current_month:
            p.current_month = month_num
        p.updated_at = datetime.utcnow()
        db.session.commit()
        flash(f'SMS sent to {to_phone} and logged.', 'success')
    else:
        flash(f'SMS failed: {result}', 'danger')
    return redirect(url_for('prospect_detail', pid=pid))

# ── Settings ──────────────────────────────────────────────────────────────────
@app.route('/settings', methods=['GET', 'POST'])
@login_required
@admin_required
def settings():
    s = get_settings()
    if request.method == 'POST':
        s.email_smtp_server  = request.form.get('email_smtp_server', 'smtp.office365.com').strip()
        s.email_smtp_port    = int(request.form.get('email_smtp_port', 587))
        s.email_address      = request.form.get('email_address', '').strip()
        new_pw = request.form.get('email_password', '').strip()
        if new_pw:
            s.email_password = new_pw
        s.email_display_name = request.form.get('email_display_name', 'ERA Wilder Realty').strip()
        s.twilio_sid         = request.form.get('twilio_sid', '').strip()
        new_tok = request.form.get('twilio_token', '').strip()
        if new_tok:
            s.twilio_token   = new_tok
        s.twilio_phone       = request.form.get('twilio_phone', '').strip()
        s.reminder_emails    = request.form.get('reminder_emails', '').strip()
        s.reminders_enabled  = 'reminders_enabled' in request.form
        s.updated_at         = datetime.utcnow()
        db.session.commit()
        flash('Settings saved.', 'success')
        return redirect(url_for('settings'))
    return render_template('settings.html', s=s)

@app.route('/settings/test_email', methods=['POST'])
@login_required
@admin_required
def test_email():
    s = get_settings()
    to = request.form.get('test_to', s.email_address)
    ok, err = send_smtp_email(s, to,
        'ERA Wilder CRM — Test Email',
        'This is a test email from your ERA Wilder M&A CRM. Email is configured correctly!')
    if ok:
        flash(f'Test email sent to {to} successfully!', 'success')
    else:
        flash(f'Test failed: {err}', 'danger')
    return redirect(url_for('settings'))

@app.route('/settings/test_sms', methods=['POST'])
@login_required
@admin_required
def test_sms():
    s = get_settings()
    to = request.form.get('test_to', '').strip()
    if not to:
        flash('Enter a phone number to test.', 'warning')
        return redirect(url_for('settings'))
    ok, result = send_twilio_sms(s, to, 'ERA Wilder CRM test SMS — Twilio is connected!')
    if ok:
        flash(f'Test SMS sent to {to}!', 'success')
    else:
        flash(f'SMS test failed: {result}', 'danger')
    return redirect(url_for('settings'))

@app.route('/settings/send_reminders', methods=['POST'])
@login_required
@admin_required
def send_reminders():
    """Manually trigger monthly campaign reminder emails."""
    s = get_settings()
    if not s.reminder_emails:
        flash('No reminder email addresses configured.', 'warning')
        return redirect(url_for('settings'))

    prospects_due = Prospect.query.filter(
        Prospect.campaign_status == 'Active',
        Prospect.current_month < 12
    ).order_by(Prospect.priority.desc()).all()

    lines = ["ERA Wilder M&A Campaign — Monthly Outreach Reminder\n"]
    lines.append(f"You have {len(prospects_due)} active prospects due for outreach:\n")
    for p in prospects_due:
        next_month = p.current_month + 1
        lines.append(f"  • {p.company_name} ({p.market_city}) — Send Month {next_month} outreach")
        if p.owner_name and '—' not in p.owner_name:
            lines.append(f"    Contact: {p.owner_name}")
        if p.email:    lines.append(f"    Email: {p.email}")
        if p.phone_office: lines.append(f"    Phone: {p.phone_office}")
        lines.append("")
    lines.append("\nLog in to your CRM to view scripts and log activities:")
    lines.append("https://era-wilder-ma-crm-mhny.onrender.com")

    body = "\n".join(lines)
    recipients = [e.strip() for e in s.reminder_emails.split(',') if e.strip()]
    sent, failed = 0, 0
    for email in recipients:
        ok, _ = send_smtp_email(s, email, 'ERA Wilder M&A — Monthly Outreach Reminder', body)
        if ok: sent += 1
        else:  failed += 1
    flash(f'Reminders sent: {sent} succeeded, {failed} failed.', 'success' if not failed else 'warning')
    return redirect(url_for('settings'))

# ── Admin ─────────────────────────────────────────────────────────────────────
@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    return render_template('admin_users.html', users=User.query.order_by(User.name).all())

@app.route('/admin/users/<int:uid>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_user(uid):
    u = User.query.get_or_404(uid)
    if u.id == current_user.id:
        flash("You can't deactivate yourself.", 'warning')
    else:
        u.is_active = not u.is_active
        db.session.commit()
        flash(f'{"Activated" if u.is_active else "Deactivated"} {u.name}.', 'success')
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:uid>/role', methods=['POST'])
@login_required
@admin_required
def change_role(uid):
    u = User.query.get_or_404(uid)
    if u.id == current_user.id:
        flash("You can't change your own role.", 'warning')
    else:
        u.role = request.form.get('role', 'user')
        db.session.commit()
        flash(f'{u.name} is now a {u.role}.', 'success')
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:uid>/delete', methods=['POST'])
@login_required
@admin_required
def delete_user(uid):
    u = User.query.get_or_404(uid)
    if u.id == current_user.id:
        flash("You can't delete yourself.", 'warning')
    else:
        db.session.delete(u)
        db.session.commit()
        flash(f'User {u.name} deleted.', 'info')
    return redirect(url_for('admin_users'))

# ── Errors ────────────────────────────────────────────────────────────────────
@app.errorhandler(403)
def forbidden(e):
    return render_template('error.html', code=403, msg='Access denied.'), 403
@app.errorhandler(404)
def not_found(e):
    return render_template('error.html', code=404, msg='Page not found.'), 404

# ── Init DB ───────────────────────────────────────────────────────────────────
def seed_prospects():
    if Prospect.query.count() > 0:
        return
    admin = User.query.filter_by(role='admin').first()
    if not admin:
        return
    data = [
        dict(company_name="Aiken Properties, Inc.", market_city="Aiken, SC",
             biz_type="Residential Brokerage", owner_name="Paula Blessing",
             title="Owner / Broker", phone_office="(803) 642-5900",
             facebook_url="facebook.com/aikenprop", website="aikenproperties.com",
             priority="Medium", campaign_status="Active",
             notes="Local independent; Laura Blessing-Thomas is BIC"),
        dict(company_name='Fox & Hound Realty, Inc.', market_city="Aiken, SC",
             biz_type="Residential Brokerage", owner_name='William "Billy" Benton',
             title="Owner / Broker", phone_office="(803) 649-0045",
             phone_mobile="(803) 215-6166", website="foxandhoundrealty.com",
             priority="Medium", campaign_status="Active",
             notes="Full-service residential; also does property management"),
        dict(company_name="Blanchard & Calhoun Real Estate", market_city="Aiken, SC / Augusta, GA",
             biz_type="Residential Brokerage", owner_name="— Research needed —",
             title="Principal / Owner", phone_office="(706) 868-3515",
             email="abowles@blanchardandcalhoun.com",
             facebook_url="facebook.com/blanchardandcalhoun",
             website="blanchardandcalhoun.com", year_est="1919", approx_agents="165+",
             priority="High", campaign_status="Active",
             notes="Major target — 100+ yr history, 165 agents, Aiken & Augusta markets"),
        dict(company_name="Maison Real Estate", market_city="Charleston, SC",
             biz_type="Residential Brokerage",
             owner_name="Leslie Turner / Mary Lou Wertz", title="Founders / BIC",
             phone_office="(843) 720-7771",
             linkedin_url="linkedin.com/in/mary-lou-wertz-3a43654b",
             website="maisonchs.com", priority="Medium", campaign_status="Active",
             notes="Women-owned boutique; 18 N Adger Wharf, Charleston"),
        dict(company_name="AgentOwned Realty Co.", market_city="Mt. Pleasant / Charleston / Summerville, SC",
             biz_type="Residential Brokerage", owner_name="Boyd Loadholt",
             title="Founder / CEO", phone_office="(843) 884-7300",
             phone_mobile="(843) 725-5041", email="Boyd@AgentOwnedRealty.com",
             website="agentowned.com", priority="High", campaign_status="Active",
             notes="Agent-owned model; BIC Summerville: Ralph Wetherell III (843) 725-1000"),
        dict(company_name="Yip Premier Real Estate, LLC", market_city="Columbia, SC",
             biz_type="Residential Brokerage", owner_name="Karen (Chui) Yip",
             title="Owner / BIC", phone_office="(803) 388-8798",
             phone_mobile="(803) 546-2112",
             linkedin_url="linkedin.com/in/chui-karen-yip-aa7a17b",
             facebook_url="facebook.com/YipPremierRealEstate",
             website="sellingcolumbiasc.com", year_est="2013",
             priority="Medium", campaign_status="Active",
             notes="Also operates Yip Property Management — dual residential + PM target"),
        dict(company_name="Olivia Cooley Real Estate", market_city="Columbia, SC",
             biz_type="Residential Brokerage", owner_name="Olivia Cooley",
             title="Owner / Broker", website="oliviacooley.com",
             priority="Low", campaign_status="Active",
             notes="Independent boutique in Columbia area — research contact info"),
        dict(company_name="Crown Property Management", market_city="West Columbia / Lexington, SC",
             biz_type="Property Management", owner_name="Charmaine Stark",
             title="Owner", phone_office="(803) 796-7676",
             email="crownpropertysc@gmail.com", website="crownproperty.org",
             year_est="2008", priority="Medium", campaign_status="Active",
             notes="Family-owned; 38+ yrs PM experience; 1523 Sunset Blvd, W. Columbia"),
        dict(company_name="Cantey & Company, Inc.", market_city="Columbia, SC",
             biz_type="Property Management", owner_name="Billy Cantey",
             title="President", phone_office="(803) 256-7150",
             linkedin_url="linkedin.com/in/billy-cantey-3b479530",
             facebook_url="facebook.com/canteyco",
             website="cantey.com", year_est="1977", priority="High", campaign_status="Active",
             notes="Family-owned 40+ yrs; major Columbia PM company; serves Richland + Lexington"),
        dict(company_name="Property Consultants of Columbia, LLC",
             market_city="Columbia / Irmo / Lexington, SC",
             biz_type="Property Management", owner_name="Susan Crosby",
             title="Owner", phone_office="(803) 445-1570",
             facebook_url="facebook.com/PropertyConsultantsColumbia",
             website="pccolumbia.com", year_est="1989", priority="Medium", campaign_status="Active",
             notes="Long-tenured independent since 1989; Richland + Lexington; PM + sales"),
        dict(company_name="SCBRS, LLC", market_city="Columbia / Lexington, SC",
             biz_type="Property Management", owner_name="Brian Sorrell",
             title="Broker-in-Charge", phone_office="(803) 394-5144",
             linkedin_url="linkedin.com/company/scbrsrealeestatesaleandpropertymanagement",
             facebook_url="facebook.com/SCBuyRentSell",
             website="scbrs.com", year_est="2008", priority="Medium", campaign_status="Active",
             notes="PM + residential sales; 2740 Devine St, Columbia — research owner info"),
        dict(company_name="Affinity Management", market_city="Columbia / Charleston, SC",
             biz_type="Property Management", owner_name="— Research needed —",
             title="Owner / Principal", website="affinitymanagement.net",
             priority="Low", campaign_status="Active",
             notes="Dual-market PM (Columbia + Charleston); research ownership"),
        dict(company_name="The Shandon Group", market_city="Columbia, SC",
             biz_type="Property Management", owner_name="— Research needed —",
             title="Owner / Principal", website="theshandongroup.com",
             priority="Low", campaign_status="Active",
             notes="Rental properties + PM in Columbia; research ownership"),
    ]
    for d in data:
        db.session.add(Prospect(created_by=admin.id, **d))
    db.session.commit()

def ensure_admin():
    """Promote the owner email to admin automatically if they exist."""
    try:
        owner = User.query.filter_by(email='bradham.wilder@gmail.com').first()
        if owner and owner.role != 'admin':
            owner.role = 'admin'
            db.session.commit()
            print(f"Auto-promoted {owner.email} to admin.")
    except Exception as e:
        print(f"ensure_admin warning: {e}")

def init_db():
    try:
        db.create_all()
        seed_prospects()
        get_settings()  # ensure settings row exists
        ensure_admin()  # make sure owner account is always admin
    except Exception as e:
        print(f"DB init warning: {e}")

@app.before_request
def startup():
    app.before_request_funcs[None].remove(startup)
    init_db()

if __name__ == '__main__':
    with app.app_context():
        init_db()
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
