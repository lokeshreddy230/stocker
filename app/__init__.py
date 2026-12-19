from decimal import Decimal

from flask import Flask, current_app, redirect, render_template, request, url_for
from flask_login import LoginManager
from flask_login import current_user
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError


db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()

STOCKS = {
    "AAPL": {"name": "Apple Inc.", "price": 213.07, "change": 1.24, "sector": "Technology"},
    "MSFT": {"name": "Microsoft Corporation", "price": 448.37, "change": 0.82, "sector": "Technology"},
    "NVDA": {"name": "NVIDIA Corporation", "price": 141.54, "change": 2.67, "sector": "Semiconductors"},
    "AMZN": {"name": "Amazon.com, Inc.", "price": 224.19, "change": -0.46, "sector": "Consumer"},
    "GOOGL": {"name": "Alphabet Inc.", "price": 176.14, "change": 0.39, "sector": "Technology"},
    "META": {"name": "Meta Platforms, Inc.", "price": 621.18, "change": -1.12, "sector": "Technology"},
    "TSLA": {"name": "Tesla, Inc.", "price": 342.81, "change": -2.31, "sector": "Automotive"},
    "JPM": {"name": "JPMorgan Chase & Co.", "price": 278.64, "change": 0.55, "sector": "Financials"},
    "COST": {"name": "Costco Wholesale Corporation", "price": 993.25, "change": 1.06, "sector": "Consumer"},
    "NFLX": {"name": "Netflix, Inc.", "price": 1_127.19, "change": -0.28, "sector": "Media"},
}


@login_manager.user_loader
def load_user(user_id):
    from app.models import Admin, User

    if user_id.startswith("admin:"):
        try:
            return db.session.get(Admin, int(user_id.split(":", 1)[1]))
        except ValueError:
            return None

    try:
        return db.session.get(User, int(user_id))
    except ValueError:
        return None


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object("config.Config")
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "info"

    from app.admin import admin_bp
    from app.analysis_routes import analysis_bp
    from app.auth import auth_bp
    from app.face_auth import face_auth_bp
    from app.routes import main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(analysis_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(face_auth_bp)

    @app.before_request
    def isolate_admin_sessions():
        if (
            current_user.is_authenticated
            and current_user.get_id().startswith("admin:")
            and request.blueprint in {"main", "analysis"}
        ):
            return redirect(url_for("admin.dashboard"))

    @app.template_filter("money")
    def money(value):
        return f"${Decimal(value or 0):,.2f}"

    @app.context_processor
    def inject_globals():
        return {"stock_catalog": STOCKS}

    @app.errorhandler(404)
    def page_not_found(_error):
        return render_template("error.html", code=404, title="Page not found", message="The page you’re looking for isn’t here."), 404

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return render_template("error.html", code=500, title="Something went wrong", message="Your request couldn’t be completed. Please try again."), 500

    with app.app_context():
        initialize_database()

    return app


def initialize_database():
    """Create tables and seed data safely when several server workers start at once.

    Each step tolerates another worker having done the same work first (duplicate
    table/column/row errors), so gunicorn with multiple workers can boot on a fresh database.
    """
    try:
        db.create_all()
    except OperationalError:
        db.session.rollback()
        db.create_all()
    try:
        if "is_active" not in {column["name"] for column in inspect(db.engine).get_columns("user")}:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE user ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"))
    except OperationalError:
        db.session.rollback()
    for seed in (seed_demo_data, seed_admin):
        try:
            seed()
        except IntegrityError:
            db.session.rollback()


def seed_demo_data():
    from app.models import Holding, Transaction, User

    demo = User.query.filter_by(email="demo@stocker.example.com").first()
    if not demo:
        demo = User(name="Alex Morgan", email="demo@stocker.example.com", cash_balance=Decimal("84216.54"))
        demo.set_password("Demo123!")
        db.session.add(demo)
        db.session.flush()
        for symbol, quantity, avg_price in (("AAPL", 24, "189.40"), ("NVDA", 18, "118.25"), ("MSFT", 12, "420.10")):
            stock = STOCKS[symbol]
            holding = Holding(user_id=demo.id, symbol=symbol, company=stock["name"], quantity=quantity, average_price=Decimal(avg_price))
            db.session.add(holding)
            db.session.add(Transaction(user_id=demo.id, symbol=symbol, company=stock["name"], side="BUY", quantity=quantity, price=Decimal(avg_price), total=Decimal(avg_price) * quantity))
        db.session.commit()


def seed_admin():
    from app.models import Admin

    email = current_app.config.get("ADMIN_EMAIL", "").strip().lower()
    password = current_app.config.get("ADMIN_PASSWORD", "")
    if not email or not password:
        return
    admin = Admin.query.filter_by(email=email).first()
    if admin:
        return
    admin = Admin(email=email)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
