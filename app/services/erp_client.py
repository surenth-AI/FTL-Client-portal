"""Shared access to the Realnexus ERP connection settings.

Values come from app config (loaded from environment variables in config.py):
    ERP_API_BASE_URL  e.g. http://erp-host:5000  (no trailing slash needed)
    ERP_API_KEY       value sent in the x-api-key header
There are no defaults: a missing value raises instead of calling a wrong ERP.
"""
from flask import current_app


class ErpConfigError(RuntimeError):
    pass


def _required(name):
    value = current_app.config.get(name)
    if not value:
        raise ErpConfigError(f"{name} is not configured. Set it in the environment (.env).")
    return value


def erp_base_url():
    """ERP base URL without trailing slash, e.g. http://host:5000"""
    return str(_required('ERP_API_BASE_URL')).rstrip('/')


def erp_api_key():
    return str(_required('ERP_API_KEY'))


def validate_erp_config(app):
    """Fail fast at startup when ERP settings are missing."""
    missing = [k for k in ('ERP_API_BASE_URL', 'ERP_API_KEY') if not app.config.get(k)]
    if missing:
        raise ErpConfigError(f"Missing required ERP settings: {', '.join(missing)}. Set them in the environment (.env).")
