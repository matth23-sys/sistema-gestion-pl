from pathlib import Path

import environ


BASE_DIR = Path(__file__).resolve().parent.parent.parent


env = environ.Env(
    DEBUG=(bool, False),
)

environ.Env.read_env(BASE_DIR / ".env")


SECRET_KEY = env(
    "SECRET_KEY",
    default=None,
)

DEBUG = env.bool(
    "DEBUG",
    default=False,
)

ALLOWED_HOSTS = env.list(
    "ALLOWED_HOSTS",
    default=["localhost", "127.0.0.1"],
)


# =========================================================
# APPLICATIONS
# =========================================================

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]


LOCAL_APPS = [
    "apps.accounts.apps.AccountsConfig",
    "apps.clients.apps.ClientsConfig",
    "apps.audit.apps.AuditConfig",
    "apps.billing.apps.BillingConfig",
    "apps.contracts.apps.ContractsConfig",
    "apps.documents.apps.DocumentsConfig",
    "apps.estimates.apps.EstimatesConfig",
    "apps.invoices.apps.InvoicesConfig",
    "apps.notifications.apps.NotificationsConfig",
    "apps.projects.apps.ProjectsConfig",
    "apps.reviews.apps.ReviewsConfig",
    "apps.settings_app.apps.SettingsAppConfig",
]


INSTALLED_APPS = DJANGO_APPS + LOCAL_APPS


# =========================================================
# MIDDLEWARE
# =========================================================

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.throttle.SensitivePostThrottle",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


ROOT_URLCONF = "config.urls"


# =========================================================
# TEMPLATES
# =========================================================

TEMPLATES = [
    {
        "BACKEND": (
            "django.template.backends.django.DjangoTemplates"
        ),
        "DIRS": [
            BASE_DIR / "templates",
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                (
                    "django.template.context_processors.request"
                ),
                (
                    "django.contrib.auth.context_processors.auth"
                ),
                (
                    "django.contrib.messages.context_processors.messages"
                ),
                "apps.accounts.context_processors.administration_permissions",
                "apps.accounts.context_processors.commercial_permissions",
                "apps.accounts.context_processors.billing_permissions",
            ],
        },
    },
]


WSGI_APPLICATION = "config.wsgi.application"

ASGI_APPLICATION = "config.asgi.application"


# =========================================================
# DATABASE
# =========================================================

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env(
            "POSTGRES_DB",
            default="prolegacy",
        ),
        "USER": env(
            "POSTGRES_USER",
            default="prolegacy",
        ),
        "PASSWORD": env(
            "POSTGRES_PASSWORD",
            default="prolegacy",
        ),
        "HOST": env(
            "POSTGRES_HOST",
            default="db",
        ),
        "PORT": env(
            "POSTGRES_PORT",
            default="5432",
        ),
    }
}


# =========================================================
# AUTHENTICATION
# =========================================================

AUTH_USER_MODEL = "accounts.User"


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
        "OPTIONS": {"min_length": 12},
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"


# =========================================================
# INTERNATIONALIZATION
# =========================================================

LANGUAGE_CODE = "en-us"

TIME_ZONE = "America/New_York"

USE_I18N = True

USE_TZ = True


# =========================================================
# STATIC FILES
# =========================================================

STATIC_URL = "/static/"

STATICFILES_DIRS = [
    BASE_DIR / "static",
]

STATIC_ROOT = BASE_DIR / "staticfiles"


# =========================================================
# MEDIA
# =========================================================

MEDIA_URL = "/media/"

MEDIA_ROOT = BASE_DIR / "media"


# =========================================================
# PRIVATE STORAGE
# =========================================================

PRIVATE_STORAGE_ROOT = (
    BASE_DIR
    / "storage"
    / "private"
)

PRIVATE_CONTRACTS_ROOT = (
    PRIVATE_STORAGE_ROOT
    / "contracts"
)

PRIVATE_ESTIMATES_ROOT = (
    PRIVATE_STORAGE_ROOT
    / "estimates"
)

PRIVATE_INVOICES_ROOT = (
    PRIVATE_STORAGE_ROOT
    / "invoices"
)

PRIVATE_SIGNATURES_ROOT = (
    PRIVATE_STORAGE_ROOT
    / "signatures"
)

PRIVATE_PROJECT_PHOTOS_ROOT = (
    PRIVATE_STORAGE_ROOT
    / "project_photos"
)


# =========================================================
# CELERY
# =========================================================

CELERY_BROKER_URL = env(
    "CELERY_BROKER_URL",
    default="redis://redis:6379/0",
)

CELERY_RESULT_BACKEND = env(
    "CELERY_RESULT_BACKEND",
    default="redis://redis:6379/1",
)

CELERY_ACCEPT_CONTENT = [
    "json",
]

CELERY_TASK_SERIALIZER = "json"

CELERY_RESULT_SERIALIZER = "json"

CELERY_TIMEZONE = TIME_ZONE

CELERY_TASK_TRACK_STARTED = True

CELERY_TASK_TIME_LIMIT = 30 * 60


# =========================================================
# EMAIL
# =========================================================

EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default=(
        "django.core.mail.backends."
        "console.EmailBackend"
    ),
)

DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL",
    default="Pro Legacy Corp <no-reply@localhost>",
)


# =========================================================
# DJANGO
# =========================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Storage stays outside any public static/media URL.
# Application views must explicitly authorize access to private documents.

# Operational logs go to stdout so Docker can collect and rotate them.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
    "loggers": {
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Secure default session handling; production adds secure transport cookies.
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_SAVE_EVERY_REQUEST = False
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

# Encryption master key for provider credentials (never store it in PostgreSQL).
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", default="")

# Fase 4: recurring contract-payment reminders and Stripe cost reconciliation.
from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    'billing-stripe-pending-reconciliation': {
        'task': 'apps.billing.tasks.reconcile_pending_stripe_payments',
        'schedule': 30.0,
    },
    'billing-due-reminders-daily': {
        'task': 'apps.billing.tasks.send_due_reminders',
        'schedule': crontab(hour=9, minute=0),
    },
    'billing-financing-reminders-daily': {
        'task': 'apps.billing.tasks.send_financing_reminders',
        'schedule': crontab(hour=9, minute=20),
    },
    'billing-stripe-cost-reconciliation-daily': {
        'task': 'apps.billing.tasks.reconcile_stripe_costs',
        'schedule': crontab(hour=7, minute=30),
    },
}

# Optional direct Google Business Profile review link.
GOOGLE_REVIEW_URL = env('GOOGLE_REVIEW_URL', default='')
