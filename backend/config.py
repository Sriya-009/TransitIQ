
import os
from dotenv import load_dotenv
from sqlalchemy.engine import URL

load_dotenv()


def _is_production():
    return (
        (os.getenv("APP_ENV") or os.getenv("FLASK_ENV") or "")
        .strip()
        .lower()
        in {"production", "prod"}
    )


class Config:
    ENVIRONMENT = "production" if _is_production() else "development"

    SECRET_KEY = os.getenv("SECRET_KEY") or (
        None if _is_production() else "dev-only-change-me"
    )

    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY") or (
        None if _is_production() else "dev-jwt-only-change-me"
    )

    # Production security checks
    if _is_production():
        if not os.getenv("RATELIMIT_STORAGE_URI", "").startswith(
            ("redis://", "rediss://")
        ):
            raise RuntimeError(
                "Production requires shared Redis RATELIMIT_STORAGE_URI"
            )

        if not SECRET_KEY or len(SECRET_KEY) < 32:
            raise RuntimeError(
                "Production requires SECRET_KEY with at least 32 characters"
            )

        if not JWT_SECRET_KEY or len(JWT_SECRET_KEY) < 32:
            raise RuntimeError(
                "Production requires JWT_SECRET_KEY with at least 32 characters"
            )

        if SECRET_KEY == JWT_SECRET_KEY:
            raise RuntimeError(
                "SECRET_KEY and JWT_SECRET_KEY must be different values"
            )

    # Database configuration
    # Use MySQL when MYSQL_HOST is configured.
    # Otherwise, use DATABASE_URL or the default SQLite database.
    if os.getenv("MYSQL_HOST"):
        SQLALCHEMY_DATABASE_URI = URL.create(
            drivername="mysql+pymysql",
            username=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            database="transport_system",
        )
    else:
        SQLALCHEMY_DATABASE_URI = os.getenv(
            "DATABASE_URL",
            "sqlite:///transitiq.db"
        )

    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # CORS
    CORS_ORIGINS = [
        x.strip()
        for x in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173"
        ).split(",")
        if x.strip()
    ]

    # Routing
    OSRM_BASE_URL = os.getenv(
        "OSRM_BASE_URL",
        "https://router.project-osrm.org"
    )

    # Stripe
    STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
    STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    STRIPE_SUCCESS_URL = os.getenv(
        "STRIPE_SUCCESS_URL",
        "http://localhost:5173"
    )
    STRIPE_CANCEL_URL = os.getenv(
        "STRIPE_CANCEL_URL",
        "http://localhost:5173"
    )

    FRONTEND_URL = os.getenv(
        "FRONTEND_URL",
        "http://localhost:5173"
    )

    # Twilio
    TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
    TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
    TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "")

    # Fare configuration
    FARE_BASE = float(os.getenv("FARE_BASE", "500"))
    FARE_PER_KM = float(os.getenv("FARE_PER_KM", "12"))
    FARE_PER_KG = float(os.getenv("FARE_PER_KG", "0.8"))
    FARE_PER_PASSENGER = float(os.getenv("FARE_PER_PASSENGER", "50"))

    MAX_BOOKING_DAYS = int(os.getenv("MAX_BOOKING_DAYS", "30"))

    # Geocoding
    GEOCODING_URL = os.getenv(
        "GEOCODING_URL",
        "https://nominatim.openstreetmap.org/search"
    )

    GEOCODING_USER_AGENT = os.getenv(
        "GEOCODING_USER_AGENT",
        "TransitIQ/1.0 contact=configure-operator-email"
    )

    TRUSTED_DISTANCE_REQUIRED = (
        os.getenv("TRUSTED_DISTANCE_REQUIRED", "false").lower() == "true"
    )

    # Rate limiting
    RATELIMIT_STORAGE_URI = os.getenv(
        "RATELIMIT_STORAGE_URI",
        "memory://"
    )

    # Data retention
    GPS_RETENTION_DAYS = int(os.getenv("GPS_RETENTION_DAYS", "180"))

    TRACKING_AUDIT_RETENTION_DAYS = int(
        os.getenv("TRACKING_AUDIT_RETENTION_DAYS", "365")
    )


# Production environment validation
if _is_production():

    if not str(Config.SQLALCHEMY_DATABASE_URI).startswith(
        (
            "postgresql://",
            "postgresql+psycopg://",
            "postgresql+psycopg2://"
        )
    ):
        raise RuntimeError(
            "Production requires PostgreSQL DATABASE_URL"
        )

    if not Config.FRONTEND_URL.startswith("https://"):
        raise RuntimeError(
            "Production requires an HTTPS FRONTEND_URL"
        )

    if (
        "example.com" in Config.GEOCODING_USER_AGENT
        or "configure-operator" in Config.GEOCODING_USER_AGENT
    ):
        raise RuntimeError(
            "Production requires a real contact-bearing GEOCODING_USER_AGENT"
        )

    if Config.GEOCODING_URL.startswith(
        "https://nominatim.openstreetmap.org"
    ):
        raise RuntimeError(
            "Production requires an approved geocoding provider; "
            "public Nominatim is development-only"
        )

    if Config.OSRM_BASE_URL.rstrip("/") == (
        "https://router.project-osrm.org"
    ):
        raise RuntimeError(
            "Production requires a managed/self-hosted "
            "OSRM-compatible routing service"
        )
