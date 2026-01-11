"""
Configuration loader with environment-aware paths.
"""

import json
import os
import re
from pathlib import Path


class ConfigError(Exception):
    """Configuration error."""
    pass


def get_config_path() -> Path:
    """Get config file path from environment or default."""
    return Path(os.environ.get("CONFIG_PATH", "config/config.json"))


def get_data_path() -> Path:
    """Get data directory path from environment or default."""
    return Path(os.environ.get("DATA_PATH", "data"))


def get_log_path() -> Path:
    """Get log directory path from environment or default."""
    return Path(os.environ.get("LOG_PATH", "logs"))


def load_config(config_path: Path = None) -> dict:
    """
    Load configuration from JSON file.
    
    Supports environment variable substitution using ${VAR_NAME} syntax.
    """
    if config_path is None:
        config_path = get_config_path()
    
    if not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")
    
    with open(config_path) as f:
        config = json.load(f)
    
    # Substitute environment variables
    config = _substitute_env_vars(config)
    
    # Apply defaults from environment
    config = _apply_env_defaults(config)
    
    # Validate required fields
    _validate_config(config)
    
    return config


def _substitute_env_vars(obj):
    """Recursively substitute ${VAR} with environment variables."""
    
    if isinstance(obj, str):
        pattern = r'\$\{([^}]+)\}'
        
        def replace(match):
            var_expr = match.group(1)
            default = None
            
            # Support ${VAR:-default} syntax
            if ":-" in var_expr:
                var_name, default = var_expr.split(":-", 1)
            else:
                var_name = var_expr
            
            return os.environ.get(var_name, default or match.group(0))
        
        return re.sub(pattern, replace, obj)
    
    elif isinstance(obj, dict):
        return {k: _substitute_env_vars(v) for k, v in obj.items()}
    
    elif isinstance(obj, list):
        return [_substitute_env_vars(item) for item in obj]
    
    return obj


def _apply_env_defaults(config: dict) -> dict:
    """Apply environment variable defaults to config."""
    
    # Database defaults from environment
    if "database" not in config:
        config["database"] = {}
    
    db = config["database"]
    db.setdefault("server", os.environ.get("DB_SERVER", "localhost"))
    db.setdefault("username", os.environ.get("DB_USERNAME", "sa"))
    db.setdefault("password", os.environ.get("DB_PASSWORD", ""))
    
    # MDF path - use data/mdf by default
    config.setdefault("database_path", str(get_data_path() / "mdf"))
    
    # Sortly defaults
    if "sortly" not in config:
        config["sortly"] = {}
    config["sortly"].setdefault("api_token", os.environ.get("SORTLY_API_TOKEN", ""))
    
    # Alert defaults
    if "alerts" not in config:
        config["alerts"] = {}
    
    alerts = config["alerts"]
    if "slack" not in alerts:
        alerts["slack"] = {}
    alerts["slack"].setdefault("webhook_url", os.environ.get("SLACK_WEBHOOK_URL", ""))
    alerts["slack"].setdefault("enabled", bool(os.environ.get("SLACK_WEBHOOK_URL")))
    
    return config


def _validate_config(config: dict) -> None:
    """Validate configuration has required fields."""
    
    # Check Sortly token
    token = config.get("sortly", {}).get("api_token", "")
    if not token or token.startswith("${"):
        raise ConfigError("Missing SORTLY_API_TOKEN - set in environment or config")
    
    # Check stores
    if not config.get("stores"):
        raise ConfigError("No stores defined in config")
    
    # Check database password
    password = config.get("database", {}).get("password", "")
    if not password or password.startswith("${"):
        raise ConfigError("Missing DB_PASSWORD - set in environment or config")


def create_sample_config(output_path: Path) -> None:
    """Create a sample configuration file."""
    
    sample = {
        "sortly": {
            "api_token": "${SORTLY_API_TOKEN}"
        },
        "database": {
            "server": "${DB_SERVER:-sqlserver}",
            "username": "${DB_USERNAME:-sa}",
            "password": "${DB_PASSWORD}",
            "inventory_table": "Inventory",
            "sku_column": "PartNumber",
            "quantity_column": "QtyOnHand"
        },
        "stores": {
            "marlboro": {
                "database_file": "Marlboro_ROWriter.mdf",
                "sortly_folder_id": 12345,
                "sortly_folder_name": "Marlboro Store"
            },
            "freehold": {
                "database_file": "Freehold_ROWriter.mdf",
                "sortly_folder_id": 12346,
                "sortly_folder_name": "Freehold"
            }
        },
        "alerts": {
            "slack": {
                "enabled": True,
                "webhook_url": "${SLACK_WEBHOOK_URL}"
            },
            "email": {
                "enabled": False,
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "username": "${SMTP_USERNAME}",
                "password": "${SMTP_PASSWORD}",
                "from": "sync@yourcompany.com",
                "to": ["admin@yourcompany.com"]
            },
            "notify_on_success": False
        }
    }
    
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(sample, f, indent=2)
    
    print(f"Sample config created: {output_path}")
