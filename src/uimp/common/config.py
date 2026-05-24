"""Configuration file helpers for the UIMP platform.

Provides atomic JSON read/write utilities for the Fyers API config and token
files. Uses `uimp.paths` for path resolution — no sys.path manipulation.
"""

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from uimp.paths import CONFIG_FILE, TOKEN_FILE


def _legacy_home_file(name: str) -> Path:
    """Return the pre-package config path used by the legacy single-file app."""
    return Path.home() / name


def atomic_write_json(path: str, data, indent: int = 2) -> bool:
    """Atomically replace `path` with the JSON encoding of `data`.

    Safe under SIGKILL / power loss — `path` is either the old value or the new.
    Pattern: write to a sibling tmp file, fsync, rename atomically.
    Falls back to a plain write if the tmp/rename dance fails (older filesystems).
    """
    path = str(path)  # accept Path objects too
    try:
        d = os.path.dirname(path) or '.'
        fd, tmp = tempfile.mkstemp(prefix='.tmp_', suffix='.json', dir=d)
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(data, f, indent=indent, default=str)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass  # some filesystems (tmpfs) don't support fsync
            os.replace(tmp, path)  # atomic on POSIX + Windows >= Vista
            return True
        except Exception:
            # Clean up the orphan tmp file on failure
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    except Exception as e:
        # Last-ditch fallback — keep the old contract working even if the dance fails
        try:
            with open(path, 'w') as f:
                json.dump(data, f, indent=indent, default=str)
            return True
        except Exception:
            import sys
            print(f"atomic_write_json failed for {path}: {e}", file=sys.stderr)
            return False


def _env_config() -> dict:
    """Read Fyers credentials from environment variables."""
    config = {}
    app_id = os.environ.get("FYERS_APP_ID") or os.environ.get("UIMP_FYERS_APP_ID")
    secret_key = os.environ.get("FYERS_SECRET_KEY") or os.environ.get("UIMP_FYERS_SECRET_KEY")
    redirect_uri = os.environ.get("FYERS_REDIRECT_URI") or os.environ.get("UIMP_FYERS_REDIRECT_URI")
    if app_id:
        config['app_id'] = app_id
    if secret_key:
        config['secret_key'] = secret_key
    if redirect_uri:
        config['redirect_uri'] = redirect_uri
    return config


def load_config() -> dict:
    """Load Fyers API configuration from disk, overlaid with env vars."""
    config_path = str(CONFIG_FILE)
    config = {}
    if os.path.exists(config_path):
        with open(config_path, 'r') as f:
            config = json.load(f)
    else:
        legacy_config = _legacy_home_file(".uimp_fyers_config.json")
        if legacy_config.exists():
            with open(legacy_config, 'r') as f:
                config = json.load(f)
    config.update(_env_config())
    return config


def save_config(config: dict) -> None:
    """Save Fyers API configuration to disk with restricted permissions."""
    config_path = str(CONFIG_FILE)
    os.makedirs(os.path.dirname(config_path) or '.', exist_ok=True)
    with open(config_path, 'w') as f:
        json.dump(config, f, indent=2)
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass  # Windows doesn't support chmod the same way


def save_token(token_data: dict) -> None:
    """Save Fyers access token to disk with timestamp and restricted permissions."""
    token_path = str(TOKEN_FILE)
    token_data = dict(token_data or {})
    token_data['saved_at'] = datetime.now().isoformat()
    os.makedirs(os.path.dirname(token_path) or '.', exist_ok=True)
    with open(token_path, 'w') as f:
        json.dump(token_data, f, indent=2)
    try:
        os.chmod(token_path, 0o600)
    except OSError:
        pass  # Windows doesn't support chmod the same way


def load_token() -> str | None:
    """Load Fyers access token from env or disk (valid for today only).

    Returns the token string if available and valid, or None otherwise.
    Priority: env var > disk file (if saved today).
    """
    env_token = os.environ.get("FYERS_ACCESS_TOKEN") or os.environ.get("UIMP_FYERS_ACCESS_TOKEN")
    if env_token:
        return env_token.strip()
    token_path = str(TOKEN_FILE)
    token_source = Path(token_path)
    if not token_source.exists():
        legacy_token = _legacy_home_file(".uimp_fyers_token.json")
        if legacy_token.exists():
            token_source = legacy_token
    if token_source.exists():
        with open(token_source, 'r') as f:
            data = json.load(f)
        saved = datetime.fromisoformat(data.get('saved_at', '2000-01-01'))
        if saved.date() == datetime.now().date():
            return data.get('access_token')
    return None
