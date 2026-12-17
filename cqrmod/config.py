"""Read CQRLOG configuration files to obtain database connection parameters."""

import configparser
import glob
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class DBConfig:
    host: str = "127.0.0.1"
    port: int = 64000
    user: str = "cqrlog"
    password: str = "cqrlog"
    log_nr: int = 1
    unix_socket: Optional[str] = None

    @property
    def db_name(self) -> str:
        return f"cqrlog{self.log_nr:03d}"

    @property
    def common_db(self) -> str:
        return "cqrlog_common"


def cqrlog_config_dir() -> Path:
    return Path.home() / ".config" / "cqrlog"


def _detect_socket(config_dir: Path) -> Optional[str]:
    sock = config_dir / "database" / "sock"
    if sock.exists():
        return str(sock)
    for candidate in glob.glob(str(config_dir / "database" / "*.sock")):
        return candidate
    return None


def load_config(config_dir: Optional[Path] = None) -> DBConfig:
    """Load DB connection parameters.

    Priority: env vars > cqrlog_login.cfg > defaults.
    Unix socket auto-detected when running locally.
    """
    cfg = DBConfig()
    if config_dir is None:
        config_dir = cqrlog_config_dir()

    login_cfg = config_dir / "cqrlog_login.cfg"
    if login_cfg.exists():
        cp = configparser.ConfigParser()
        cp.read(str(login_cfg))
        if cp.has_section("Login"):
            cfg.host = cp.get("Login", "Server", fallback=cfg.host)
            cfg.port = int(cp.get("Login", "Port", fallback=str(cfg.port)))
            cfg.user = cp.get("Login", "User", fallback=cfg.user)
            cfg.password = cp.get("Login", "Pass", fallback=cfg.password)

    sock = _detect_socket(config_dir)
    if sock:
        cfg.unix_socket = sock

    cfg.host = os.environ.get("CQR_HOST", cfg.host)
    cfg.port = int(os.environ.get("CQR_PORT", str(cfg.port)))
    cfg.user = os.environ.get("CQR_USER", cfg.user)
    cfg.password = os.environ.get("CQR_PASS", cfg.password)
    cfg.log_nr = int(os.environ.get("CQR_LOG_NR", str(cfg.log_nr)))
    if os.environ.get("CQR_SOCKET"):
        cfg.unix_socket = os.environ["CQR_SOCKET"]

    return cfg
