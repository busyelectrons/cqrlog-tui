#!/usr/bin/env python3
"""cqrt – Command-line and TUI interface for CQRLOG.

Usage:
    cqrt                           Launch full-screen terminal UI
    cqrt tui                       Same as above
    cqrt add                       Interactive QSO entry (CLI)
    cqrt list [last N]             List recent QSOs (default 25)
    cqrt search <callsign>         Search log by callsign
    cqrt was                       Worked All States status
    cqrt dxcc                      DXCC status summary
    cqrt logs                      List available log databases
    cqrt db start|stop|status      Manage the embedded MariaDB
    cqrt db install|uninstall      Systemd service for auto-start at boot
    cqrt fix-dxcc                  Re-populate DXCC entities from callsign prefixes
    cqrt fix-bands                 Normalize band field for all QSOs
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import List

from .config import load_config
from .db import CQRDatabase, QSO

CYAN = "\033[36m"; GREEN = "\033[32m"; YELLOW = "\033[33m"; RED = "\033[31m"
BOLD = "\033[1m"; DIM = "\033[2m"; RESET = "\033[0m"

def _hdr(t): return f"{BOLD}{CYAN}{t}{RESET}"
def _ok(t): return f"{GREEN}{t}{RESET}"
def _warn(t): return f"{YELLOW}{t}{RESET}"

# ══════════════════════════════════════════════════════════════════════════
# DATABASE MANAGEMENT
# ══════════════════════════════════════════════════════════════════════════

def _find_mysqld():
    for p in ["/usr/sbin/mariadbd","/usr/sbin/mysqld","/usr/bin/mysqld_safe","/usr/bin/mariadbd-safe",
              "/usr/local/sbin/mariadbd","/usr/local/sbin/mysqld"]:
        if os.path.isfile(p) and os.access(p, os.X_OK): return p
    for name in ["mariadbd","mysqld","mysqld_safe","mariadbd-safe"]:
        result = subprocess.run(["which", name], capture_output=True, text=True)
        if result.returncode == 0: return result.stdout.strip()
    return ""

def _cqr_db_dir(): return Path.home() / ".config" / "cqrlog" / "database"
def _pid_file(): return _cqr_db_dir() / "cqrtui.pid"

def _is_db_running(port=64000):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.settimeout(1)
        s.connect(("127.0.0.1", port)); s.close(); return True
    except (ConnectionRefusedError, OSError): return False

def _db_start(quiet=False):
    if _is_db_running():
        if not quiet: print(f"  {_ok('✓')} Database already running on port 64000.")
        return True
    db_dir = _cqr_db_dir(); cnf = db_dir / "mysql.cnf"; sock = db_dir / "sock"
    if not db_dir.exists():
        if not quiet: print(f"  {RED}✗ Database directory not found: {db_dir}{RESET}\n  Run CQRLOG at least once to initialize the database.")
        return False
    mysqld = _find_mysqld()
    if not mysqld:
        if not quiet: print(f"  {RED}✗ Cannot find mysqld or mariadbd.{RESET}\n  Install with: sudo apt install mariadb-server")
        return False
    if not quiet: print(f"  Starting MariaDB from {db_dir} ...")
    if "safe" in mysqld:
        cmd = [mysqld, f"--defaults-file={cnf}", f"--datadir={db_dir}", f"--socket={sock}", "--port=64000"]
    else:
        cmd = [mysqld, f"--defaults-file={cnf}", f"--datadir={db_dir}", f"--socket={sock}", "--port=64000", "--skip-grant-tables"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    _pid_file().write_text(str(proc.pid))
    for i in range(30):
        time.sleep(0.5)
        if _is_db_running():
            if not quiet: print(f"  {_ok('✓')} MariaDB started (pid {proc.pid}, port 64000)")
            return True
    if not quiet: print(f"  {YELLOW}⚠ Process started (pid {proc.pid}) but not responding yet.{RESET}")
    return False

def _db_stop(quiet=False):
    pid_path = _pid_file()
    if not _is_db_running():
        if not quiet: print(f"  Database is not running.")
        pid_path.unlink(missing_ok=True); return
    if pid_path.exists():
        try:
            pid = int(pid_path.read_text().strip())
            os.kill(pid, signal.SIGTERM)
            if not quiet: print(f"  Sent SIGTERM to pid {pid}...")
            for i in range(20):
                time.sleep(0.5)
                if not _is_db_running(): break
            pid_path.unlink(missing_ok=True)
            if not quiet:
                if _is_db_running(): print(f"  {YELLOW}⚠ Still running — may need: kill -9 {pid}{RESET}")
                else: print(f"  {_ok('✓')} MariaDB stopped.")
        except (ProcessLookupError, ValueError):
            pid_path.unlink(missing_ok=True)
            if not quiet: print(f"  PID file stale, removed.")
    else:
        if not quiet: print(f"  {YELLOW}⚠ Database running but not started by cqrt.{RESET}")

def _db_status():
    if _is_db_running():
        print(f"\n  {_ok('✓')} MariaDB is running on port 64000")
        pid_path = _pid_file()
        if pid_path.exists(): print(f"  PID: {pid_path.read_text().strip()} (started by cqrt)")
        else: print(f"  (started by CQRLOG or systemd)")
    else:
        print(f"\n  · MariaDB is not running on port 64000\n  Start with: cqrt db start")
    svc_path = Path.home() / ".config" / "systemd" / "user" / "cqrlog-db.service"
    if svc_path.exists():
        result = subprocess.run(["systemctl","--user","is-enabled","cqrlog-db"], capture_output=True, text=True)
        status = result.stdout.strip() if result.returncode == 0 else "not enabled"
        print(f"  Systemd service: {_ok(status)}")
    else: print(f"  Systemd service: not installed (run: cqrt db install)")
    print()

def _db_install_service():
    db_dir = _cqr_db_dir(); cnf = db_dir / "mysql.cnf"; sock = db_dir / "sock"
    if not db_dir.exists(): print(f"  {RED}✗ Database directory not found{RESET}"); return
    mysqld = _find_mysqld()
    if not mysqld: print(f"  {RED}✗ Cannot find mysqld or mariadbd{RESET}"); return
    svc_dir = Path.home() / ".config" / "systemd" / "user"; svc_dir.mkdir(parents=True, exist_ok=True)
    if "safe" in mysqld:
        exec_start = f"{mysqld} --defaults-file={cnf} --datadir={db_dir} --socket={sock} --port=64000"
    else:
        exec_start = f"{mysqld} --defaults-file={cnf} --datadir={db_dir} --socket={sock} --port=64000 --skip-grant-tables"
    service = f"[Unit]\nDescription=CQRLOG Embedded MariaDB (port 64000)\n\n[Service]\nType=simple\nExecStart={exec_start}\nRestart=on-failure\nRestartSec=3\n\n[Install]\nWantedBy=default.target\n"
    (svc_dir / "cqrlog-db.service").write_text(service)
    subprocess.run(["systemctl","--user","daemon-reload"], capture_output=True)
    subprocess.run(["systemctl","--user","enable","cqrlog-db"], capture_output=True)
    subprocess.run(["systemctl","--user","start","cqrlog-db"], capture_output=True)
    subprocess.run(["loginctl","enable-linger"], capture_output=True)
    print(f"\n  {_ok('✓')} MariaDB service installed and started\n  Starts automatically at boot\n")

def _db_uninstall_service():
    svc_path = Path.home() / ".config" / "systemd" / "user" / "cqrlog-db.service"
    if not svc_path.exists(): print(f"  Service not installed.\n"); return
    subprocess.run(["systemctl","--user","stop","cqrlog-db"], capture_output=True)
    subprocess.run(["systemctl","--user","disable","cqrlog-db"], capture_output=True)
    svc_path.unlink(missing_ok=True)
    subprocess.run(["systemctl","--user","daemon-reload"], capture_output=True)
    print(f"  {_ok('✓')} MariaDB service removed.\n")

def _ensure_db(cfg, quiet=False):
    if _is_db_running(cfg.port): return True
    if not quiet: print(f"  Database not running — starting automatically...")
    return _db_start(quiet=quiet)

def cmd_db(_db_unused, args):
    action = args.db_action if hasattr(args, "db_action") else None
    if action == "start": _db_start()
    elif action == "stop": _db_stop()
    elif action == "status": _db_status()
    elif action == "install": _db_install_service()
    elif action == "uninstall": _db_uninstall_service()
    else: print(f"\n  Usage: cqrt db [start|stop|status|install|uninstall]\n")

# ══════════════════════════════════════════════════════════════════════════
# QSO COMMANDS
# ══════════════════════════════════════════════════════════════════════════

def cmd_tui(db, _args):
    from .tui import run_tui; run_tui(db)

def cmd_add(db, _args):
    print(f"\n{_hdr('═══ New QSO Entry ═══')}\n")
    now = dt.datetime.utcnow()
    callsign = input(f"  {BOLD}Call:{RESET}       ").strip().upper()
    if not callsign: print("  Cancelled."); return
    freq = input(f"  {BOLD}Freq (MHz):{RESET} ") or "7.295"
    mode = input(f"  {BOLD}Mode:{RESET}       ") or "SSB"
    rst_s = input(f"  {BOLD}RST Sent:{RESET}   ") or "59"
    rst_r = input(f"  {BOLD}RST Rcvd:{RESET}   ") or "59"
    name = input(f"  {BOLD}Name:{RESET}       ")
    state = input(f"  {BOLD}State:{RESET}      ").upper()
    qth = input(f"  {BOLD}QTH:{RESET}        ")
    remarks = input(f"  {BOLD}Comment:{RESET}    ")
    qso = QSO(callsign=callsign, qsodate=now.strftime("%Y-%m-%d"), time_on=now.strftime("%H:%M"),
        freq=freq.strip(), mode=mode.strip().upper() or "SSB", rst_s=rst_s.strip(), rst_r=rst_r.strip(),
        name=name.strip(), state=state.strip(), qth=qth.strip(), remarks=remarks.strip())
    from .db import freq_to_band
    try: qso.band = freq_to_band(float(qso.freq))
    except (ValueError, TypeError): pass
    qso.adif = db.lookup_dxcc(qso.callsign)
    new_id = db.add_qso(qso)
    print(f"\n  {_ok('✓')} Saved {callsign} as #{new_id}\n")

def cmd_list(db, args):
    n = args.last if hasattr(args, "last") and args.last else 25
    rows, total = db.query_qsos(limit=n)
    print(f"\n  {_hdr(f'Last {len(rows)} of {total} QSOs')}\n")
    print(f"  {DIM}{'Date':<11} {'Time':<6} {'Call':<11} {'Freq':<9} {'Mode':<5} {'RST':<4} {'Name':<13} {'St':<4} {'QTH'}{RESET}")
    for row in rows:
        date=str(row.get("qsodate",""))[:10]; time_on=str(row.get("time_on",""))[:5]
        call=str(row.get("callsign","")); freq=str(row.get("freq",""))
        mode=str(row.get("mode","")); rst=str(row.get("rst_s",""))
        name=str(row.get("name","")); state=str(row.get("state","")); qth=str(row.get("qth",""))
        print(f"  {date:<11} {time_on:<6} {CYAN}{call:<11}{RESET} {freq:<9} {mode:<5} {rst:<4} {name:<13} {state:<4} {qth}")
    print()

def cmd_search(db, args):
    call = args.callsign.upper(); results = db.search_callsign(call)
    if not results: print(f"\n  No QSOs found for {_warn(call)}\n"); return
    print(f"\n  {_hdr(f'{len(results)} QSO(s) for {call}')}\n")
    for row in results:
        print(f"  {str(row.get('qsodate',''))[:10]:<11} {str(row.get('time_on',''))[:5]:<6} "
              f"{str(row.get('freq','')):<9} {str(row.get('mode','')):<5} "
              f"{str(row.get('rst_s',''))}/{str(row.get('rst_r','')):<5} "
              f"{str(row.get('name','')):<13} {str(row.get('state','')):<4} {str(row.get('qth',''))}")
    print()

def cmd_was(db, _args):
    was = db.was_status()
    cnt, conf = was["count"], was["confirmed"]
    print(f"\n  {_hdr(f'Worked All States: {cnt}/50 worked, {conf} confirmed')}\n")
    for i in range(0, 50, 10):
        line = "  "
        for s in was["states"][i:i+10]:
            st = s["state"]
            if s["confirmed"]: line += f"  {GREEN}{BOLD}{st}{RESET}"
            elif s["worked"]: line += f"  {YELLOW}{st}{RESET}"
            else: line += f"  {DIM}{st}{RESET}"
        print(line)
    print(f"\n  {GREEN}■{RESET} Confirmed  {YELLOW}■{RESET} Worked  {DIM}■{RESET} Needed\n")

def cmd_dxcc(db, _args):
    s = db.dxcc_summary()
    print(f"\n  {_hdr('DXCC Status')}\n  Worked:    {_ok(str(s['worked']))}\n  Confirmed: {_ok(str(s['confirmed']))}\n")

def cmd_logs(db, _args):
    try:
        logs = db.list_logs()
        print(f"\n  {_hdr('Available Logs')}\n")
        for log in logs:
            nr = log.get("log_nr","?"); name = log.get("log_name","unnamed")
            marker = " ←" if nr == db.cfg.log_nr else ""
            print(f"  {CYAN}{nr:>3}{RESET}  {name}{_ok(marker)}")
        print()
    except Exception as e: print(f"\n  {RED}✗ Error listing logs: {e}{RESET}\n")

def cmd_fix_dxcc(db, _args):
    print(f"\n  {_hdr('Fixing DXCC entities...')}")
    count = db.fix_dxcc_all(); print(f"  {_ok('✓')} Updated {count} QSO(s)\n")

def cmd_fix_bands(db, _args):
    print(f"\n  {_hdr('Normalizing bands...')}")
    count = db.fix_bands_all(); print(f"  {_ok('✓')} Updated {count} QSO(s)\n")

# ══════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(prog="cqrt", description="Terminal UI and CLI for CQRLOG (no CQRLOG needed)")
    parser.add_argument("--log", type=int, default=None, help="CQRLOG log number (default: from config or 1)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("tui", help="Launch full-screen terminal UI (default)")
    sub.add_parser("add", help="Interactive QSO entry")
    p_list = sub.add_parser("list", help="List recent QSOs")
    p_list.add_argument("last", nargs="?", type=int, default=25)
    p_search = sub.add_parser("search", help="Search by callsign")
    p_search.add_argument("callsign")
    sub.add_parser("was", help="Worked All States status")
    sub.add_parser("dxcc", help="DXCC status summary")
    sub.add_parser("logs", help="List available log databases")
    p_db = sub.add_parser("db", help="Manage embedded MariaDB")
    p_db.add_argument("db_action", nargs="?", choices=["start","stop","status","install","uninstall"])
    sub.add_parser("fix-dxcc", help="Re-populate DXCC entity for all QSOs")
    sub.add_parser("fix-bands", help="Normalize band field for all QSOs")

    args = parser.parse_args()
    cfg = load_config()
    if args.log: cfg.log_nr = args.log
    cmd = args.command or "tui"
    if cmd == "db": cmd_db(None, args); return
    if not _ensure_db(cfg):
        print(f"\n  {RED}✗ Cannot start database.{RESET}\n  Make sure CQRLOG has been run once and mariadb-server is installed.\n")
        sys.exit(1)
    db = CQRDatabase(cfg)
    try:
        if not db.test_connection():
            print(f"\n  {RED}✗ Cannot connect to database.{RESET}\n"); sys.exit(1)
    except Exception as e: print(f"\n  {RED}✗ Connection error: {e}{RESET}\n"); sys.exit(1)

    dispatch = {"tui":cmd_tui,"add":cmd_add,"list":cmd_list,"search":cmd_search,
                "was":cmd_was,"dxcc":cmd_dxcc,"logs":cmd_logs,
                "fix-dxcc":cmd_fix_dxcc,"fix-bands":cmd_fix_bands}
    if cmd in dispatch: dispatch[cmd](db, args)
    else: parser.print_help()
