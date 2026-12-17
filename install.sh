#!/usr/bin/env bash
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"

echo ""
echo "  ╔═══════════════════════════════════╗"
echo "  ║   cqrlog-tui installer            ║"
echo "  ╚═══════════════════════════════════╝"
echo ""

if ! python3 -m venv --help &>/dev/null; then
    echo "  ✗ python3-venv not found. Install it:"
    echo "    sudo apt install python3-full python3-venv"
    exit 1
fi

if [ -d "$VENV_DIR" ]; then
    echo "  → Existing venv found, upgrading..."
else
    echo "  → Creating virtual environment..."
fi
python3 -m venv "$VENV_DIR"

echo "  → Installing cqrlog-tui..."
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -e "$SCRIPT_DIR" -q

echo ""
echo "  ✓ Installed!  The 'cqrt' command is at:"
echo "    $VENV_DIR/bin/cqrt"
echo ""
echo "  To make it available system-wide:"
echo "     sudo ln -sf $VENV_DIR/bin/cqrt /usr/local/bin/cqrt"
echo ""
echo "  Then run:  cqrt          (full-screen TUI)"
echo "         or: cqrt list     (CLI mode)"
echo ""
