import os
from datetime import datetime, date
from flask import (Flask, render_template, redirect, url_for, request,
                   flash, jsonify, abort)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                          login_required, current_user)
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps

# ── App & Config ─────────────────────────────────────────────────────────────
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'era-wilder-crm-secret-2026')
db_url = os.environ.get('DATABASE_URL', 'sqlite:///era_crm.db')
# Render gives postgres:// but SQLAlchemy needs postgresql://
if db_url.startswith('postgres://'):
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'

# ── Models ────────────────────────────────────────────────────────────────────
class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id            = db.Column(db.Integer, primary_key=True)
    name          = db.Column(db.String(100), nullable=False)
    email         = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role          = db.Column(db.String(20), default='user')  # 'admin' or 'user'
    is_active     = db.Column(db.Boolean, default=True)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)

    activities    = db.relationship('Activity', back_populates='user', lazy='dynamic')
    prospects     = db.relationship('Prospect', back_populates='created_by_user', lazy='dynamic')

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)

    @property
    def is_admin(self):
        return self.role == 'admin'


class Prospect(db.Model):
    __tablename__ = 'prospects'
    id              = db.Column(db.Integer, primary_key=True)
    company_name    = db.Column(db.String(200), nullable=False)
    market_city     = db.Column(db.String(150))
    biz_type        = db.Column(db.String(80))   # Residential / PM / Both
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
    priority        = db.Column(db.String(20), default='Medium')  # High / Medium / Low
    campaign_status = db.Column(db.String(40), default='Active')
    # Active / Paused / Passed / In Negotiation / Acquired
    current_month   = db.Column(db.Integer, default=0)   # 0 = not started, 1-12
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
    def activity_count(self):
        return self.activities.count()


class Activity(db.Model):
    __tablename__ = 'activities'
    id              = db.Column(db.Integer, primary_key=True)
    prospect_id     = db.Column(db.Integer, db.ForeignKey('prospects.id'), nullable=False)
    user_id         = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    activity_type   = db.Column(db.String(40))
    # Email / Phone Call / LinkedIn DM / Facebook DM / Meeting / Note
    month_number    = db.Column(db.Integer)   # 1-12 campaign month
    subject         = db.Column(db.String(200))
    notes           = db.Column(db.Text)
    outcome         = db.Column(db.String(60))
    # Sent / No Response / Responded Positively / Responded Negatively / Meeting Booked
    activity_date   = db.Column(db.Date, default=date.today)
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)

    prospect = db.relationship('Prospect', back_populates='activities')
    user     = db.relationship('User', back_populates='activities')


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ── Decorators ────────────────────────────────────────────────────────────────
def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return f(*args, **kwargs)
    return decorated

# ── Auth Routes ───────────────────────────────────────────────────────────────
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
            next_page = request.args.get('next')
            return redirect(next_page or url_for('dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    # Only admins can reach this page, OR no users exist yet (first setup)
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
            # First user is always admin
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
    recent_acts = (Activity.query
                   .join(Prospect).join(User)
                   .order_by(Activity.created_at.desc())
                   .limit(10).all())
    stage_counts = {}
    for m in range(0, 13):
        stage_counts[m] = Prospect.query.filter_by(current_month=m).count()
    return render_template('dashboard.html',
        total=total, active=active, in_neg=in_neg, acquired=acquired,
        high_prio=high_prio, recent_acts=recent_acts, stage_counts=stage_counts)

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
        query = query.filter(
            db.or_(Prospect.company_name.ilike(f'%{q}%'),
                   Prospect.owner_name.ilike(f'%{q}%'),
                   Prospect.market_city.ilike(f'%{q}%')))
    if status:
        query = query.filter_by(campaign_status=status)
    if btype:
        query = query.filter_by(biz_type=btype)
    if prio:
        query = query.filter_by(priority=prio)
    if month:
        query = query.filter_by(current_month=int(month))
    prospects_list = query.order_by(
        Prospect.priority.desc(), Prospect.company_name).all()
    return render_template('prospects.html', prospects=prospects_list,
        q=q, status=status, btype=btype, prio=prio, month=month)

@app.route('/prospects/add', methods=['GET', 'POST'])
@login_required
def add_prospect():
    if request.method == 'POST':
        p = Prospect(
            company_name    = request.form.get('company_name', '').strip(),
            market_city     = request.form.get('market_city', '').strip(),
            biz_type        = request.form.get('biz_type', ''),
            owner_name      = request.form.get('owner_name', '').strip(),
            title           = request.form.get('title', '').strip(),
            phone_office    = request.form.get('phone_office', '').strip(),
            phone_mobile    = request.form.get('phone_mobile', '').strip(),
            email           = request.form.get('email', '').strip(),
            linkedin_url    = request.form.get('linkedin_url', '').strip(),
            facebook_url    = request.form.get('facebook_url', '').strip(),
            website         = request.form.get('website', '').strip(),
            year_est        = request.form.get('year_est', '').strip(),
            approx_agents   = request.form.get('approx_agents', '').strip(),
            priority        = request.form.get('priority', 'Medium'),
            campaign_status = request.form.get('campaign_status', 'Active'),
            current_month   = int(request.form.get('current_month', 0)),
            notes           = request.form.get('notes', '').strip(),
            created_by      = current_user.id,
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
    activities = p.activities.all()
    return render_template('prospect_detail.html', p=p, activities=activities)

@app.route('/prospects/<int:pid>/edit', methods=['GET', 'POST'])
@login_required
def edit_prospect(pid):
    p = Prospect.query.get_or_404(pid)
    if request.method == 'POST':
        p.company_name    = request.form.get('company_name', '').strip()
        p.market_city     = request.form.get('market_city', '').strip()
        p.biz_type        = request.form.get('biz_type', '')
        p.owner_name      = request.form.get('owner_name', '').strip()
        p.title           = request.form.get('title', '').strip()
        p.phone_office    = request.form.get('phone_office', '').strip()
        p.phone_mobile    = request.form.get('phone_mobile', '').strip()
        p.email           = request.form.get('email', '').strip()
        p.linkedin_url    = request.form.get('linkedin_url', '').strip()
        p.facebook_url    = request.form.get('facebook_url', '').strip()
        p.website         = request.form.get('website', '').strip()
        p.year_est        = request.form.get('year_est', '').strip()
        p.approx_agents   = request.form.get('approx_agents', '').strip()
        p.priority        = request.form.get('priority', 'Medium')
        p.campaign_status = request.form.get('campaign_status', 'Active')
        p.current_month   = int(request.form.get('current_month', 0))
        p.notes           = request.form.get('notes', '').strip()
        p.updated_at      = datetime.utcnow()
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
            prospect_id   = pid,
            user_id       = current_user.id,
            activity_type = request.form.get('activity_type', 'Note'),
            month_number  = int(request.form.get('month_number', 0) or 0),
            subject       = request.form.get('subject', '').strip(),
            notes         = request.form.get('notes', '').strip(),
            outcome       = request.form.get('outcome', ''),
            activity_date = datetime.strptime(
                request.form.get('activity_date', str(date.today())), '%Y-%m-%d').date(),
        )
        db.session.add(act)
        # Auto-advance campaign month if this activity is for a later month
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

# ── Admin ─────────────────────────────────────────────────────────────────────
@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    users = User.query.order_by(User.name).all()
    return render_template('admin_users.html', users=users)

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
    new_role = request.form.get('role', 'user')
    if u.id == current_user.id:
        flash("You can't change your own role.", 'warning')
    else:
        u.role = new_role
        db.session.commit()
        flash(f'{u.name} is now a {new_role}.', 'success')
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

# ── Error Handlers ────────────────────────────────────────────────────────────
@app.errorhandler(403)
def forbidden(e):
    return render_template('error.html', code=403,
        msg='You do not have permission to access this page.'), 403

@app.errorhandler(404)
def not_found(e):
    return render_template('error.html', code=404,
        msg='The page you requested was not found.'), 404

# ── Init DB & Seed Data ───────────────────────────────────────────────────────
def seed_prospects():
    """Pre-load the 13 M&A prospects researched for ERA Wilder Realty."""
    if Prospect.query.count() > 0:
        return
    admin = User.query.filter_by(role='admin').first()
    if not admin:
        return
    prospects_data = [
        # Residential Brokerages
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
        # Property Management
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
             website="cantey.com", year_est="1977",
             priority="High", campaign_status="Active",
             notes="Family-owned 40+ yrs; major Columbia PM company; serves Richland + Lexington"),
        dict(company_name="Property Consultants of Columbia, LLC",
             market_city="Columbia / Irmo / Lexington, SC",
             biz_type="Property Management", owner_name="Susan Crosby",
             title="Owner", phone_office="(803) 445-1570",
             facebook_url="facebook.com/PropertyConsultantsColumbia",
             website="pccolumbia.com", year_est="1989",
             priority="Medium", campaign_status="Active",
             notes="Long-tenured independent since 1989; Richland + Lexington; PM + sales"),
        dict(company_name="SCBRS, LLC", market_city="Columbia / Lexington, SC",
             biz_type="Property Management", owner_name="Brian Sorrell",
             title="Broker-in-Charge", phone_office="(803) 394-5144",
             linkedin_url="linkedin.com/company/scbrsrealeestatesaleandpropertymanagement",
             facebook_url="facebook.com/SCBuyRentSell",
             website="scbrs.com", year_est="2008",
             priority="Medium", campaign_status="Active",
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
    for pd in prospects_data:
        db.session.add(Prospect(created_by=admin.id, **pd))
    db.session.commit()

def init_db():
    """Initialize database tables and seed data. Safe to call multiple times."""
    try:
        db.create_all()
        seed_prospects()
    except Exception as e:
        print(f"DB init warning: {e}")

# Initialize on first request (works on both SQLite and PostgreSQL)
@app.before_request
def startup():
    app.before_request_funcs[None].remove(startup)
    init_db()

if __name__ == '__main__':
    with app.app_context():
        init_db()
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
