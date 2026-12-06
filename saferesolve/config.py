"""Paths, Snowflake identities, YAML config loading and logging setup.

- Secrets come only from environment variables; the settings' repr hides the passphrase.
- Each part uses the smallest Snowflake identity it needs (Detect: read-only).
- Logs go to stderr, so stdout stays clean for results.
- Credentials, passphrases and failing-row contents are never logged.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path
from saferesolve.errors import ConfigError
import logging
import sys


ROOT = Path(__file__).resolve().parents[1]


# identity → (user, role, query tag). Least privilege: each part uses the smallest one.
# HARNESS is for the demo and benchmark builder only; the incident run never uses it.
IDENTITIES = {"READ": ("SR_READ_USER", "SR_READ_ROLE", "sr_read"),
              "SANDBOX": ("SR_SANDBOX_USER", "SR_SANDBOX_ROLE", "sr_sandbox"),
              "HARNESS": ("SR_HARNESS_USER", "SR_HARNESS_ROLE", "sr_harness")}


@dataclass(frozen=True)
class SnowflakeSettings:
    account: str
    key_path: Path
    key_passphrase: str = field(repr=False)
    user: str = "SR_READ_USER"
    role: str = "SR_READ_ROLE"
    warehouse: str = "SR_XS_WH"
    query_tag: str = "sr_detect"
    login_timeout_s: int = 30
    network_timeout_s: int = 120
    connect_retries: int = 3

    # Optional Snowflake CLI connection (~/.snowflake/config.toml), as used by `snow -c <name>`.
    # Set SR_<identity>_CONNECTION, e.g. SR_READ_CONNECTION=sr_read.
    connection_name: str = ""

    @classmethod
    def from_env(cls, env=None, identity: str = "READ"):
        """identity READ (default: Detect, tools, verifier reads) or SANDBOX (clone create / run / drop).
        Either SR_<identity>_CONNECTION (a Snowflake CLI connection name; the key passphrase from
        SR_<identity>_KEY_PASSPHRASE or PRIVATE_KEY_PASSPHRASE when the key is encrypted), or SNOWFLAKE_ACCOUNT,
        SR_<identity>_KEY_PATH and SR_<identity>_KEY_PASSPHRASE."""
        env = os.environ if env is None else env
        identity = identity.upper()
        if identity not in IDENTITIES:
            raise ConfigError(f"unknown Snowflake identity {identity!r}")
        user, role, tag = IDENTITIES[identity]
        conn = env.get(f"SR_{identity}_CONNECTION", "")
        if conn:
            pwd = env.get(f"SR_{identity}_KEY_PASSPHRASE") or env.get("PRIVATE_KEY_PASSPHRASE") or ""
            return cls(account="", key_path=None, key_passphrase=pwd, user=user, role=role, query_tag=tag,
                       connection_name=conn)
        names = ("SNOWFLAKE_ACCOUNT", f"SR_{identity}_KEY_PATH", f"SR_{identity}_KEY_PASSPHRASE")
        missing = [n for n in names if not env.get(n)]
        if missing:
            raise ConfigError("set " + ", ".join(missing) + " first (docs/snowflake/CLI.md, section 1)")
        key = Path(env[f"SR_{identity}_KEY_PATH"])
        if not key.is_file():
            raise ConfigError(f"SR_{identity}_KEY_PATH does not point to a file: {key}")
        return cls(account=env["SNOWFLAKE_ACCOUNT"], key_path=key, key_passphrase=env[f"SR_{identity}_KEY_PASSPHRASE"],
                   user=user, role=role, query_tag=tag, warehouse=env.get("SR_DETECT_WAREHOUSE", "SR_XS_WH"))


@dataclass(frozen=True)
class LocalSettings:
    archive_root: Path = ROOT / "data" / "archive"


CONFIG_DIR = ROOT / "config"
STATE_DIR = Path(os.environ.get("SR_STATE_DIR", ROOT / "state"))


def load_yaml(name: str, config_dir: Path = None) -> dict:
    """A config file from config/ (never contains secrets)."""
    import yaml
    path = (config_dir or CONFIG_DIR) / name
    if not path.is_file():
        raise ConfigError(f"missing config file: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


_LEVELS = (logging.WARNING, logging.INFO, logging.DEBUG)


def configure_logging(verbosity: int = 0) -> None:
    """0 = warnings, 1 = info (-v), 2+ = debug (-vv)."""
    logging.basicConfig(stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s",
                        level=_LEVELS[min(max(verbosity, 0), 2)], force=True)
