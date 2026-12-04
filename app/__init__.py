from flask import Flask, render_template
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from config import Config
from flasgger import Swagger
from flask_talisman import Talisman
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_cors import CORS
import os
import logging
import time

# In-memory dictionary cache for SystemSetting
_settings_cache = {
    'data': None,
    'expires_at': 0
}

def _get_cached_global_settings():
    now = time.time()
    if _settings_cache['data'] is None or now > _settings_cache['expires_at']:
        from app.models.models import SystemSetting
        try:
            settings = SystemSetting.query.first()
            if settings:
                _settings_cache['data'] = {
                    'theme_color': settings.theme_color or 'blue',
                    'logo_path': settings.logo_path or 'img/logo.png',
                    'favicon_path': settings.favicon_path or '',
                    'login_banner_path': settings.login_banner_path or 'img/login_hero.png',
                    'default_layout': settings.default_layout or 'sidebar',
                    'typography': settings.typography or 'Inter',
                    'terms_conditions_url': settings.terms_conditions_url or '',
                    'company_name': settings.company_name or '',
                    'company_address': settings.company_address or '',
                    'company_phone': settings.company_phone or ''
                }
            else:
                _settings_cache['data'] = {
                    'theme_color': 'blue',
                    'logo_path': 'img/logo.png',
                    'favicon_path': '',
                    'login_banner_path': 'img/login_hero.png',
                    'default_layout': 'sidebar',
                    'typography': 'Inter',
                    'terms_conditions_url': '',
                    'company_name': '',
                    'company_address': '',
                    'company_phone': ''
                }
        except Exception:
            return {
                'theme_color': 'blue',
                'logo_path': 'img/logo.png',
                'favicon_path': '',
                'login_banner_path': 'img/login_hero.png',
                'default_layout': 'sidebar',
                'typography': 'Inter',
                'terms_conditions_url': '',
                'company_name': '',
                'company_address': '',
                'company_phone': ''
            }
        _settings_cache['expires_at'] = now + 300 # Cache for 5 minutes
    return _settings_cache['data']

def clear_settings_cache():
    global _settings_cache
    _settings_cache['data'] = None
    _settings_cache['expires_at'] = 0
    _group_settings_cache.clear()


# Customer overrides, cached per customer ID: {group_id: (expires_at, {field: value})}
_group_settings_cache = {}
_GROUP_DISPLAY_FIELDS = ('theme_color', 'logo_path', 'favicon_path', 'default_layout', 'typography', 'terms_conditions_url',
                         'company_name', 'company_address', 'company_phone', 'incoterm_rules', 'door_countries')


def get_cached_system_settings(user=None):
    """Display settings; for a logged-in customer or customer admin, their customer's overrides win."""
    data = _get_cached_global_settings()
    if user is None or not getattr(user, 'is_authenticated', False) or user.role == 'super_admin':
        return data
    try:
        from app.access import group_ids
        ids = sorted(group_ids(user))
        if not ids:
            return data
        now = time.time()
        overrides = None
        for gid in ids:
            cached = _group_settings_cache.get(gid)
            if cached and now < cached[0]:
                overrides = cached[1]
            else:
                from app.models.models import CustomerSetting
                row = CustomerSetting.query.filter_by(group_id=gid).first()
                overrides = {f: getattr(row, f) for f in _GROUP_DISPLAY_FIELDS if getattr(row, f)} if row else None
                _group_settings_cache[gid] = (now + 300, overrides)
            if overrides is not None:
                break
        return {**data, **overrides} if overrides else data
    except Exception:
        return data


db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message_category = 'info'
SWAGGER_CONFIG = {
    "headers": [],
    "specs": [
        {
            "endpoint": 'apispec_1',
            "route": '/apispec_1.json',
            "rule_filter": lambda rule: True,
            "model_filter": lambda model: True,
        }
    ],
    "static_url_path": "/flasgger_static",
    "swagger_ui": True,
    "specs_route": "/apidocs/",
    "securityDefinitions": {
        "ApiKeyAuth": {
            "type": "apiKey",
            "name": "Authorization",
            "in": "header",
            "description": "Enter: **1** (the shared Atlas ERP token)"
        }
    }
}
swagger = Swagger(config=SWAGGER_CONFIG)
talisman = Talisman()
limiter = Limiter(key_func=get_remote_address)

def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    from app.services.erp_client import validate_erp_config
    validate_erp_config(app)

    # Set up basic JSON logging structure
    if not app.debug:
        try:
            from pythonjsonlogger import jsonlogger
            logHandler = logging.StreamHandler()
            formatter = jsonlogger.JsonFormatter()
            logHandler.setFormatter(formatter)
            app.logger.addHandler(logHandler)
            app.logger.setLevel(logging.INFO)
        except ImportError:
            pass

    db.init_app(app)
    login_manager.init_app(app)
    swagger.init_app(app)
    
    # Initialize security extensions
    talisman.init_app(app, content_security_policy=False) # Disabled CSP temporarily to avoid breaking inline scripts
    limiter.init_app(app)
    CORS(app, supports_credentials=True, origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:5173", "http://127.0.0.1:5173"])

    # Ensure upload folder exists
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])

    @app.cli.command("init-db")
    def init_db_command():
        """Initialize database and seed data"""
        with app.app_context():
            from app.models import models
            try:
                db.create_all()
            except Exception as e:
                app.logger.warning(f"Skipping auto-table creation: {e}")
            # Safe self-healing SQLite column alteration
            try:
                db.session.execute(db.text("ALTER TABLE system_setting ADD COLUMN default_layout VARCHAR(50) DEFAULT 'sidebar';"))
                db.session.commit()
            except Exception:
                db.session.rollback()
                
            # Safe self-healing for login_banner_path
            try:
                db.session.execute(db.text("ALTER TABLE system_setting ADD login_banner_path VARCHAR(255) DEFAULT 'img/login_hero.png';"))
                db.session.commit()
            except Exception:
                db.session.rollback()

            # Safe self-healing for SMTP columns
            for col, col_type in [
                ('favicon_path', 'VARCHAR(255) NULL'),
                ('smtp_server', 'VARCHAR(255) NULL'),
                ('smtp_port', 'INTEGER DEFAULT 587'),
                ('smtp_user', 'VARCHAR(255) NULL'),
                ('smtp_password', 'VARCHAR(255) NULL'),
                ('receiver_email', 'VARCHAR(255) NULL'),
                ('typography', "VARCHAR(100) DEFAULT 'Inter'"),
                ('incoterm_rules', 'TEXT NULL'),
                ('branch_notifications', 'TEXT NULL'),
                ('booking_transport_mode', 'VARCHAR(20) NULL'),
                ('booking_equipment_type', 'VARCHAR(20) NULL'),
                ('booking_cargo_classification', 'VARCHAR(20) NULL'),
                ('booking_movement_lcl', 'VARCHAR(20) NULL'),
                ('booking_movement_fcl', 'VARCHAR(20) NULL'),
                ('booking_payment_method', 'VARCHAR(20) NULL')
            ]:
                try:
                    db.session.execute(db.text(f"ALTER TABLE system_setting ADD {col} {col_type};"))
                    db.session.commit()
                except Exception:
                    db.session.rollback()

            # Booking defaults + party columns for customer_setting / booking (deploy parity)
            for tbl, col, col_type in [
                ('customer_setting', 'booking_transport_mode', 'VARCHAR(20) NULL'),
                ('customer_setting', 'booking_equipment_type', 'VARCHAR(20) NULL'),
                ('customer_setting', 'booking_cargo_classification', 'VARCHAR(20) NULL'),
                ('customer_setting', 'booking_movement_lcl', 'VARCHAR(20) NULL'),
                ('customer_setting', 'booking_movement_fcl', 'VARCHAR(20) NULL'),
                ('customer_setting', 'booking_payment_method', 'VARCHAR(20) NULL'),
                ('booking', 'special_instructions', 'VARCHAR(MAX) NULL'),
                ('booking', 'shipper_company', 'VARCHAR(200) NULL'),
                ('booking', 'shipper_contact', 'VARCHAR(150) NULL'),
                ('booking', 'shipper_address', 'VARCHAR(MAX) NULL'),
                ('booking', 'shipper_email', 'VARCHAR(150) NULL'),
                ('booking', 'shipper_phone', 'VARCHAR(50) NULL'),
                ('booking', 'consignee_company', 'VARCHAR(200) NULL'),
                ('booking', 'consignee_contact', 'VARCHAR(150) NULL'),
                ('booking', 'consignee_address', 'VARCHAR(MAX) NULL'),
                ('booking', 'consignee_email', 'VARCHAR(150) NULL'),
                ('booking', 'consignee_phone', 'VARCHAR(50) NULL'),
                ('booking', 'notify_company', 'VARCHAR(200) NULL'),
                ('booking', 'notify_email', 'VARCHAR(150) NULL'),
            ]:
                try:
                    db.session.execute(db.text(f"ALTER TABLE {tbl} ADD {col} {col_type};"))
                    db.session.commit()
                except Exception:
                    db.session.rollback()

            try:
                db.session.execute(db.text("ALTER TABLE customer_setting ADD branch_notifications TEXT NULL;"))
                db.session.commit()
            except Exception:
                db.session.rollback()

            try:
                db.session.execute(db.text("ALTER TABLE customer_setting ADD favicon_path VARCHAR(255) NULL;"))
                db.session.commit()
            except Exception:
                db.session.rollback()

            # Safe self-healing for user columns
            for col, col_type in [
                ('email_verified', 'BOOLEAN DEFAULT 0'),
                ('email_token_expiry', 'DATETIME NULL'),
                ('password_reset_token', 'VARCHAR(256) NULL'),
                ('password_reset_token_expiry', 'DATETIME NULL'),
                ('deactivation_reason', 'VARCHAR(1000) NULL'),
                ('rejection_reason', 'VARCHAR(1000) NULL'),
                ('erp_contact_id', 'INTEGER NULL')
            ]:
                try:
                    db.session.execute(db.text(f"ALTER TABLE user ADD {col} {col_type};"))
                    db.session.commit()
                except Exception:
                    db.session.rollback()

            # The old 'admin' role is now 'customer_admin'
            try:
                db.session.execute(db.text("UPDATE [user] SET role = 'customer_admin' WHERE role = 'admin';"))
                db.session.commit()
            except Exception:
                db.session.rollback()

            # Drop the retired user.department column
            try:
                db.session.execute(db.text("ALTER TABLE [user] DROP COLUMN department;"))
                db.session.commit()
            except Exception:
                db.session.rollback()

            # Safe self-healing for booking columns
            try:
                db.session.execute(db.text("ALTER TABLE [booking] ADD uuid VARCHAR(100) NULL;"))
                db.session.commit()
            except Exception:
                db.session.rollback()
                try:
                    db.session.execute(db.text("ALTER TABLE booking ADD COLUMN uuid VARCHAR(100) NULL;"))
                    db.session.commit()
                except Exception:
                    db.session.rollback()
            try:
                s = SystemSetting.query.first()
                if not s:
                    db.session.add(SystemSetting(theme_color='blue', logo_path='img/logo.png', default_layout='sidebar', typography='Inter'))
                    db.session.commit()
                elif not s.typography:
                    s.typography = 'Inter'
                    db.session.commit()
            except Exception:
                db.session.rollback()

    @app.context_processor
    def inject_system_settings():
        from flask import url_for
        from flask_login import current_user
        settings_data = get_cached_system_settings(current_user)
        
        theme = settings_data.get('theme_color', 'blue')
        logo = settings_data.get('logo_path', 'img/logo.png')
        banner = settings_data.get('login_banner_path', 'img/login_hero.png')
        layout = settings_data.get('default_layout', 'sidebar')
        typography = settings_data.get('typography', 'Inter')
        terms_url = settings_data.get('terms_conditions_url', '')
        incoterm_rules = settings_data.get('incoterm_rules')
        door_countries = settings_data.get('door_countries')
        
        logo_url = url_for('static', filename=logo)
        favicon = settings_data.get('favicon_path') or ''
        favicon_url = url_for('static', filename=favicon) if favicon else ''
        banner_url = url_for('static', filename=banner) if banner else url_for('static', filename='img/login_hero.png')
        return {
            'system_theme': theme,
            'system_logo_url': logo_url,
            'system_favicon_url': favicon_url,
            'system_banner_url': banner_url,
            'system_layout': layout,
            'system_typography': typography,
            'system_terms_url': terms_url,
            'system_incoterm_rules': incoterm_rules,
            'system_door_countries': door_countries,
            'system_company_name': settings_data.get('company_name') or ''
        }

    from app.routes.auth import auth
    from app.routes.admin import admin
    from app.routes.customer import customer
    from app.routes.edi import edi
    from app.routes.notices import notices
    from app.routes.billing import billing
    from app.routes.soa import soa_bp
    from app.routes.ap_invoices import ap_invoices_bp
    from app.routes.api import api_bp

    app.register_blueprint(auth, url_prefix='/auth')
    app.register_blueprint(admin, url_prefix='/admin')
    app.register_blueprint(customer, url_prefix='/customer')
    app.register_blueprint(edi, url_prefix='/edi')
    app.register_blueprint(notices, url_prefix='/notices')
    app.register_blueprint(billing, url_prefix='/billing')
    app.register_blueprint(soa_bp, url_prefix='/soa')
    app.register_blueprint(ap_invoices_bp, url_prefix='/ap-invoices')
    app.register_blueprint(api_bp, url_prefix='/api')

    # Remove second db.create_all block as it is moved to CLI
    @app.errorhandler(404)
    def not_found(e):
        return render_template("errors/404.html") if os.path.exists(os.path.join(app.template_folder, 'errors/404.html')) else "404 Not Found", 404

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        app.logger.error(e, exc_info=True)
        return render_template("errors/500.html") if os.path.exists(os.path.join(app.template_folder, 'errors/500.html')) else "500 Internal Server Error", 500

    from flask import redirect, url_for
    from flask_login import current_user

    @app.route('/')
    def index():
        if current_user.is_authenticated:
            if current_user.role in ('super_admin', 'customer_admin'):
                return redirect(url_for('admin.dashboard'))
            return redirect(url_for('customer.dashboard'))
        return redirect(url_for('auth.login'))

    # Legacy Redirects to prevent 404s after blueprint prefixing
    @app.route('/login')
    def legacy_login(): return redirect(url_for('auth.login'))
    
    @app.route('/register')
    def legacy_register(): return redirect(url_for('auth.register'))
    
    @app.route('/dashboard')
    def legacy_dashboard():
        if current_user.is_authenticated:
            if current_user.role in ('super_admin', 'customer_admin'): return redirect(url_for('admin.dashboard'))
            return redirect(url_for('customer.dashboard'))
        return redirect(url_for('auth.login'))

    @app.context_processor
    def inject_company_details():
        return dict(company=app.config.get('COMPANY_DETAILS'))

    # Prevent browser from caching authenticated pages.
    # After logout, pressing Back will NOT show the old page.
    @app.after_request
    def no_cache_for_auth_pages(response):
        from flask_login import current_user
        if current_user.is_authenticated:
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
        return response

    return app


def seed_lookups():
    from app.models.models import Lookup
    
    # Check if empty
    try:
        if Lookup.query.first():
            return
    except Exception as e:
        print("Lookup table check failed, will try after tables created:", e)
        return
        
    initial_lookups = [
        # Currency
        ('currency', 'USD', 'US Dollar', None),
        ('currency', 'EUR', 'Euro', None),
        ('currency', 'GBP', 'British Pound', None),
        ('currency', 'AED', 'UAE Dirham', None),
        ('currency', 'INR', 'Indian Rupee', None),
        ('currency', 'CNY', 'Chinese Yuan', None),
        ('currency', 'SGD', 'Singapore Dollar', None),
        ('currency', 'JPY', 'Japanese Yen', None),
        
        # Weight UOM
        ('weight_uom', 'KG', 'Kilograms', None),
        ('weight_uom', 'LB', 'Pounds', None),
        ('weight_uom', 'MT', 'Metric Ton', None),
        ('weight_uom', 'TON', 'Short Ton', None),
        
        # Volume UOM
        ('volume_uom', 'CBM', 'Cubic Metre', None),
        ('volume_uom', 'CFT', 'Cubic Feet', None),
        ('volume_uom', 'LTR', 'Litres', None),
        
        # Freight Terms
        ('freight_terms', 'prepaid', 'Prepaid', None),
        ('freight_terms', 'collect', 'Collect', None),
        ('freight_terms', 'third_party', 'Third Party', None),
        
        # Incoterms
        ('incoterm', 'FCA', 'FCA - Free Carrier', None),
        ('incoterm', 'FOB', 'FOB - Free On Board', None),
        ('incoterm', 'CFR', 'CFR - Cost and Freight', None),
        ('incoterm', 'CIF', 'CIF - Cost, Insurance & Freight', None),
        ('incoterm', 'DAP', 'DAP - Delivered At Place', None),
        ('incoterm', 'DDP', 'DDP - Delivered Duty Paid', None),
        ('incoterm', 'DPU', 'DPU - Delivered at Place Unloaded', None),
        ('incoterm', 'EXW', 'EXW - Ex Works', None),
        
        # Package Types
        ('package_type', 'pallets', 'Pallets', None),
        ('package_type', 'boxes', 'Boxes/Crates', None),
        ('package_type', 'drums', 'Drums', None),
        ('package_type', 'bags', 'Bags', None),
        ('package_type', 'other', 'Other', None),
        
        # Container Types
        ('container_type', '20ST', '20\' Standard', None),
        ('container_type', '40ST', '40\' Standard', None),
        ('container_type', '40HC', '40\' High Cube', None),
        ('container_type', '20RF', '20\' Reefer', None),
        ('container_type', '40RF', '40\' Reefer', None),
        
        # Carriers
        ('carrier', 'MAERSK', 'MAERSK', None),
        ('carrier', 'MSC', 'MSC', None),
        ('carrier', 'CMA_CGM', 'CMA CGM', None),
        ('carrier', 'COSCO', 'COSCO', None),
        ('carrier', 'ONE', 'Ocean Network Express', None),
        ('carrier', 'HAPAG', 'Hapag-Lloyd', None),
        
        # NVOCCs
        ('nvocc', 'OceanLink', 'OceanLink Express', None),
        ('nvocc', 'GlobalFreight', 'GlobalFreight Line', None),
        ('nvocc', 'FastTransit', 'FastTransit Cargo', None),
    ]
    
    for category, code, name, extra_info in initial_lookups:
        db.session.add(Lookup(category=category, code=code, name=name, extra_info=extra_info))
        
    db.session.commit()
    print("Database lookups successfully seeded.")


# ====================================================================
# AZURE & GUNICORN NAMESPACE COLLISION HOTFIX
# ====================================================================
# When Azure Gunicorn executes 'gunicorn app:app', Python resolves 'app'
# to either 'app.py' or the 'app/' package folder.
# We ensure 'app' is ALWAYS instantiated and exposed at the package root
# so that Gunicorn is 100% guaranteed to find the WSGI callable.
# ====================================================================
app = create_app()
