"""All settings come from environment variables.

Locally nothing needs to be set: the app uses SQLite and saves files in ./local_storage,
and prints emails to the terminal instead of sending them.
On AWS the user-data script sets the variables below.
"""
import os

# Load KEY=VALUE lines from .env next to this file (the AWS user-data script writes it).
_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env):
    with open(_env) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")  # must be the SAME on every EC2 instance

# Database: "sqlite" for local development, "mysql" for RDS
DB_ENGINE = os.environ.get("DB_ENGINE", "sqlite")
SQLITE_PATH = os.environ.get("SQLITE_PATH", "campushub.db")
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_USER = os.environ.get("DB_USER", "admin")
DB_PASS = os.environ.get("DB_PASS", "")
DB_NAME = os.environ.get("DB_NAME", "campushub")

# AWS (leave empty locally)
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
BUCKET = os.environ.get("BUCKET", "")            # S3 bucket name
ALERTS_ARN = os.environ.get("ALERTS_ARN", "")    # SNS topic campushub-alerts

LOCAL_STORAGE = os.environ.get("LOCAL_STORAGE", "local_storage")
