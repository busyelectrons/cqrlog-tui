"""Full-screen terminal UI for CQRLOG using curses.

Layout: QSO list on top (newest at bottom), entry form at bottom.

Views:  F2=ATU  F5=Log  F6=WAS  F7=DXCC  F8=Search
Keys:   F3=SAT toggle  F9=Refresh  F12=Offline  Ctrl+X/q=Quit

Log:    Ctrl+L toggle form/list focus
  Form: Tab/Shift+Tab fields, Enter=save, Esc=clear
  List: Up/Down select, Enter=edit, d/Del=delete
"""

from __future__ import annotations
import curses, datetime as dt, locale, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from .db import CQRDatabase, QSO, freq_to_band

MODES = ["SSB","CW","FT8","FT4","FM","AM","RTTY","PSK31","JS8","DIGI"]

C_NORMAL=0; C_HEADER=1; C_STATUS=2; C_FIELD_LABEL=3; C_FIELD_VALUE=4
C_FIELD_ACTIVE=5; C_TABLE_HDR=6; C_TABLE_ROW=7; C_TABLE_ALT=8
C_HIGHLIGHT=9; C_GREEN=10; C_YELLOW=11; C_RED=12; C_CYAN=13
C_TAB_ACTIVE=14; C_TAB_INACTIVE=15; C_DIM=16; C_CONFIRMED=17
C_WORKED=18; C_NEEDED=19

def _init_colors():
    curses.start_color(); curses.use_default_colors()
    curses.init_pair(C_HEADER, curses.COLOR_BLACK, curses.COLOR_CYAN)
    curses.init_pair(C_STATUS, curses.COLOR_WHITE, curses.COLOR_BLUE)
    curses.init_pair(C_FIELD_LABEL, curses.COLOR_CYAN, -1)
    curses.init_pair(C_FIELD_VALUE, curses.COLOR_WHITE, -1)
    curses.init_pair(C_FIELD_ACTIVE, curses.COLOR_BLACK, curses.COLOR_WHITE)
    curses.init_pair(C_TABLE_HDR, curses.COLOR_YELLOW, -1)
    curses.init_pair(C_TABLE_ROW, curses.COLOR_WHITE, -1)
    curses.init_pair(C_TABLE_ALT, curses.COLOR_WHITE, -1)
    curses.init_pair(C_HIGHLIGHT, curses.COLOR_BLACK, curses.COLOR_YELLOW)
    curses.init_pair(C_GREEN, curses.COLOR_GREEN, -1)
    curses.init_pair(C_YELLOW, curses.COLOR_YELLOW, -1)
    curses.init_pair(C_RED, curses.COLOR_RED, -1)
    curses.init_pair(C_CYAN, curses.COLOR_CYAN, -1)
    curses.init_pair(C_TAB_ACTIVE, curses.COLOR_BLACK, curses.COLOR_CYAN)
    curses.init_pair(C_TAB_INACTIVE, curses.COLOR_CYAN, -1)
    curses.init_pair(C_DIM, curses.COLOR_WHITE, -1)
    curses.init_pair(C_CONFIRMED, curses.COLOR_BLACK, curses.COLOR_GREEN)
    curses.init_pair(C_WORKED, curses.COLOR_BLACK, curses.COLOR_YELLOW)
    curses.init_pair(C_NEEDED, curses.COLOR_WHITE, -1)

def _s(win, y, x, text, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h and 0 <= x < w:
        try: win.addnstr(y, x, text, w - x - 1, attr)
        except curses.error: pass

def _hline(win, y, x, length, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h:
        for i in range(min(length, w - x - 1)):
            try: win.addch(y, x + i, curses.ACS_HLINE, attr)
            except curses.error: pass

def _utc_now(): return dt.datetime.utcnow().strftime("%H:%M:%S UTC")
def _utc_date(): return dt.datetime.utcnow().strftime("%Y-%m-%d")
def _utc_time(): return dt.datetime.utcnow().strftime("%H:%M")


class Field:
    def __init__(self, name, label, width=12, default="", upper=False, choices=None,
                 rjust=False, persistent=False):
        self.name, self.label, self.width = name, label, width
        self.value, self.default, self.upper = default, default, upper
        self.choices, self.cursor_pos = choices, len(default)
        self.rjust = rjust
        self.persistent = persistent
        self.pending_clear = False

    def handle_key(self, ch):
        if ch in (curses.KEY_BACKSPACE, 127, 8):
            self.pending_clear = False
            if self.cursor_pos > 0:
                self.value = self.value[:self.cursor_pos-1] + self.value[self.cursor_pos:]
                self.cursor_pos -= 1
            return True
        elif ch == curses.KEY_DC:
            self.pending_clear = False
            if self.cursor_pos < len(self.value):
                self.value = self.value[:self.cursor_pos] + self.value[self.cursor_pos+1:]
            return True
        elif ch == curses.KEY_LEFT:
            self.pending_clear = False; self.cursor_pos = max(0, self.cursor_pos - 1); return True
        elif ch == curses.KEY_RIGHT:
            self.pending_clear = False; self.cursor_pos = min(len(self.value), self.cursor_pos + 1); return True
        elif ch in (curses.KEY_HOME, 1):
            self.pending_clear = False; self.cursor_pos = 0; return True
        elif ch in (curses.KEY_END, 5):
            self.pending_clear = False; self.cursor_pos = len(self.value); return True
        elif ch == curses.KEY_UP and self.choices:
            self.pending_clear = False
            val = self.value.upper() if self.upper else self.value
            idx = self.choices.index(val) if val in self.choices else 0
            self.value = self.choices[(idx - 1) % len(self.choices)]
            self.cursor_pos = len(self.value); return True
        elif ch == curses.KEY_DOWN and self.choices:
            self.pending_clear = False
            val = self.value.upper() if self.upper else self.value
            idx = self.choices.index(val) if val in self.choices else -1
            self.value = self.choices[(idx + 1) % len(self.choices)]
            self.cursor_pos = len(self.value); return True
        elif 32 <= ch <= 126:
            c = chr(ch).upper() if self.upper else chr(ch)
            if self.pending_clear:
                self.value = ""; self.cursor_pos = 0; self.pending_clear = False
            if len(self.value) < self.width:
                self.value = self.value[:self.cursor_pos] + c + self.value[self.cursor_pos:]
                self.cursor_pos += 1
            return True
        return False

    def clear(self): self.value = ""; self.cursor_pos = 0; self.pending_clear = False
    def set(self, value): self.value = str(value); self.cursor_pos = len(self.value); self.pending_clear = False
    def enter(self):
        self.cursor_pos = 0
        if self.persistent and self.value: self.pending_clear = True
        else: self.pending_clear = False

    def draw(self, win, y, x, active=False):
        _s(win, y, x, f"{self.label}: ", curses.color_pair(C_FIELD_LABEL)|curses.A_BOLD)
        fx = x + len(self.label) + 2
        attr = curses.color_pair(C_FIELD_ACTIVE) if active else curses.color_pair(C_FIELD_VALUE)|curses.A_UNDERLINE
        h, w = win.getmaxyx()
        vis_w = min(self.width, max(1, w - fx - 1))
        scroll = 0
        if active and self.cursor_pos >= vis_w:
            scroll = self.cursor_pos - vis_w + 1
        text = self.value[scroll:scroll+vis_w]
        if self.rjust and not active:
            display = text.rjust(vis_w)
        else:
            display = text.ljust(vis_w)
        _s(win, y, fx, display[:vis_w], attr)
        if active:
            cursor_screen = self.cursor_pos - scroll
            return (y, fx + min(cursor_screen, vis_w - 1))
        return None


class CQRTui:
    VIEW_LOG=0; VIEW_WAS=1; VIEW_DXCC=2; VIEW_SEARCH=3; VIEW_ATU=4
    FOCUS_FORM=0; FOCUS_LIST=1

    def __init__(self, db):
        self.db = db; self.stdscr = None; self.running = True
        self.current_view = self.VIEW_LOG
        self.message = ""; self.message_time = 0.0
        self.total_qsos = 0
        self.was_count = self.was_confirmed = 0
        self.dxcc_worked = self.dxcc_confirmed = 0

        self.qso_list = []; self.qso_total = 0; self.qso_offset = 0; self.qso_page_size = 20
        self.log_selected = 0; self.log_focus = self.FOCUS_FORM
        self.editing_id = None; self.confirm_delete = False
        self.offline_mode = False; self.sat_mode = False

        self.hf_fields = [
            Field("callsign","Call",12,upper=True),
            Field("freq","Freq",10,default="7.295",persistent=True),
            Field("mode","Mode",6,default="SSB",upper=True,choices=MODES,persistent=True),
            Field("rst_r","MyRST",3,default="59",persistent=True),
            Field("rst_s","SntRST",3,default="59",persistent=True),
            Field("qth","QTH",16),
            Field("state","State",3,upper=True),
            Field("name","Name",16),
            Field("qsodate","Date",10),
            Field("time_on","Start",5),
            Field("time_off","End",5),
            Field("remarks","Comment",90),
        ]
        SAT_MODES = ["FM","SSB","CW","DIGI","FT8","FT4"]
        self.sat_fields = [
            Field("callsign","Call",12,upper=True),
            Field("sat_name","Sat",10,upper=True,persistent=True),
            Field("mode","Mode",6,default="FM",upper=True,choices=SAT_MODES,persistent=True),
            Field("freq_up","Up",10,persistent=True),
            Field("freq_dn","Down",10,persistent=True),
            Field("loc","Grid",6,upper=True),
            Field("state","State",3,upper=True),
            Field("name","Name",16),
            Field("qsodate","Date",10),
            Field("time_on","Start",5),
            Field("remarks","Comment",90),
        ]
        self.fields = self.hf_fields
        self.active_field = 0

        self.was_data = {"states":[],"count":0,"confirmed":0}
        self.dxcc_list = []; self.dxcc_scroll = 0; self.dxcc_view_mode = "worked"
        self.dxcc_name_cache = {}
        self.search_results = []; self.search_scroll = 0
        self.search_field = Field("search","Search",30,upper=True)

        self.atu_lines = []; self.atu_scroll = 0
        self.atu_path = str(Path.home() / "atu")

    # ── helpers ──

    def _msg(self, m, err=False):
        self.message = ("! " if err else "  ") + m; self.message_time = time.time()

    def _dxcc_name(self, adif):
        if not adif: return ""
        adif = int(adif)
        if not self.dxcc_name_cache:
            self.dxcc_name_cache = self.db.dxcc_names()
        return self.dxcc_name_cache.get(adif, "")

    @property
    def display_list(self):
        return list(reversed(self.qso_list))

    def _selected_qso(self):
        dl = self.display_list
        if 0 <= self.log_selected < len(dl): return dl[self.log_selected]
        return None

    # ── data ──

    def _refresh_stats(self):
        try:
            self.total_qsos = self.db.total_qsos()
            d = self.db.dxcc_summary()
            self.dxcc_worked, self.dxcc_confirmed = d["worked"], d["confirmed"]
            w = self.db.was_status()
            self.was_count, self.was_confirmed = w["count"], w["confirmed"]
            self.was_data = w
        except Exception as e: self._msg(f"DB error: {e}", err=True)

    def _refresh_qsos(self):
        try:
            call_filter = self.fields[0].value.strip() if self.fields[0].value.strip() else ""
            if call_filter:
                self.qso_list, self.qso_total = self.db.query_qsos(callsign=call_filter, limit=200, offset=0)
            else:
                self.qso_list, self.qso_total = self.db.query_qsos(limit=self.qso_page_size, offset=self.qso_offset)
            if self.log_selected >= len(self.qso_list):
                self.log_selected = max(0, len(self.qso_list) - 1)
        except Exception as e:
            self.qso_list = []; self._msg(f"QSO load: {e}", err=True)

    def _load_persistent_defaults(self):
        if not self.qso_list: return
        last = self.qso_list[0]
        for f in self.fields:
            if f.persistent and f.name in ("freq","mode","rst_r","rst_s"):
                val = str(last.get(f.name, "") or "").strip()
                if val: f.set(val)

    def _refresh_dxcc(self):
        try: self.dxcc_list = self.db.dxcc_status()
        except Exception as e: self.dxcc_list = []; self._msg(f"DXCC load: {e}", err=True)

    def _do_search(self):
        q = self.search_field.value.strip()
        if not q: self.search_results = []; return
        try:
            self.search_results, _ = self.db.query_qsos(search=q, limit=200)
            self.search_scroll = 0
            if not self.search_results: self._msg(f"No results for '{q}'")
        except Exception as e: self.search_results = []; self._msg(f"Search: {e}", err=True)

    def _load_atu(self):
        try:
            with open(self.atu_path, "r") as f:
                self.atu_lines = f.read().splitlines()
            if not self.atu_lines: self.atu_lines = ["(file is empty)"]
        except FileNotFoundError:
            self.atu_lines = [f"File not found: {self.atu_path}", "",
                              "Create it with your antenna tuner settings:",
                              f"  nano {self.atu_path}"]
        except Exception as e:
            self.atu_lines = [f"Error reading {self.atu_path}: {e}"]
        self.atu_scroll = 0

    # ── form ──

    def _clear_form(self, keep_defaults=True):
        for f in self.fields:
            if keep_defaults and f.persistent: continue
            f.clear()
        self.active_field = 0; self.editing_id = None

    def _load_qso(self, qso):
        self.editing_id = qso.get("id_cqrlog_main")
        fmap = {"callsign":"callsign","freq":"freq","mode":"mode","rst_s":"rst_s",
                "rst_r":"rst_r","name":"name","qth":"qth","state":"state",
                "qsodate":"qsodate","time_on":"time_on","time_off":"time_off","remarks":"remarks"}
        for f in self.fields:
            val = str(qso.get(fmap.get(f.name, f.name), "") or "")
            if f.name in ("time_on","time_off"): val = val[:5]
            elif f.name == "qsodate": val = val[:10]
            f.set(val)
        self.log_focus = self.FOCUS_FORM; self.active_field = 0
        self._msg(f"Editing {qso.get('callsign','?')} — Enter=save, Esc=cancel")

    def _save_qso(self):
        call = self.fields[0].value.strip()
        if not call: self._msg("Callsign required", err=True); return

        if self.sat_mode:
            start = self.fields[9].value.strip()
            if not start: self._msg("Start time required for SAT", err=True); return
            date = self.fields[8].value.strip() or _utc_date()
            freq_up = self.fields[3].value.strip()
            freq_dn = self.fields[4].value.strip()
            comment = self.fields[10].value.strip()
            remarks = f"Down: {freq_dn}  {comment}".strip() if freq_dn else comment
            qso = QSO(callsign=call, qsodate=date, time_on=start, time_off=start,
                freq=freq_up, mode=self.fields[2].value.strip() or "FM",
                state=self.fields[6].value.strip().upper(),
                name=self.fields[7].value.strip(), remarks=remarks,
                loc=self.fields[5].value.strip().upper(),
                prop_mode="SAT", sat_name=self.fields[1].value.strip().upper())
        else:
            date = self.fields[8].value.strip() or _utc_date()
            start = self.fields[9].value.strip() or _utc_time()
            end = self.fields[10].value.strip() or _utc_time()
            qso = QSO(callsign=call, qsodate=date, time_on=start, time_off=end,
                freq=self.fields[1].value.strip(),
                mode=self.fields[2].value.strip() or "SSB",
                rst_r=self.fields[3].value.strip() or "59",
                rst_s=self.fields[4].value.strip() or "59",
                qth=self.fields[5].value.strip(),
                state=self.fields[6].value.strip().upper(),
                name=self.fields[7].value.strip(),
                remarks=self.fields[11].value.strip())

        try: qso.band = freq_to_band(float(qso.freq)) if qso.freq else ""
        except ValueError: qso.band = ""
        if not qso.adif: qso.adif = self.db.lookup_dxcc(qso.callsign)
        try:
            if self.editing_id:
                self.db.update_qso(self.editing_id, qso)
                self._msg(f"Updated {call}")
            else:
                nid = self.db.add_qso(qso)
                self._msg(f"Saved {call} (#{nid})")
            self._clear_form()
            self._refresh_stats(); self._refresh_qsos()
        except Exception as e: self._msg(f"Save error: {e}", err=True)

    def _delete_selected(self):
        qso = self._selected_qso()
        if not qso: return
        qid = qso.get("id_cqrlog_main")
        if not qid: self._msg("No QSO ID", err=True); return
        try:
            self.db.delete_qso(qid); self._msg(f"Deleted {qso.get('callsign','?')}")
            self.confirm_delete = False
            self._refresh_stats(); self._refresh_qsos()
        except Exception as e: self._msg(f"Delete: {e}", err=True); self.confirm_delete = False

    # ── drawing ──

    def _draw_header(self):
        scr = self.stdscr; h, w = scr.getmaxyx()
        attr = curses.color_pair(C_HEADER)|curses.A_BOLD
        left = " cqrlog-tui"
        right = f"QSOs: {self.total_qsos}  WAS: {self.was_count}/50  DXCC: {self.dxcc_worked}  {_utc_now()}"
        pad = w - len(left) - len(right) - 1
        _s(scr, 0, 0, (left + " "*max(pad,2) + right).ljust(w-1), attr)

    def _draw_tabs(self, y):
        scr = self.stdscr; h, w = scr.getmaxyx()
        tabs = [(" F2:ATU ",self.VIEW_ATU),(" F5:LOG ",self.VIEW_LOG),(" F6:WAS ",self.VIEW_WAS),
                (" F7:DXCC ",self.VIEW_DXCC),(" F8:SEARCH ",self.VIEW_SEARCH)]
        x = 1
        for label, vid in tabs:
            a = curses.color_pair(C_TAB_ACTIVE)|curses.A_BOLD if self.current_view==vid else curses.color_pair(C_TAB_INACTIVE)
            _s(scr, y, x, label, a); x += len(label)+1
        if self.sat_mode:
            _s(scr, y, x+1, " F3:SAT ON ", curses.color_pair(C_YELLOW)|curses.A_BOLD|curses.A_REVERSE)
        else:
            _s(scr, y, x+1, " F3:SAT ", curses.color_pair(C_TAB_INACTIVE))
        if self.offline_mode:
            _s(scr, y, w-11, " OFFLINE ", curses.color_pair(C_RED)|curses.A_BOLD|curses.A_REVERSE)

    def _draw_status(self):
        scr = self.stdscr; h, w = scr.getmaxyx(); attr = curses.color_pair(C_STATUS)
        if self.message and time.time()-self.message_time < 5:
            line = self.message
        else:
            self.message = ""; v = self.current_view
            if v == self.VIEW_LOG:
                if self.confirm_delete: line = " Press 'y' to confirm delete, any other key to cancel"
                elif self.log_focus == self.FOCUS_FORM:
                    e = " (editing)" if self.editing_id else ""
                    line = f" Ctrl+L:List  Tab:Next  Enter:Save  Esc:Clear{e}  F9:Refresh  F12:Offline  Ctrl+X:Quit"
                else: line = " Ctrl+L:Form  Enter:Edit  d:Delete  PgUp/Dn:Page  F9:Refresh  F12:Offline  Ctrl+X:Quit"
            elif v == self.VIEW_SEARCH: line = " Enter:Search  Esc:Clear  Up/Dn:Scroll  F9:Refresh  Ctrl+X:Quit"
            elif v == self.VIEW_DXCC: line = " w:Worked  n:Needed  a:All  f:Fix DXCC  Up/Dn:Scroll  Ctrl+X:Quit"
            else: line = " Up/Dn:Scroll  F9:Refresh  Ctrl+X:Quit"
        _s(scr, h-1, 0, line.ljust(w-1), attr)

    def _draw_log_view(self, start_y):
        scr = self.stdscr; h, w = scr.getmaxyx()
        cursor_pos = None; form_active = (self.log_focus == self.FOCUS_FORM)
        form_lines = 4; form_y = h - 1 - form_lines

        # Page/filter info
        table_top = start_y + 1
        call_filter = self.fields[0].value.strip()
        if call_filter:
            _s(scr, table_top, 1, f"Filter: {call_filter}  ({self.qso_total} matches)", curses.color_pair(C_YELLOW))
        elif self.qso_total > 0:
            pg = (self.qso_offset // max(1,self.qso_page_size)) + 1
            pgs = max(1, (self.qso_total + max(1,self.qso_page_size)-1)//max(1,self.qso_page_size))
            _s(scr, table_top, 1, f"Page {pg}/{pgs}  ({self.qso_total} QSOs)", curses.color_pair(C_DIM))
        tag = " LIST " if self.log_focus == self.FOCUS_LIST else " FORM "
        _s(scr, table_top, w-len(tag)-2, tag, curses.color_pair(C_TAB_ACTIVE)|curses.A_BOLD)

        # Table header
        hdr_y = table_top + 1
        hdr = f" {'Date':<10} {'Start':<5} {'End':<5} {'Call':<10} {'Freq':>8} {'Mode':<4} {'MyR':<3} {'SnR':<3} {'QTH':<10} {'St':<3} {'Name':<10} {'DXCC':<14} {'Comment'}"
        _s(scr, hdr_y, 0, hdr.ljust(w-1)[:w-1], curses.color_pair(C_TABLE_HDR)|curses.A_BOLD)

        # QSO rows
        row_y = hdr_y + 1; table_rows = form_y - row_y
        self.qso_page_size = max(5, table_rows)
        dl = self.display_list
        for idx, qso in enumerate(dl):
            if row_y >= form_y: break
            rattr = curses.color_pair(C_TABLE_ROW if idx%2==0 else C_TABLE_ALT)
            if idx == self.log_selected and self.log_focus == self.FOCUS_LIST:
                rattr = curses.color_pair(C_HIGHLIGHT)
            ds = str(qso.get("qsodate",""))[:10]
            t1 = str(qso.get("time_on",""))[:5]; t2 = str(qso.get("time_off",""))[:5]
            cl = str(qso.get("callsign",""))[:10]; fr = str(qso.get("freq",""))[:8]
            md = str(qso.get("mode",""))[:4]
            mr = str(qso.get("rst_r",""))[:3]; sr = str(qso.get("rst_s",""))[:3]
            qt = str(qso.get("qth",""))[:10]; st = str(qso.get("state",""))[:3]
            nm = str(qso.get("name",""))[:10]
            adif = qso.get("adif", 0); dx = self._dxcc_name(adif)[:14] if adif else ""
            cm = str(qso.get("remarks",""))
            row = f" {ds:<10} {t1:<5} {t2:<5} {cl:<10} {fr:>8} {md:<4} {mr:<3} {sr:<3} {qt:<10} {st:<3} {nm:<10} {dx:<14} {cm}"
            _s(scr, row_y, 0, row.ljust(w-1)[:w-1], rattr); row_y += 1

        # Separator with comment preview
        preview_qso = self._selected_qso() if self.log_focus == self.FOCUS_LIST else (self.display_list[-1] if self.display_list else None)
        cmt = str(preview_qso.get("remarks","") or "") if preview_qso else ""
        if cmt:
            pcall = str(preview_qso.get("callsign",""))
            preview = f" {pcall}: {cmt} "
            _s(scr, form_y, 0, preview.ljust(w-1)[:w-1], curses.color_pair(C_CYAN))
        elif self.editing_id:
            _s(scr, form_y, 0, " EDITING ", curses.color_pair(C_YELLOW)|curses.A_BOLD|curses.A_REVERSE)
            _hline(scr, form_y, 9, w-10, curses.color_pair(C_DIM))
        else:
            _hline(scr, form_y, 0, w-1, curses.color_pair(C_DIM))

        # Entry form
        if self.sat_mode:
            fy = form_y + 1; x = 2
            for i in range(3):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            fy += 1; x = 2
            for i in range(3, 8):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            fy += 1; x = 2
            for i in range(8, 10):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            comment_idx = 10
        else:
            fy = form_y + 1; x = 2
            for i in range(5):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            fy += 1; x = 2
            for i in range(5, 8):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            fy += 1; x = 2
            for i in range(8, 11):
                pos = self.fields[i].draw(scr, fy, x, active=(form_active and self.active_field==i))
                if pos: cursor_pos = pos
                x += len(self.fields[i].label) + self.fields[i].width + 4
            comment_idx = 11

        comment_label_len = len(self.fields[comment_idx].label) + 2
        remaining = w - x - comment_label_len - 2
        self.fields[comment_idx].width = max(90, remaining)
        pos = self.fields[comment_idx].draw(scr, fy, x, active=(form_active and self.active_field==comment_idx))
        if pos: cursor_pos = pos
        return None if self.log_focus == self.FOCUS_LIST else cursor_pos

    def _draw_was_view(self, start_y):
        scr = self.stdscr; h, w = scr.getmaxyx(); y = start_y + 1
        _s(scr, y, 0, f"  Worked All States: {self.was_count}/50 worked, {self.was_confirmed} confirmed",
           curses.color_pair(C_CYAN)|curses.A_BOLD)
        y += 1
        _s(scr,y,2," XX ",curses.color_pair(C_CONFIRMED)); _s(scr,y,7,"= Confirmed  ",curses.color_pair(C_DIM))
        _s(scr,y,21," XX ",curses.color_pair(C_WORKED)); _s(scr,y,26,"= Worked  ",curses.color_pair(C_DIM))
        _s(scr,y,37," XX ",curses.color_pair(C_NEEDED)); _s(scr,y,42,"= Needed",curses.color_pair(C_DIM))
        y += 2
        state_info = {si["state"]: si for si in self.was_data.get("states", [])}
        geo = [
            (1,0,"AK"),(1,9,"ME"),
            (2,0,"WA"),(2,1,"ID"),(2,2,"MT"),(2,3,"ND"),(2,4,"MN"),(2,8,"VT"),(2,9,"NH"),
            (3,0,"OR"),(3,1,"NV"),(3,2,"WY"),(3,3,"SD"),(3,5,"WI"),(3,6,"MI"),(3,8,"NY"),(3,9,"MA"),
            (4,0,"CA"),(4,1,"UT"),(4,2,"CO"),(4,3,"NE"),(4,4,"IA"),(4,5,"IL"),(4,6,"IN"),(4,7,"OH"),(4,8,"PA"),(4,9,"CT"),(4,10,"RI"),
            (5,1,"AZ"),(5,2,"NM"),(5,3,"KS"),(5,4,"MO"),(5,6,"KY"),(5,7,"WV"),(5,8,"VA"),(5,9,"NJ"),
            (6,3,"OK"),(6,4,"AR"),(6,6,"TN"),(6,8,"NC"),(6,9,"DE"),(6,10,"MD"),
            (7,3,"TX"),(7,4,"LA"),(7,6,"MS"),(7,7,"AL"),(7,8,"SC"),
            (8,0,"HI"),(8,8,"GA"),
            (9,8,"FL"),
        ]
        cw = 5
        for gr, gc, st in geo:
            dy, dx = y + gr, 2 + gc * cw
            if dy >= h - 2: continue
            si = state_info.get(st, {"worked":False,"confirmed":False,"count":0})
            a = curses.color_pair(C_CONFIRMED) if si["confirmed"] else curses.color_pair(C_WORKED) if si["worked"] else curses.color_pair(C_NEEDED)
            _s(scr, dy, dx, f" {st} ", a)

    def _get_dxcc_filtered(self):
        if self.dxcc_view_mode=="worked": return [e for e in self.dxcc_list if e["worked"]]
        if self.dxcc_view_mode=="needed": return [e for e in self.dxcc_list if not e["worked"]]
        return self.dxcc_list

    def _draw_dxcc_view(self, start_y):
        scr = self.stdscr; h, w = scr.getmaxyx(); y = start_y+1
        _s(scr,y,0,f"  DXCC: {self.dxcc_worked} worked, {self.dxcc_confirmed} confirmed",
           curses.color_pair(C_CYAN)|curses.A_BOLD)
        y += 1; x = 2
        for label, mode in [("Worked","worked"),("Needed","needed"),("All","all")]:
            a = curses.color_pair(C_TAB_ACTIVE)|curses.A_BOLD if self.dxcc_view_mode==mode else curses.color_pair(C_TAB_INACTIVE)
            _s(scr,y,x,f" {label} ",a); x += len(label)+3
        _s(scr,y,x+2,"(w/n/a to filter)",curses.color_pair(C_DIM))
        y += 2
        hdr = f" {'ADIF':<6}{'Prefix':<8}{'Entity':<32}{'QSOs':<6}{'Bands':<16}{'Status':<10}"
        _s(scr,y,0,hdr[:w-1],curses.color_pair(C_TABLE_HDR)|curses.A_BOLD); y += 1
        filtered = self._get_dxcc_filtered(); trows = h-y-2
        for idx, e in enumerate(filtered[self.dxcc_scroll:self.dxcc_scroll+trows]):
            if y >= h-2: break
            if e["confirmed"]: st,sa = "Confirmed",curses.color_pair(C_GREEN)
            elif e["worked"]: st,sa = "Worked",curses.color_pair(C_YELLOW)
            else: st,sa = "Needed",curses.color_pair(C_DIM)
            ra = curses.color_pair(C_TABLE_ROW if idx%2==0 else C_TABLE_ALT)
            row = f" {str(e['adif'])[:5]:<6}{str(e['prefix'])[:7]:<8}{str(e['name'])[:31]:<32}{str(e['qso_count'] or '')[:5]:<6}{str(e['bands'] or '')[:15]:<16}"
            _s(scr,y,0,row[:w-len(st)-3],ra); _s(scr,y,max(0,w-len(st)-3),st,sa); y += 1
        fl = len(filtered)
        if fl>0: _s(scr,h-2,0,f" {self.dxcc_scroll+1}-{min(self.dxcc_scroll+trows,fl)} of {fl} ",curses.color_pair(C_DIM))

    def _draw_search_view(self, start_y):
        scr = self.stdscr; h, w = scr.getmaxyx(); y = start_y+1
        _s(scr,y,2,"Search: ",curses.color_pair(C_CYAN)|curses.A_BOLD)
        pos = self.search_field.draw(scr,y,10,active=(self.current_view==self.VIEW_SEARCH))
        _s(scr,y,45,"(Enter to search, Esc to clear)",curses.color_pair(C_DIM))
        y += 2
        if self.search_results:
            _s(scr,y,0,f"  {len(self.search_results)} results",curses.color_pair(C_DIM)); y += 1
            hdr = f" {'Date':<10} {'Start':<5} {'End':<5} {'Call':<10} {'Freq':>8} {'Mode':<4} {'MyR':<3} {'SnR':<3} {'QTH':<10} {'St':<3} {'Name':<10} {'DXCC':<14} {'Comment'}"
            _s(scr,y,0,hdr[:w-1],curses.color_pair(C_TABLE_HDR)|curses.A_BOLD); y += 1
            trows = h-y-2
            for idx, qso in enumerate(self.search_results[self.search_scroll:self.search_scroll+trows]):
                if y >= h-2: break
                ra = curses.color_pair(C_TABLE_ROW if idx%2==0 else C_TABLE_ALT)
                adif = qso.get("adif",0); dx = self._dxcc_name(adif)[:14] if adif else ""
                row = (f" {str(qso.get('qsodate',''))[:10]:<10} {str(qso.get('time_on',''))[:5]:<5} "
                       f"{str(qso.get('time_off',''))[:5]:<5} {str(qso.get('callsign',''))[:10]:<10} "
                       f"{str(qso.get('freq',''))[:8]:>8} {str(qso.get('mode',''))[:4]:<4} "
                       f"{str(qso.get('rst_r',''))[:3]:<3} {str(qso.get('rst_s',''))[:3]:<3} "
                       f"{str(qso.get('qth',''))[:10]:<10} {str(qso.get('state',''))[:3]:<3} "
                       f"{str(qso.get('name',''))[:10]:<10} {dx:<14} {str(qso.get('remarks',''))}")
                _s(scr,y,0,row.ljust(w-1)[:w-1],ra); y += 1
        return pos

    def _draw_atu_view(self, start_y):
        scr = self.stdscr; h, w = scr.getmaxyx(); y = start_y + 1
        _s(scr, y, 0, f"  Antenna Tuner Settings  ({self.atu_path})",
           curses.color_pair(C_CYAN)|curses.A_BOLD)
        y += 2; trows = h - y - 2
        for idx, line in enumerate(self.atu_lines[self.atu_scroll:self.atu_scroll+trows]):
            if y >= h - 2: break
            _s(scr, y, 1, f" {line}", curses.color_pair(C_TABLE_ROW if idx%2==0 else C_TABLE_ALT)); y += 1
        total = len(self.atu_lines)
        if total > trows:
            _s(scr, h-2, 0, f" Line {self.atu_scroll+1}-{min(self.atu_scroll+trows, total)} of {total} ",
               curses.color_pair(C_DIM))

    def _draw(self):
        scr = self.stdscr; scr.erase(); h, w = scr.getmaxyx()
        if h<15 or w<80:
            _s(scr,0,0,"Terminal too small (need 80x15+)",curses.color_pair(C_RED)); scr.refresh(); return
        self._draw_header(); self._draw_tabs(1)
        cp = None
        if self.current_view==self.VIEW_LOG: cp = self._draw_log_view(2)
        elif self.current_view==self.VIEW_WAS: self._draw_was_view(2)
        elif self.current_view==self.VIEW_DXCC: self._draw_dxcc_view(2)
        elif self.current_view==self.VIEW_SEARCH: cp = self._draw_search_view(2)
        elif self.current_view==self.VIEW_ATU: self._draw_atu_view(2)
        self._draw_status()
        if cp:
            try: curses.curs_set(1); scr.move(cp[0],cp[1])
            except curses.error: pass
        else:
            try: curses.curs_set(0)
            except curses.error: pass
        scr.refresh()

    # ── keys ──

    def _handle_log_key(self, ch):
        if self.confirm_delete:
            if ch in (ord('y'),ord('Y')): self._delete_selected()
            else: self.confirm_delete = False; self._msg("Delete cancelled")
            return
        if ch == 12:
            if self.log_focus == self.FOCUS_FORM:
                self.log_focus = self.FOCUS_LIST
                self.log_selected = max(0, len(self.display_list) - 1)
            else: self.log_focus = self.FOCUS_FORM
            return
        if self.log_focus == self.FOCUS_FORM: self._handle_form_key(ch)
        else: self._handle_list_key(ch)

    def _handle_form_key(self, ch):
        if ch in (9, ord('\t')):
            self.active_field = (self.active_field+1) % len(self.fields)
            self.fields[self.active_field].enter()
        elif ch in (curses.KEY_BTAB, 353):
            self.active_field = (self.active_field-1) % len(self.fields)
            self.fields[self.active_field].enter()
        elif ch in (10, curses.KEY_ENTER): self._save_qso()
        elif ch == 27:
            self._clear_form(); self._msg("Form cleared")
            self.qso_offset = 0; self._refresh_qsos()
        elif ch == curses.KEY_PPAGE:
            if not self.fields[0].value.strip() and self.qso_offset >= self.qso_page_size:
                self.qso_offset -= self.qso_page_size; self._refresh_qsos()
        elif ch == curses.KEY_NPAGE:
            if not self.fields[0].value.strip() and self.qso_offset + self.qso_page_size < self.qso_total:
                self.qso_offset += self.qso_page_size; self._refresh_qsos()
        else:
            if 0 <= self.active_field < len(self.fields):
                was_empty = not self.fields[0].value.strip()
                self.fields[self.active_field].handle_key(ch)
                if self.active_field == 0:
                    now_has = self.fields[0].value.strip()
                    if was_empty and now_has:
                        if not self.fields[8].value.strip(): self.fields[8].set(_utc_date())
                        if not self.sat_mode and not self.fields[9].value.strip():
                            self.fields[9].set(_utc_time())
                    elif not now_has:
                        self.fields[8].clear()
                        if not self.sat_mode: self.fields[9].clear()
                    self.qso_offset = 0; self._refresh_qsos()

    def _handle_list_key(self, ch):
        dl = self.display_list; n = len(dl)
        if ch == curses.KEY_DOWN:
            if self.log_selected < n-1: self.log_selected += 1
            elif self.qso_offset + self.qso_page_size < self.qso_total:
                self.qso_offset += self.qso_page_size; self._refresh_qsos(); self.log_selected = 0
        elif ch == curses.KEY_UP:
            if self.log_selected > 0: self.log_selected -= 1
            elif self.qso_offset > 0:
                self.qso_offset -= self.qso_page_size; self._refresh_qsos()
                self.log_selected = len(self.display_list)-1
        elif ch == curses.KEY_NPAGE:
            if self.qso_offset + self.qso_page_size < self.qso_total:
                self.qso_offset += self.qso_page_size; self._refresh_qsos(); self.log_selected = 0
        elif ch == curses.KEY_PPAGE:
            if self.qso_offset >= self.qso_page_size:
                self.qso_offset -= self.qso_page_size; self._refresh_qsos()
                self.log_selected = len(self.display_list)-1
        elif ch in (10, curses.KEY_ENTER):
            qso = self._selected_qso()
            if qso: self._load_qso(qso)
        elif ch in (ord('d'), curses.KEY_DC):
            qso = self._selected_qso()
            if qso: self.confirm_delete = True; self._msg(f"Delete {qso.get('callsign','?')}? Press 'y' to confirm")

    def _handle_dxcc_key(self, ch):
        h, _ = self.stdscr.getmaxyx(); trows = h-8; fl = len(self._get_dxcc_filtered())
        if ch==curses.KEY_UP: self.dxcc_scroll = max(0, self.dxcc_scroll-1)
        elif ch==curses.KEY_DOWN: self.dxcc_scroll = min(max(0,fl-trows), self.dxcc_scroll+1)
        elif ch==curses.KEY_PPAGE: self.dxcc_scroll = max(0, self.dxcc_scroll-trows)
        elif ch==curses.KEY_NPAGE: self.dxcc_scroll = min(max(0,fl-trows), self.dxcc_scroll+trows)
        elif ch==ord('w'): self.dxcc_view_mode="worked"; self.dxcc_scroll=0
        elif ch==ord('n'): self.dxcc_view_mode="needed"; self.dxcc_scroll=0
        elif ch==ord('a'): self.dxcc_view_mode="all"; self.dxcc_scroll=0
        elif ch==curses.KEY_HOME: self.dxcc_scroll=0
        elif ch==curses.KEY_END: self.dxcc_scroll=max(0,fl-trows)
        elif ch==ord('f'):
            self._msg("Fixing DXCC entities...")
            try:
                count = self.db.fix_dxcc_all()
                self._msg(f"Updated {count} QSO(s)"); self._refresh_stats(); self._refresh_dxcc()
                self.dxcc_name_cache = {}
            except Exception as e: self._msg(f"Fix error: {e}", err=True)

    def _handle_search_key(self, ch):
        h, _ = self.stdscr.getmaxyx(); trows = h-9
        if ch in (10,curses.KEY_ENTER): self._do_search()
        elif ch==27: self.search_field.clear(); self.search_results=[]
        elif ch==curses.KEY_UP: self.search_scroll=max(0,self.search_scroll-1)
        elif ch==curses.KEY_DOWN: self.search_scroll=min(max(0,len(self.search_results)-trows),self.search_scroll+1)
        elif ch==curses.KEY_PPAGE: self.search_scroll=max(0,self.search_scroll-trows)
        elif ch==curses.KEY_NPAGE: self.search_scroll=min(max(0,len(self.search_results)-trows),self.search_scroll+trows)
        else: self.search_field.handle_key(ch)

    def _handle_atu_key(self, ch):
        h, _ = self.stdscr.getmaxyx(); trows = h - 6; total = len(self.atu_lines)
        if ch == curses.KEY_UP: self.atu_scroll = max(0, self.atu_scroll - 1)
        elif ch == curses.KEY_DOWN: self.atu_scroll = min(max(0, total - trows), self.atu_scroll + 1)
        elif ch == curses.KEY_PPAGE: self.atu_scroll = max(0, self.atu_scroll - trows)
        elif ch == curses.KEY_NPAGE: self.atu_scroll = min(max(0, total - trows), self.atu_scroll + trows)
        elif ch == curses.KEY_HOME: self.atu_scroll = 0
        elif ch == curses.KEY_END: self.atu_scroll = max(0, total - trows)
        elif ch == curses.KEY_F9: self._load_atu(); self._msg("ATU file reloaded")

    def _handle_key(self, ch):
        typing = (self.current_view in (self.VIEW_LOG, self.VIEW_SEARCH))
        if ch == 24 or (ch == ord('q') and not typing): self.running = False; return
        elif ch==curses.KEY_F2: self.current_view=self.VIEW_ATU; self._load_atu(); return
        elif ch==curses.KEY_F3:
            self.sat_mode = not self.sat_mode
            self.fields = self.sat_fields if self.sat_mode else self.hf_fields
            self.active_field = 0; self._msg("SAT mode ON" if self.sat_mode else "SAT mode OFF"); return
        elif ch==curses.KEY_F5: self.current_view=self.VIEW_LOG; self._refresh_qsos(); return
        elif ch==curses.KEY_F6: self.current_view=self.VIEW_WAS; self._refresh_stats(); return
        elif ch==curses.KEY_F7:
            self.current_view=self.VIEW_DXCC
            if not self.dxcc_list: self._refresh_dxcc()
            return
        elif ch==curses.KEY_F8: self.current_view=self.VIEW_SEARCH; return
        elif ch==curses.KEY_F9:
            self._refresh_stats(); self._refresh_qsos(); self._refresh_dxcc(); self._msg("Refreshed"); return
        elif ch==curses.KEY_F12:
            self.offline_mode = not self.offline_mode
            self._msg("Offline ON" if self.offline_mode else "Offline OFF"); return
        v = self.current_view
        if v==self.VIEW_LOG: self._handle_log_key(ch)
        elif v==self.VIEW_WAS: pass
        elif v==self.VIEW_DXCC: self._handle_dxcc_key(ch)
        elif v==self.VIEW_SEARCH: self._handle_search_key(ch)
        elif v==self.VIEW_ATU: self._handle_atu_key(ch)

    def run(self, stdscr):
        self.stdscr = stdscr; _init_colors()
        curses.curs_set(1); stdscr.timeout(500); stdscr.keypad(True)
        import sys
        sys.stdout.write("\033[1 q"); sys.stdout.flush()
        h, w = stdscr.getmaxyx()
        self.qso_page_size = max(10, h - 10)
        self._refresh_stats(); self._refresh_qsos()
        self._load_persistent_defaults()
        while self.running:
            self._draw()
            try:
                ch = stdscr.getch()
                if ch == -1: continue
                if ch == curses.KEY_RESIZE: curses.update_lines_cols(); continue
                self._handle_key(ch)
            except KeyboardInterrupt: self.running = False
        sys.stdout.write("\033[0 q"); sys.stdout.flush()


def run_tui(db):
    locale.setlocale(locale.LC_ALL, "")
    curses.wrapper(CQRTui(db).run)
