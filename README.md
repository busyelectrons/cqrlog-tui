# cqrlog-tui

A full-screen terminal UI companion for [CQRLOG](https://www.cqrlog.com/), the Linux amateur radio logging program. Runs entirely in your terminal — no browser needed, no CQRLOG running needed.

![cqrlog-tui screenshot](screenshot2.png)

**cqrlog-tui** connects directly to the same MariaDB database that CQRLOG uses, and can start the database on its own. QSOs entered through the TUI are immediately visible in CQRLOG when you open it, and vice versa.

## Features

### Full-Screen Terminal UI (`cqrt`)
- Runs in any terminal emulator (xfce4-terminal, gnome-terminal, xterm, etc.)
- Dark theme using terminal colors
- Five views: **Log**, **WAS**, **DXCC**, **Search**, **ATU**
- QSO entry form with Tab navigation, type-to-replace on persistent fields
- Scrollable QSO list with real-time callsign filtering
- Live UTC clock, QSO count, WAS progress, and DXCC count in the header
- Comment preview bar showing full comment text without scrolling
- Blinking cursor support

### HF & Satellite Logging
- **HF mode**: Call, Freq, Mode, MyRST, SntRST, QTH, State, Name, Date, Start, End, Comment
- **Satellite mode** (F3 toggle): Call, Sat, Mode, Uplink, Downlink, Grid, State, Name, Date, Start, Comment
- Start time auto-fills when you begin typing a callsign (HF mode)
- End time auto-fills on save (HF mode)
- Date, Start, and End times are all editable for manual entry
- Freq, Mode, and RST persist between QSOs with type-to-replace behavior
- Persistent fields auto-seed from your most recent QSO on startup

### DXCC Auto-Population
- Automatically looks up DXCC entity from callsign prefix when saving
- Complete ITU prefix range table covering all DXCC entities
- Handles portable prefixes (VP9/W1AW, W1AW/VP9)
- `cqrt fix-dxcc` batch-updates all existing QSOs
- `cqrt fix-bands` normalizes band format to wavelength (20, 40, etc.)

### WAS Geographic Map
- Color-coded state grid in approximate US geographic layout
- Green = confirmed, Yellow = worked, Gray = needed

### DXCC Entity List
- Filterable: Worked / Needed / All (w/n/a keys)
- Bands sorted by longest wavelength first
- Press `f` to batch-fix DXCC entities from callsign prefixes

### ATU Reference (F2)
- Displays contents of `~/atu` file (antenna tuner settings or any reference)
- Scrollable, reloads on F9

### Database Management
- Auto-starts CQRLOG's embedded MariaDB — no need to open CQRLOG first
- `cqrt db install` creates a systemd user service for auto-start at boot
- `cqrt db start/stop/status` for manual control

### CLI Commands
```
cqrt                        Launch full-screen TUI (default)
cqrt add                    Interactive QSO entry (simple prompts)
cqrt list [N]               Show last N QSOs (default 25)
cqrt search <callsign>      Search log by callsign
cqrt was                    Worked All States status grid
cqrt dxcc                   DXCC status summary
cqrt logs                   List available log databases
cqrt db start|stop|status   Manage embedded MariaDB
cqrt db install|uninstall   Systemd service for boot start
cqrt fix-dxcc               Re-populate DXCC entities from callsign prefixes
cqrt fix-bands              Normalize band field to wavelength format
```

## Requirements

- Python 3.9+
- `mariadb-server` package installed (`sudo apt install mariadb-server`)
- CQRLOG must have been run at least once to initialize the database
- Terminal with at least 80 columns and 15 rows (larger recommended)

**CQRLOG does NOT need to be running.** cqrlog-tui starts the embedded MariaDB on its own.

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/cqrlog-tui.git
cd cqrlog-tui
./install.sh
sudo ln -sf $(pwd)/.venv/bin/cqrt /usr/local/bin/cqrt
```

For persistent database auto-start at boot:

```bash
cqrt db install
```

## Keyboard Shortcuts

### Global
| Key         | Action                                |
|-------------|---------------------------------------|
| F2           | ATU reference view                   |
| F3           | Toggle satellite entry mode          |
| F5           | Switch to Log view                   |
| F6           | Switch to WAS view                   |
| F7           | Switch to DXCC view                  |
| F8           | Switch to Search view                |
| F9           | Refresh all data                     |
| F12          | Toggle offline date/time mode        |
| Ctrl+X / q   | Quit (q only outside typing views)  |

### Log View — Form (Ctrl+L to switch)
| Key         | Action                                |
|-------------|---------------------------------------|
| Tab          | Next field                           |
| Shift+Tab    | Previous field                       |
| Enter        | Save QSO (new or edit)               |
| Escape       | Clear form / cancel edit             |
| Up/Down      | Cycle mode choices                   |

### Log View — List (Ctrl+L to switch)
| Key         | Action                                |
|-------------|---------------------------------------|
| Up/Down      | Select QSO                           |
| Enter        | Edit selected QSO (loads into form)  |
| d / Delete   | Delete selected QSO (confirms first) |
| PgUp/PgDn    | Navigate pages                       |

### DXCC View
| Key         | Action                                |
|-------------|---------------------------------------|
| w/n/a        | Filter: Worked/Needed/All            |
| f            | Batch-fix DXCC entities              |
| Up/Down      | Scroll list                          |

## Configuration

Reads your existing CQRLOG config automatically from `~/.config/cqrlog/cqrlog_login.cfg`.

### Environment Variable Overrides

| Variable      | Default     | Description                |
|---------------|-------------|----------------------------|
| `CQR_HOST`    | 127.0.0.1   | MariaDB host               |
| `CQR_PORT`    | 64000       | MariaDB port               |
| `CQR_USER`    | cqrlog      | Database user               |
| `CQR_PASS`    | cqrlog      | Database password           |
| `CQR_LOG_NR`  | 1           | Log number (001, 002, etc.) |
| `CQR_SOCKET`  | (auto)      | Unix socket path            |

## How It Works

CQRLOG stores log data in MariaDB databases named `cqrlog001`, `cqrlog002`, etc., with a shared `cqrlog_common` database for DXCC references. cqrlog-tui connects to the same databases using the same credentials. Each query opens a fresh connection (CQRLOG's embedded MariaDB aggressively kills idle connections).

## Project Structure

```
cqrlog-tui/
├── install.sh             # Automated installer
├── pyproject.toml         # Package configuration
├── requirements.txt
├── README.md
└── cqrmod/
    ├── __init__.py
    ├── config.py           # CQRLOG config file reader
    ├── db.py               # Database access layer + DXCC prefix lookup
    ├── cli.py              # CLI commands + DB management + entry point
    └── tui.py              # Full-screen curses terminal UI
```

## License

GPL-2.0-or-later — same as CQRLOG.

73 de cqrlog-tui!
