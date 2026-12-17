"""Database access layer – talks to the same MariaDB that CQRLOG uses.

Each query opens a fresh connection and closes it immediately.
CQRLOG's embedded MariaDB aggressively kills idle connections.
"""

from __future__ import annotations

import datetime as dt
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import mysql.connector
from mysql.connector import MySQLConnection
from mysql.connector.errors import Error as MySQLError

from .config import DBConfig, load_config


@dataclass
class QSO:
    callsign: str = ""
    qsodate: str = ""
    time_on: str = ""
    time_off: str = ""
    freq: str = ""
    mode: str = "SSB"
    rst_s: str = "59"
    rst_r: str = "59"
    state: str = ""
    qth: str = ""
    name: str = ""
    remarks: str = ""
    band: str = ""
    qsl_s: str = ""
    qsl_r: str = ""
    adif: int = 0
    loc: str = ""
    prop_mode: str = ""
    sat_name: str = ""


# Frequency -> band mapping (wavelength-based, matching CQRLOG)
_BAND_MAP = [
    (1.8, 2.0, "160"),
    (3.5, 4.0, "80"),
    (5.3, 5.4, "60"),
    (7.0, 7.3, "40"),
    (10.1, 10.15, "30"),
    (14.0, 14.35, "20"),
    (18.068, 18.168, "17"),
    (21.0, 21.45, "15"),
    (24.89, 24.99, "12"),
    (28.0, 29.7, "10"),
    (50.0, 54.0, "6"),
    (144.0, 148.0, "2"),
    (420.0, 450.0, "0.7"),
]

_BAND_NORMALIZE = {
    "1.8": "160", "3.5": "80", "5": "60", "7": "40",
    "14": "20", "18": "17", "21": "15", "24": "12",
    "28": "10", "50": "6", "144": "2", "432": "0.7",
    "160": "160", "80": "80", "60": "60", "40": "40", "30": "30",
    "20": "20", "17": "17", "15": "15", "12": "12", "10": "10",
    "6": "6", "2": "2", "0.7": "0.7",
    "160M": "160", "80M": "80", "60M": "60", "40M": "40", "30M": "30",
    "20M": "20", "17M": "17", "15M": "15", "12M": "12", "10M": "10",
    "6M": "6", "2M": "2", "70CM": "0.7", "70": "0.7",
}


def freq_to_band(freq_mhz: float) -> str:
    for lo, hi, band in _BAND_MAP:
        if lo <= freq_mhz <= hi:
            return band
    return ""


def normalize_band(band: str) -> str:
    if not band:
        return ""
    return _BAND_NORMALIZE.get(band.strip().upper(), band.strip())


class CQRDatabase:

    def __init__(self, cfg: Optional[DBConfig] = None):
        self.cfg = cfg or load_config()
        self._sat_columns: Optional[Dict[str, str]] = None

    def _connect(self, database: Optional[str] = None) -> MySQLConnection:
        conn_kwargs = dict(
            host=self.cfg.host, port=self.cfg.port,
            user=self.cfg.user, password=self.cfg.password,
            database=database or self.cfg.db_name,
            charset="utf8", autocommit=True,
        )
        if self.cfg.unix_socket:
            conn_kwargs["unix_socket"] = self.cfg.unix_socket
        return mysql.connector.connect(**conn_kwargs)

    @contextmanager
    def cursor(self, database: Optional[str] = None, dictionary: bool = True):
        conn = self._connect(database)
        try:
            cur = conn.cursor(dictionary=dictionary, buffered=True)
            try:
                yield cur
            finally:
                cur.close()
        finally:
            conn.close()

    def _discover_sat_columns(self) -> Dict[str, str]:
        if self._sat_columns is not None:
            return self._sat_columns
        self._sat_columns = {}
        try:
            with self.cursor() as cur:
                cur.execute("SHOW COLUMNS FROM cqrlog_main")
                cols = {row["Field"].lower(): row["Field"] for row in cur.fetchall()}
            for logical, candidates in [
                ("sat_name", ["sat_name", "satname", "satellite", "sat"]),
                ("prop_mode", ["prop_mode", "propmode", "propagation"]),
                ("loc", ["loc", "locator", "gridsquare", "grid"]),
            ]:
                for c in candidates:
                    if c in cols:
                        self._sat_columns[logical] = cols[c]
                        break
        except Exception:
            pass
        return self._sat_columns

    def test_connection(self) -> bool:
        try:
            with self.cursor() as cur:
                cur.execute("SELECT 1")
            return True
        except Exception:
            return False

    def list_logs(self) -> List[Dict]:
        with self.cursor(database=self.cfg.common_db) as cur:
            cur.execute("SELECT log_nr, log_name FROM log_list ORDER BY log_nr")
            return cur.fetchall()

    def total_qsos(self) -> int:
        with self.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM cqrlog_main")
            row = cur.fetchone()
            return int(row["cnt"]) if row else 0

    def dxcc_summary(self) -> Dict[str, int]:
        with self.cursor() as cur:
            cur.execute(
                "SELECT COUNT(DISTINCT adif) AS worked, "
                "SUM(CASE WHEN confirmed = 1 THEN 1 ELSE 0 END) AS confirmed "
                "FROM (SELECT adif, "
                "MAX(CASE WHEN qsl_r IN ('Q','L','E','Y') THEN 1 ELSE 0 END) AS confirmed "
                "FROM cqrlog_main WHERE adif > 0 GROUP BY adif) AS d"
            )
            row = cur.fetchone()
            return {
                "worked": int(row["worked"] or 0) if row else 0,
                "confirmed": int(row["confirmed"] or 0) if row else 0,
            }

    def was_status(self) -> Dict[str, Any]:
        all_states = [
            "AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA",
            "HI","ID","IL","IN","IA","KS","KY","LA","ME","MD",
            "MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ",
            "NM","NY","NC","ND","OH","OK","OR","PA","RI","SC",
            "SD","TN","TX","UT","VT","VA","WA","WV","WI","WY",
        ]
        with self.cursor() as cur:
            cur.execute(
                "SELECT UPPER(state) AS st, COUNT(*) AS cnt, "
                "MAX(CASE WHEN qsl_r IN ('Q','L','E','Y') THEN 1 ELSE 0 END) AS confirmed "
                "FROM cqrlog_main WHERE state != '' AND state IS NOT NULL "
                "GROUP BY UPPER(state)"
            )
            worked = {}
            for row in cur.fetchall():
                st = row["st"].strip().upper()
                if st in all_states:
                    worked[st] = {"count": int(row["cnt"]), "confirmed": bool(row["confirmed"])}
        states = []
        for st in all_states:
            if st in worked:
                states.append({"state": st, "worked": True,
                               "confirmed": worked[st]["confirmed"], "count": worked[st]["count"]})
            else:
                states.append({"state": st, "worked": False, "confirmed": False, "count": 0})
        count = sum(1 for s in states if s["worked"])
        confirmed = sum(1 for s in states if s["confirmed"])
        return {"states": states, "count": count, "confirmed": confirmed}

    def dxcc_status(self) -> List[Dict[str, Any]]:
        try:
            with self.cursor(database=self.cfg.common_db) as cur:
                cur.execute("SELECT adif, pref, name FROM dxcc_ref WHERE adif > 0 ORDER BY name")
                refs = {row["adif"]: row for row in cur.fetchall()}
        except Exception:
            refs = {}
        with self.cursor() as cur:
            cur.execute(
                "SELECT adif, COUNT(*) as qso_count, "
                "GROUP_CONCAT(DISTINCT band ORDER BY CAST(band AS DECIMAL(10,1)) DESC) as bands, "
                "MAX(CASE WHEN qsl_r IN ('Q','L','E','Y') THEN 1 ELSE 0 END) as confirmed "
                "FROM cqrlog_main WHERE adif > 0 GROUP BY adif ORDER BY adif"
            )
            worked = {row["adif"]: row for row in cur.fetchall()}
        entities = []
        all_adifs = set(refs.keys()) | set(worked.keys())
        for adif in sorted(all_adifs):
            ref = refs.get(adif, {})
            w = worked.get(adif)
            entities.append({
                "adif": adif, "prefix": ref.get("pref", ""),
                "name": ref.get("name", f"ADIF #{adif}"),
                "worked": w is not None,
                "confirmed": bool(w["confirmed"]) if w else False,
                "qso_count": int(w["qso_count"]) if w else 0,
                "bands": w["bands"] if w else "",
            })
        return entities

    def query_qsos(self, search: str = "", callsign: str = "",
                   limit: int = 50, offset: int = 0,
                   order_by: str = "qsodate DESC, time_on DESC") -> Tuple[List[Dict], int]:
        where = ""
        params: list = []
        if callsign:
            where = "WHERE callsign LIKE %s"
            params = [f"%{callsign}%"]
        elif search:
            where = ("WHERE callsign LIKE %s OR name LIKE %s OR qth LIKE %s "
                     "OR state LIKE %s OR remarks LIKE %s")
            pat = f"%{search}%"
            params = [pat, pat, pat, pat, pat]
        with self.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS cnt FROM cqrlog_main {where}", params)
            total = int(cur.fetchone()["cnt"])
        with self.cursor() as cur:
            cur.execute(
                f"SELECT * FROM cqrlog_main {where} ORDER BY {order_by} LIMIT %s OFFSET %s",
                params + [limit, offset])
            rows = cur.fetchall()
        return rows, total

    def add_qso(self, qso: QSO) -> int:
        if not qso.band and qso.freq:
            try:
                qso.band = freq_to_band(float(qso.freq))
            except ValueError:
                pass
        columns = ["callsign","qsodate","time_on","time_off","freq","mode",
                    "rst_s","rst_r","state","qth","name","remarks",
                    "band","qsl_s","qsl_r","adif"]
        vals = [qso.callsign, qso.qsodate, qso.time_on, qso.time_off,
                qso.freq, qso.mode, qso.rst_s, qso.rst_r,
                qso.state, qso.qth, qso.name, qso.remarks,
                qso.band, qso.qsl_s, qso.qsl_r, qso.adif]
        sat_cols = self._discover_sat_columns()
        if "sat_name" in sat_cols:
            columns.append(sat_cols["sat_name"]); vals.append(qso.sat_name)
        if "prop_mode" in sat_cols:
            columns.append(sat_cols["prop_mode"]); vals.append(qso.prop_mode)
        if "loc" in sat_cols:
            columns.append(sat_cols["loc"]); vals.append(qso.loc)
        placeholders = ", ".join(["%s"] * len(vals))
        sql = f"INSERT INTO cqrlog_main ({', '.join(columns)}) VALUES ({placeholders})"
        with self.cursor() as cur:
            cur.execute(sql, vals)
            return cur.lastrowid or 0

    def update_qso(self, qso_id: int, qso: QSO) -> bool:
        if not qso.band and qso.freq:
            try:
                qso.band = freq_to_band(float(qso.freq))
            except ValueError:
                pass
        sets = ["callsign=%s","qsodate=%s","time_on=%s","time_off=%s",
                "freq=%s","mode=%s","rst_s=%s","rst_r=%s","state=%s",
                "qth=%s","name=%s","remarks=%s","band=%s","qsl_s=%s",
                "qsl_r=%s","adif=%s"]
        vals = [qso.callsign, qso.qsodate, qso.time_on, qso.time_off,
                qso.freq, qso.mode, qso.rst_s, qso.rst_r,
                qso.state, qso.qth, qso.name, qso.remarks,
                qso.band, qso.qsl_s, qso.qsl_r, qso.adif]
        sat_cols = self._discover_sat_columns()
        if "sat_name" in sat_cols:
            sets.append(f"{sat_cols['sat_name']}=%s"); vals.append(qso.sat_name)
        if "prop_mode" in sat_cols:
            sets.append(f"{sat_cols['prop_mode']}=%s"); vals.append(qso.prop_mode)
        if "loc" in sat_cols:
            sets.append(f"{sat_cols['loc']}=%s"); vals.append(qso.loc)
        vals.append(qso_id)
        sql = f"UPDATE cqrlog_main SET {', '.join(sets)} WHERE id_cqrlog_main=%s"
        with self.cursor() as cur:
            cur.execute(sql, vals)
            return cur.rowcount > 0

    def delete_qso(self, qso_id: int) -> bool:
        with self.cursor() as cur:
            cur.execute("DELETE FROM cqrlog_main WHERE id_cqrlog_main = %s", (qso_id,))
            return cur.rowcount > 0

    def search_callsign(self, callsign: str) -> List[Dict]:
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM cqrlog_main WHERE callsign LIKE %s "
                "ORDER BY qsodate DESC, time_on DESC", (f"%{callsign}%",))
            return cur.fetchall()

    def dxcc_names(self) -> Dict[int, str]:
        try:
            with self.cursor(database=self.cfg.common_db) as cur:
                cur.execute("SELECT adif, name FROM dxcc_ref WHERE adif > 0")
                return {int(row["adif"]): row["name"] for row in cur.fetchall()}
        except Exception:
            return {}

    def _load_dxcc_prefixes(self) -> List[Tuple[str, int]]:
        """Load DXCC prefixes from database tables + built-in ITU ranges."""
        if hasattr(self, "_prefix_cache") and self._prefix_cache:
            return self._prefix_cache
        found = {}
        try:
            with self.cursor(database=self.cfg.common_db) as cur:
                cur.execute("SHOW TABLES")
                tables = [list(row.values())[0] for row in cur.fetchall()]
            for table in tables:
                try:
                    with self.cursor(database=self.cfg.common_db) as cur:
                        cur.execute(f"SHOW COLUMNS FROM `{table}`")
                        cols = {row["Field"].lower(): row["Field"] for row in cur.fetchall()}
                    pref_col = None
                    for c in ["pref","prefix","pfx","callsign","call"]:
                        if c in cols: pref_col = cols[c]; break
                    adif_col = None
                    for c in ["adif","dxcc","dxcc_id","entity"]:
                        if c in cols: adif_col = cols[c]; break
                    if pref_col and adif_col:
                        with self.cursor(database=self.cfg.common_db) as cur:
                            cur.execute(f"SELECT `{pref_col}`, `{adif_col}` FROM `{table}` WHERE `{adif_col}` > 0")
                            for row in cur.fetchall():
                                p = str(row[pref_col]).strip().upper()
                                adif = int(row[adif_col])
                                if p and adif > 0:
                                    for pp in p.replace(";",",").split(","):
                                        pp = pp.strip()
                                        if pp: found[pp] = adif
                except Exception:
                    continue
        except Exception:
            pass

        # ITU prefix range allocations (start, end, adif)
        _ITU_RANGES = [
            ("AA","AL",291),("AM","AO",281),("AP","AS",372),("AT","AW",324),("AX","AX",150),("AY","AZ",100),
            ("CA","CE",112),("CF","CK",1),("CL","CM",70),("CN","CN",446),("CO","CO",70),("CP","CP",104),
            ("CQ","CU",272),("CV","CX",279),("CY","CZ",1),
            ("DA","DR",230),("DS","DT",137),("DU","DZ",375),
            ("EA","EH",281),("EI","EJ",245),("EK","EK",14),("EL","EL",247),("EM","EO",288),
            ("EP","EQ",330),("ER","ER",179),("ES","ES",52),("ET","ET",227),("EU","EW",27),
            ("EX","EX",69),("EY","EY",262),("EZ","EZ",280),
            ("FA","FZ",227),
            ("GA","GZ",223),
            ("HA","HA",239),("HB","HB",287),("HC","HD",120),("HE","HE",287),("HH","HH",78),
            ("HI","HI",72),("HJ","HK",116),("HL","HL",137),("HO","HP",88),("HQ","HR",80),
            ("HS","HS",387),("HV","HV",295),("HZ","HZ",378),
            ("IA","IZ",248),
            ("JA","JS",339),("JT","JV",363),("JW","JW",259),("JX","JX",118),("JY","JY",342),
            ("KA","KZ",291),
            ("LA","LN",266),("LO","LW",100),("LX","LX",254),("LY","LY",146),("LZ","LZ",212),
            ("MA","MZ",223),
            ("NA","NZ",291),
            ("OA","OC",136),("OD","OD",354),("OE","OE",206),("OF","OJ",224),("OK","OL",503),
            ("OM","OM",504),("ON","OT",209),("OU","OZ",222),
            ("PA","PI",263),("PJ","PJ",517),("PP","PY",108),("PZ","PZ",140),
            ("RA","RZ",15),
            ("SA","SM",284),("SN","SR",269),("SU","SU",478),("SV","SZ",236),
            ("TA","TC",390),("TD","TD",76),("TE","TE",308),("TF","TF",242),("TG","TG",76),
            ("TI","TI",308),("TJ","TJ",406),("TK","TK",214),("TL","TL",408),
            ("TM","TM",227),("TN","TN",412),("TO","TO",227),("TP","TP",227),
            ("TR","TR",420),("TS","TS",474),("TT","TT",410),("TU","TU",428),
            ("TV","TV",227),("TX","TX",227),("TY","TY",416),("TZ","TZ",442),
            ("UA","UI",15),("UJ","UM",292),("UN","UQ",130),("UR","UZ",288),
            ("VA","VG",1),("VH","VN",150),("VO","VO",1),("VP","VQ",283),("VR","VR",321),
            ("VU","VU",324),("VX","VY",1),("VZ","VZ",150),
            ("WA","WZ",291),
            ("XA","XI",50),("XJ","XO",1),("XP","XP",237),("XQ","XR",112),("XS","XS",318),
            ("XT","XT",480),("XU","XU",312),("XV","XV",293),("XW","XW",143),("XX","XX",152),("XY","XZ",309),
            ("YA","YA",3),("YB","YH",327),("YI","YI",333),("YJ","YJ",158),("YK","YK",384),
            ("YL","YL",145),("YM","YM",390),("YN","YN",86),("YO","YR",275),("YS","YS",74),
            ("YT","YU",296),("YV","YY",148),
            ("ZA","ZA",7),("ZB","ZJ",283),("ZK","ZM",170),("ZP","ZP",132),("ZR","ZU",462),("ZV","ZZ",108),
        ]
        _ITU_NUM = [
            ("2D","2W",223),
            ("3A","3A",260),("3B","3B",165),("3C","3C",49),("3D","3D",468),
            ("3G","3G",112),("3V","3V",474),("3W","3W",293),("3X","3X",107),("3Z","3Z",269),
            ("4A","4C",50),("4D","4I",375),("4J","4K",18),("4L","4L",75),("4M","4M",148),
            ("4P","4S",315),("4U","4U",289),("4X","4Z",336),
            ("5A","5A",436),("5B","5B",215),("5C","5G",446),("5H","5I",470),("5J","5K",116),
            ("5N","5O",450),("5P","5Q",222),("5R","5S",438),("5T","5T",444),("5U","5U",187),
            ("5V","5V",483),("5W","5W",190),("5X","5X",286),("5Y","5Z",430),
            ("6K","6N",137),("6O","6O",232),("6V","6W",456),("6Y","6Y",82),
            ("7J","7N",339),("7O","7O",492),("7P","7P",432),("7Q","7Q",440),("7R","7R",400),
            ("7S","7S",284),("7T","7Y",400),("7Z","7Z",378),
            ("8J","8N",339),("8P","8P",62),("8Q","8Q",159),("8R","8R",129),("8S","8S",284),
            ("8T","8Y",324),("8Z","8Z",378),
            ("9A","9A",497),("9G","9G",424),("9H","9H",257),("9I","9J",482),("9K","9K",348),
            ("9L","9L",458),("9M","9M",299),("9N","9N",369),("9U","9U",404),("9V","9V",381),
            ("9W","9W",299),("9X","9X",454),("9Y","9Z",90),
            ("J2","J2",382),("J3","J3",77),("J4","J4",236),("J5","J5",109),
            ("J6","J6",97),("J7","J7",95),("J8","J8",98),
            ("A2","A2",402),("A3","A3",160),("A4","A4",370),("A5","A5",307),("A6","A6",391),
            ("A7","A7",376),("A9","A9",304),
            ("C2","C2",157),("C3","C3",203),("C4","C4",215),("C5","C5",422),("C6","C6",60),
            ("C8","C9",366),
            ("D2","D3",401),("D4","D4",409),("D6","D6",411),
            ("E2","E2",387),("E3","E3",51),("E4","E4",510),("E7","E7",501),
            ("H2","H2",215),("H4","H4",185),
            ("P2","P2",163),("P3","P3",215),("P4","P4",91),("P5","P5",344),
            ("S2","S3",305),("S5","S5",499),("S7","S7",379),("S9","S9",219),
            ("T2","T2",282),("T5","T5",232),("T6","T6",3),("T7","T7",278),("T8","T8",22),("T9","T9",501),
            ("V2","V2",94),("V3","V3",66),("V4","V4",249),("V5","V5",464),("V6","V6",168),
            ("V7","V7",491),("V8","V8",345),
            ("Z2","Z2",452),("Z3","Z3",502),("Z6","Z6",522),("Z8","Z8",521),
        ]

        def _range_match(call: str) -> int:
            if len(call) < 2: return 0
            c2 = call[:2]
            for start, end, adif in _ITU_RANGES + _ITU_NUM:
                if len(start) == 2 and start <= c2 <= end:
                    return adif
            single = {"K":291,"N":291,"W":291,"R":15,"F":227,"G":223,"I":248,"M":223}
            return single.get(call[0], 0)

        self._itu_range_match = _range_match
        self._prefix_cache = sorted(found.items(), key=lambda x: len(x[0]), reverse=True)
        return self._prefix_cache

    def lookup_dxcc(self, callsign: str) -> int:
        if not callsign: return 0
        callsign = callsign.upper().strip()
        prefixes = self._load_dxcc_prefixes()
        parts = callsign.split("/")
        for part in sorted(parts, key=len):
            for pref, adif in prefixes:
                if part.startswith(pref):
                    return adif
        if hasattr(self, "_itu_range_match"):
            for part in sorted(parts, key=len):
                result = self._itu_range_match(part)
                if result: return result
        return 0

    def fix_dxcc_all(self) -> int:
        self._load_dxcc_prefixes()
        with self.cursor() as cur:
            cur.execute("SELECT id_cqrlog_main, callsign, adif FROM cqrlog_main")
            rows = cur.fetchall()
        updated = 0
        for row in rows:
            call = str(row.get("callsign", "")).upper().strip()
            if not call: continue
            new_adif = self.lookup_dxcc(call)
            if new_adif and new_adif != int(row.get("adif", 0) or 0):
                with self.cursor() as cur:
                    cur.execute("UPDATE cqrlog_main SET adif=%s WHERE id_cqrlog_main=%s",
                                (new_adif, row["id_cqrlog_main"]))
                    updated += cur.rowcount
        return updated

    def fix_bands_all(self) -> int:
        with self.cursor() as cur:
            cur.execute("SELECT id_cqrlog_main, freq, band FROM cqrlog_main")
            rows = cur.fetchall()
        updated = 0
        for row in rows:
            freq_str = str(row.get("freq", "") or "").strip()
            old_band = str(row.get("band", "") or "").strip()
            new_band = old_band
            if freq_str:
                try: new_band = freq_to_band(float(freq_str))
                except (ValueError, TypeError): pass
            if not new_band and old_band:
                new_band = normalize_band(old_band)
            elif not new_band:
                continue
            if new_band != old_band:
                with self.cursor() as cur:
                    cur.execute("UPDATE cqrlog_main SET band=%s WHERE id_cqrlog_main=%s",
                                (new_band, row["id_cqrlog_main"]))
                    updated += cur.rowcount
        return updated
