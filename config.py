import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


class Config:
    APP_VERSION = os.environ.get("APP_VERSION", "0.1.0")
    SECRET_KEY = os.environ.get("SECRET_KEY")
    DATABASE = os.environ.get("DATABASE_PATH", str(BASE_DIR / "instance" / "inventory_ai.db"))
    DATABASE_URL = os.environ.get("DATABASE_URL")
    NON_MOVING_DAYS = int(os.environ.get("NON_MOVING_DAYS", "90"))
    SLOW_MOVING_DAYS = int(os.environ.get("SLOW_MOVING_DAYS", "30"))
    FAST_MOVING_30D_UNITS = int(os.environ.get("FAST_MOVING_30D_UNITS", "30"))
    NORMAL_MOVING_30D_UNITS = int(os.environ.get("NORMAL_MOVING_30D_UNITS", "3"))
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True
    WTF_CSRF_TIME_LIMIT = 3600
