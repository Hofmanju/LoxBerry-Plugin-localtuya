#!/usr/bin/env python3
"""LoxBerry Plugin LocalTuya - lokale Steuerung von Tuya/Ledvance Steckdosen.

Aufrufe:
  localtuya.py daemon              Dienst: pollt Geraete, MQTT, Status-Datei, Befehle
  localtuya.py register            Topics beim MQTT Gateway (v1/v2) anmelden
  localtuya.py unregister          Topics wieder abmelden
  localtuya.py status <name>       Direktabfrage (oeffnet eine 2. Verbindung zur Dose!)
  localtuya.py on|off|toggle <name>

Befehle per MQTT (<basis>/<name>/cmd) oder control.php: on, off, toggle, reset_energy, reset_power, reset_stats

Diagnose: kill -USR1 <PID> schreibt alle Threads mit Stacktrace ins Log (und nach threads.log).
"""
import collections
import faulthandler
import fcntl
import glob
import json
import logging
import logging.handlers
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback

# Plugin-Ordner aus dem eigenen Pfad (<LoxBerry>/bin/plugins/<Ordner>/localtuya.py). LoxBerry vergibt den
# Ordner bei der Installation; ist "localtuya" schon belegt, heisst er z. B. "localtuya01". Nie fest annehmen.
PLUGIN = os.path.basename(os.path.dirname(os.path.abspath(__file__))) or "localtuya"
if PLUGIN in ("bin", ""):  # Aufruf aus dem Quellordner (Entwicklung/Test)
    PLUGIN = "localtuya"
# <LoxBerry>/bin/plugins/localtuya/localtuya.py -> drei Ebenen hoch = LoxBerry-Basisordner
LBHOME = os.environ.get("LBHOMEDIR") or os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
CFGDIR = f"{LBHOME}/config/plugins/{PLUGIN}"
DATADIR = f"{LBHOME}/data/plugins/{PLUGIN}"
LOGDIR = f"{LBHOME}/log/plugins/{PLUGIN}"
CFG = f"{CFGDIR}/localtuya.json"
GENERAL = f"{LBHOME}/config/system/general.json"
SUBS = f"{LBHOME}/config/system/subscriptions.json"
PLUGINDB = f"{LBHOME}/data/system/plugindatabase.json"
STATUS = f"{DATADIR}/status.json"
ENERGY = f"{DATADIR}/energy.json"
POWERSTATS = f"{DATADIR}/powerstats.json"
STATS = f"{DATADIR}/stats.json"
WATCHDOG = f"{DATADIR}/watchdog.json"
CMDDIR = f"{DATADIR}/cmd"
PIDFILE = f"{DATADIR}/daemon.pid"
LOCKFILE = f"{DATADIR}/daemon.lock"
SCRIPT = os.path.abspath(__file__)

# Standard-DPS der Ledvance/Tuya-Steckdosen mit Messung
DPS_DEFAULT = {"dps_switch": 1, "dps_current": 18, "dps_power": 19, "dps_voltage": 20}
# Topics, die ans Gateway gemeldet werden (Gateway v2 kennt keine Wildcards)
# Verbrauchsstatistik je Steckdose: gleitende Zeitraeume (Kuerzel, Sekunden, Bezeichnung)
STAT_WINDOWS = (("h", 3600, "Stunde"), ("d", 86400, "Tag"), ("w", 7 * 86400, "Woche"), ("m", 30 * 86400, "Monat"))
# je Zeitraum: mittlere Leistung (W), Energie im Zeitraum (kWh), Einschaltdauer (%)
STAT_FIELDS = tuple(f"{k}_{w[0]}" for w in STAT_WINDOWS for k in ("avg_power", "energy", "on"))
GW_FIELDS = ("switch", "power", "voltage", "current", "energy", "online", "power_min", "power_max",
             "energy_mode") + STAT_FIELDS
STATE_HOLD_SECS = 20.0  # so lange nach dem Schalten abweichende Zustandstelegramme ignoriert werden
VERSION = "0.4.4"      # wird beim Bauen aus plugin.cfg uebernommen
READY_AFTER_SECS = 10.0  # so lange nach dem Start bleibt das Schalten gesperrt (Dienst noch nicht stabil)
ENERGY_ON_AFTER_SECS = 20.0  # Energiemessung: so lange muss eine ausgeschaltete Dose online sein, bis sie eingeschaltet wird
STALE_FIELDS = GW_FIELDS + ("state", "json")  # alles, was der Dienst selbst publiziert
NO_READY_CMDS = ("reset_energy", "reset_power", "reset_stats")  # Befehle ohne Schalten: auch waehrend der Startsperre erlaubt
LOGLEVEL_CHECK_SECS = 30.0  # so oft wird das Loglevel aus der LoxBerry-Pluginverwaltung neu gelesen
# Offline erst, wenn so viele Abfragen in Folge fehlgeschlagen sind UND die letzte Antwort so lange her ist.
# Die Dosen erlauben nur eine lokale Verbindung; einzelne Abfragen scheitern daher gelegentlich (App/Cloud
# gerade verbunden, Zeitueberschreitung). Ohne Entprellung gaebe das kurze online=0-Impulse.
OFFLINE_AFTER_FAILS = 3
OFFLINE_AFTER_SECS = 60.0  # Standard, einstellbar ("offline_secs" in der Konfiguration, Test: LT_OFFLINE_SECS)
POLL_RETRY_SECS = 1.0      # schlaegt eine Abfrage fehl, wird nach dieser Pause einmal sofort nachgefragt
# Mindestaenderung gegenueber dem zuletzt GESENDETEN Wert, ab der per MQTT neu gesendet wird
# (Energie in kWh: 0,5 Wh). Wechsel von/auf 0 werden immer gesendet (z. B. Ausschalten).
DEADBAND = {"power": 1.0, "energy": 0.0005, "voltage": 0.1, "current": 0.01,
            "avg_power": 0.5, "energy_p": 0.001, "on": 0.5}

# ---- Robustheit (ab 0.3.10)
SOCKET_DEFAULT_TIMEOUT = 20.0  # Sicherheitsnetz: kein Socket-Aufruf ohne Zeitgrenze kann ewig blockieren
TUYA_TIMEOUT = 5               # Zeitgrenze je Netzwerkoperation zur Dose
# Laeuft eine Aktion (Abfrage/Schalten) einer Dose laenger, gilt sie als haengend (Test: LT_HANG_SECS)
HANG_SECS = float(os.environ.get("LT_HANG_SECS") or 90)
# Nach einem Haenger startet sich der Dienst neu (trennt alle Verbindungen), aber hoechstens so oft
# (Test: LT_RESTART_MIN_SECS). Dazwischen wird nur die betroffene Dose mit einem neuen Worker weiterbetrieben.
RESTART_MIN_SECS = float(os.environ.get("LT_RESTART_MIN_SECS") or 600)
# Startsperre endet spaetestens nach dieser Zeit, auch wenn eine Dose noch nie geantwortet hat
# (eine haengende Dose darf das Schalten der anderen nicht dauerhaft sperren). Test: LT_READY_MAX_SECS
READY_MAX_SECS = float(os.environ.get("LT_READY_MAX_SECS") or 45)
MAINLOOP_HANG_SECS = 60.0      # Hauptschleife steht so lange -> Neustart
MAX_PENDING_CMDS = 3           # so viele Schaltbefehle je Dose duerfen warten, weitere werden abgelehnt
CMD_ACK_KEEP = 10              # so viele Befehlsquittungen je Dose stehen in status.json (fuer control.php)
POLL_AFTER_CMD = (2.0, 5.0)    # nach dem Schalten Messwerte noch zweimal nachlesen
HEARTBEAT_SECS = float(os.environ.get("LT_HEARTBEAT_SECS") or 3600)
MQTT_CHECK_SECS = 30.0         # so oft wird geprueft, ob der MQTT-Thread noch lebt

# ------------------------------------------------------------------------ Logging
# LoxBerry-Loglevel (Syslog-Stufen, einstellbar in der Plugin-Verwaltung) -> Python-Loglevel.
# Die Zeilen tragen die LoxBerry-Kennungen <DEBUG>, <INFO>, <OK>, <WARNING>, <ERROR>, <CRITICAL>, <ALERT>, <EMERGE>.
OK = 25
ALERT = 55
EMERGE = 60
logging.addLevelName(OK, "OK")
logging.addLevelName(ALERT, "ALERT")
logging.addLevelName(EMERGE, "EMERGE")
LB_LEVELS = {0: EMERGE, 1: ALERT, 2: logging.CRITICAL, 3: logging.ERROR, 4: logging.WARNING,
             5: OK, 6: logging.INFO, 7: logging.DEBUG}
LB_LEVEL_NAMES = {0: "Notfall", 1: "Alarm", 2: "Kritisch", 3: "Fehler", 4: "Warnung",
                  5: "OK", 6: "Info", 7: "Debug"}
DEFAULT_LOGLEVEL = 6  # wenn die Plugindatenbank nicht lesbar ist

log = logging.getLogger("localtuya")


def lb_loglevel():
    """Loglevel dieses Plugins aus der LoxBerry-Plugindatenbank (0 Notfall ... 7 Debug)."""
    env = os.environ.get("LT_LOGLEVEL")
    if env and env.isdigit():
        return max(0, min(7, int(env)))
    db = read_json(PLUGINDB, {})
    plugins = db.get("plugins") if isinstance(db, dict) else None
    items = plugins.values() if isinstance(plugins, dict) else (plugins if isinstance(plugins, list) else [])
    for p in items:
        if isinstance(p, dict) and PLUGIN in (p.get("folder"), p.get("name")):
            try:
                return max(0, min(7, int(p.get("loglevel"))))
            except (TypeError, ValueError):
                break
    return DEFAULT_LOGLEVEL


def apply_loglevel(level):
    log.setLevel(LB_LEVELS.get(level, logging.INFO))


def setup_logging(to_file=True):
    fmt = logging.Formatter("%(asctime)s <%(levelname)s> %(message)s", "%Y-%m-%d %H:%M:%S")
    apply_loglevel(lb_loglevel())
    if to_file:
        try:
            os.makedirs(LOGDIR, exist_ok=True)
            h = logging.handlers.RotatingFileHandler(
                f"{LOGDIR}/localtuya.log", maxBytes=1000000, backupCount=3)
            h.setFormatter(fmt)
            log.addHandler(h)
            return
        except OSError:
            pass
    h = logging.StreamHandler()
    h.setFormatter(fmt)
    log.addHandler(h)


def thread_dump(only=None):
    """Stacktraces aller (oder eines) Threads als Text - fuer Haenger-Diagnose im Log."""
    names = {t.ident: t.name for t in threading.enumerate()}
    out = []
    for tid, frame in sys._current_frames().items():
        if only is not None and tid != only:
            continue
        out.append(f"--- Thread {names.get(tid, '?')} ({tid})")
        out.extend(line.rstrip() for line in traceback.format_stack(frame))
    return "\n".join(out)


def setup_diagnostics():
    """Fatale Fehler und SIGUSR1 (Thread-Uebersicht) nach threads.log; unbehandelte Thread-Fehler ins Log."""
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        f = open(f"{LOGDIR}/threads.log", "a")
        faulthandler.enable(file=f)
        setup_diagnostics.file = f  # offen halten (SIGUSR1 wird in main() registriert)
    except (OSError, AttributeError, ValueError, RuntimeError):
        pass

    def hook(args):
        log.error("Unbehandelter Fehler in Thread %s: %s\n%s", args.thread.name if args.thread else "?",
                  args.exc_value, "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                                                     args.exc_traceback)).rstrip())
    threading.excepthook = hook


# ----------------------------------------------------------------- Konfiguration
def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def load_cfg():
    cfg = read_json(CFG, {})
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("mqtt", {})
    cfg.setdefault("devices", [])
    cfg.setdefault("poll_interval", 10)
    cfg["mqtt"].setdefault("basetopic", "localtuya")
    if not str(cfg["mqtt"]["basetopic"]).strip("/"):
        cfg["mqtt"]["basetopic"] = "localtuya"
    return cfg


def energy_mode(d):
    """Modus Energiemessung: Ausschalten gesperrt, ausgeschaltete Dose wird wieder eingeschaltet."""
    v = d.get("energy_mode")
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on", "ja")


def base_topic(cfg):
    return str(cfg["mqtt"]["basetopic"]).strip("/")


def broker_params(cfg):
    """Eigener Broker aus der Plugin-Konfig, sonst der Broker von LoxBerry (general.json)."""
    m = cfg["mqtt"]
    p = {"host": (m.get("host") or "").strip(), "port": int(m.get("port") or 1883),
         "user": m.get("user") or "", "pass": m.get("pass") or "",
         "tls": False, "cafile": None, "verify": False, "source": "Plugin"}
    if p["host"]:
        return p
    mq = read_json(GENERAL, {}).get("Mqtt", {})
    p["source"] = "LoxBerry"
    p["host"] = mq.get("Brokerhost") or "localhost"
    p["port"] = int(mq.get("Brokerport") or 1883)
    p["user"] = mq.get("Brokeruser") or ""
    p["pass"] = mq.get("Brokerpass") or ""
    local = str(mq.get("Uselocalbroker", "1")).lower() in ("1", "true", "yes")
    if not local and str(mq.get("TlsExternalEnabled", "false")).lower() in ("1", "true", "yes"):
        p["tls"] = True
        p["cafile"] = f"{LBHOME}/config/system/mqtt_external_ca.crt"
        p["verify"] = str(mq.get("TlsExternalValidatecert", "false")).lower() in ("1", "true", "yes")
    return p


# ------------------------------------------------------------ Gateway-Anmeldung
def gateway_topics(cfg):
    """Nur die in den Einstellungen angehakten Werte (Standard: keine) gehen ans Gateway."""
    base = base_topic(cfg)
    chosen = [f for f in GW_FIELDS if f in (cfg.get("gw_fields") or [])]
    return [f"{base}/{d['name']}/{f}" for d in cfg["devices"] if d.get("name") for f in chosen]


def _gw_version():
    try:
        return int(read_json(GENERAL, {}).get("Mqtt", {}).get("Gatewayversion", 1))
    except (TypeError, ValueError):
        return 1


REGISTERED = f"{DATADIR}/registered.json"


def _own_pattern(cfg):
    """Erkennt Topics dieses Plugins (aktuelles und fruehere Basistopics)."""
    bases = {base_topic(cfg)} | set(read_json(REGISTERED, {}).get("bases", []))
    # Gruppen: 1 = Basistopic, 2 = Steckdose, 3 = Wert (auch state/json/cmd, falls selbst abonniert)
    return re.compile(r"^(%s)/([^/]+)/(%s)$" % ("|".join(re.escape(b) for b in sorted(bases)),
                                                "|".join(STALE_FIELDS + ("cmd",))))


def _is_stale(own, cfg, wanted, sub_id):
    """True, wenn ein Gateway-Eintrag zu diesem Plugin gehoert, aber nicht mehr gebraucht wird:
    Steckdose nicht mehr konfiguriert (jeder Wert), altes Basistopic oder abgewaehlter Wert."""
    m = own.match(str(sub_id))
    if not m:
        return False
    names = {d["name"] for d in cfg["devices"] if d.get("name")}
    if m.group(1) != base_topic(cfg) or m.group(2) not in names:
        return True
    return m.group(3) in GW_FIELDS and sub_id not in wanted


def register_gateway(cfg):
    """Meldet die Topics beim MQTT Gateway an und raeumt veraltete Eintraege dieses Plugins ab
    (umbenannte/geloeschte Steckdosen, andere Gross-/Kleinschreibung, geaendertes Basistopic).
    v2 liest nur config/system/subscriptions.json (exakte Topics, keine Wildcards),
    v1 liest <plugin-config>/mqtt_subscriptions.cfg (eine Zeile pro Topic)."""
    topics = gateway_topics(cfg)
    wanted = set(topics)
    own = _own_pattern(cfg)
    version = _gw_version()
    res = {"version": version, "topics": len(topics), "added": 0, "removed": 0, "error": ""}
    try:
        os.makedirs(CFGDIR, exist_ok=True)
        with open(f"{CFGDIR}/mqtt_subscriptions.cfg", "w", encoding="utf-8") as f:
            f.write("".join(t + "\n" for t in topics))
    except OSError as e:
        res["error"] = f"mqtt_subscriptions.cfg: {e}"
    if version >= 2:
        try:
            with open(SUBS, "a+", encoding="utf-8") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                f.seek(0)
                try:
                    data = json.loads(f.read() or "{}")
                except ValueError:
                    raise RuntimeError("subscriptions.json ist kein gueltiges JSON")
                subs = data.setdefault("Subscriptions", [])
                keep = [s for s in subs if not _is_stale(own, cfg, wanted, s.get("Id", ""))]
                res["removed"] = len(subs) - len(keep)
                subs[:] = keep
                have = {s.get("Id") for s in subs}
                for t in topics:
                    if t not in have:
                        subs.append({"Id": t, "Toms": [], "Noncached": False,
                                     "resetaftersend": False, "Jsonexpand": False, "Json": []})
                        res["added"] += 1
                if res["added"] or res["removed"]:
                    f.seek(0)
                    f.truncate()
                    f.write(json.dumps(data, indent=4, ensure_ascii=False))
                    f.flush()
                fcntl.flock(f, fcntl.LOCK_UN)
        except Exception as e:  # noqa: BLE001
            res["error"] = f"subscriptions.json: {e}"
    try:
        bases = sorted({base_topic(cfg)} | set(read_json(REGISTERED, {}).get("bases", [])))
        write_json_atomic(REGISTERED, {"bases": bases})
    except OSError:
        pass
    if res["error"]:
        log.error("Gateway-Anmeldung: %s", res["error"])
    else:
        log.log(OK, "Gateway v%s: %d Topics, %d neu angemeldet, %d veraltete entfernt",
                version, len(topics), res["added"], res["removed"])
    return res


def unregister_gateway(cfg):
    topics = set(gateway_topics(cfg))
    own = _own_pattern(cfg)
    try:
        os.remove(f"{CFGDIR}/mqtt_subscriptions.cfg")
    except OSError:
        pass
    if _gw_version() >= 2 and os.path.exists(SUBS):
        with open(SUBS, "r+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            data = json.loads(f.read() or "{}")
            subs = data.get("Subscriptions", [])
            data["Subscriptions"] = [s for s in subs
                                     if s.get("Id") not in topics and not own.match(str(s.get("Id", "")))]
            f.seek(0)
            f.truncate()
            f.write(json.dumps(data, indent=4, ensure_ascii=False))
            fcntl.flock(f, fcntl.LOCK_UN)


# --------------------------------------------------------------------- Tuya-Zugriff
def make_device(d):
    import tinytuya
    dev = tinytuya.OutletDevice(
        dev_id=d["id"],
        address=d.get("ip") or "Auto",
        local_key=d["key"],
        version=float(d.get("version") or 3.3),
    )
    dev.set_socketPersistent(False)
    dev.set_socketTimeout(TUYA_TIMEOUT)
    dev.set_socketRetryLimit(2)
    return dev


def close_device(dev):
    try:
        dev.close()
    except Exception:  # noqa: BLE001
        pass


def dps_index(d, key):
    return str(d.get(key) or DPS_DEFAULT[key])


def parse_status(d, dps):
    """Standard Ledvance: DPS1 Schalter, 18 Strom (mA), 19 Leistung (W*10), 20 Spannung (V*10)."""
    out = {"dps": dps}
    sw = dps_index(d, "dps_switch")
    if sw in dps:
        out["state"] = "ON" if dps[sw] else "OFF"
    for key, field, scale in (("dps_power", "power", 10.0),
                              ("dps_voltage", "voltage", 10.0),
                              ("dps_current", "current", 1000.0)):
        idx = dps_index(d, key)
        if idx in dps and isinstance(dps[idx], (int, float)) and not isinstance(dps[idx], bool):
            out[field] = round(dps[idx] / scale, 3)
    return out


def get_status(d):
    dev = make_device(d)
    try:
        res = dev.status()
    finally:
        close_device(dev)  # Socket sicher schliessen (auch nach Fehlern) - keine offenen Verbindungen
    if not isinstance(res, dict) or "dps" not in res:
        raise RuntimeError((res or {}).get("Error", "keine Antwort") if isinstance(res, dict) else "keine Antwort")
    return parse_status(d, res["dps"])


def switch_device(d, cmd, on_result=None):
    """Schaltet ueber EINE Verbindung und meldet die Antwort der Dose sofort weiter.
    on_result(dps, final) wird zweimal gerufen: gleich nach der Bestaetigung des Schaltbefehls
    (final=False) und nach dem Nachlesen des Zustands ueber dieselbe Verbindung (final=True)."""
    dev = make_device(d)
    dev.set_socketPersistent(True)  # Verbindung fuer Schalten und Nachlesen wiederverwenden
    sw = int(dps_index(d, "dps_switch"))
    try:
        if cmd == "toggle":
            cur = dev.status()
            if not isinstance(cur, dict) or "dps" not in cur:
                raise RuntimeError(cur.get("Error", "keine Antwort") if isinstance(cur, dict) else "keine Antwort")
            value = not bool(cur["dps"].get(str(sw)))
        else:
            value = cmd == "on"
        res = dev.set_value(sw, value)
        if isinstance(res, dict) and res.get("Error"):
            raise RuntimeError(res["Error"])
        dps = {}
        if isinstance(res, dict) and isinstance(res.get("dps"), dict):
            dps.update(res["dps"])  # falls die Dose den neuen Zustand gleich mitliefert
        dps[str(sw)] = value
        if on_result:
            on_result(dps, False)
        try:
            dev.set_socketTimeout(2)
            st = dev.status()
            if isinstance(st, dict) and isinstance(st.get("dps"), dict):
                full = dict(st["dps"])
                full[str(sw)] = value  # die Dose meldet direkt nach dem Schalten teils noch den alten Wert
                if on_result:
                    on_result(full, True)
        except Exception:  # noqa: BLE001 - Schaltbefehl war bereits bestaetigt
            pass
        return value
    finally:
        close_device(dev)


def set_state(d, cmd):
    return switch_device(d, cmd)


def norm_cmd(raw):
    raw = (raw or "").strip().lower()
    return {"1": "on", "true": "on", "on": "on", "0": "off", "false": "off", "off": "off",
            "toggle": "toggle", "reset_energy": "reset_energy", "reset_power": "reset_power",
            "reset_stats": "reset_stats"}.get(raw)


def update_power_stats(stats, power, now):
    """Fuehrt Min/Max der Leistung nach. stats: {"min", "max", "since", "min_at", "max_at"}.
    Gibt True zurueck, wenn sich Min oder Max geaendert hat."""
    changed = False
    if "min" not in stats or power < stats["min"]:
        stats["min"], stats["min_at"] = power, now
        changed = True
    if "max" not in stats or power > stats["max"]:
        stats["max"], stats["max_at"] = power, now
        changed = True
    stats.setdefault("since", now)
    return changed


# ------------------------------------------------------------- Verbrauchsstatistik
# Je Steckdose zwei Ringpuffer: Minuten (fuer die letzte Stunde) und Stunden (fuer 24 h, 7 und 30 Tage).
# Ein Eintrag: [Energie Wh, Sekunden eingeschaltet, Sekunden beobachtet]. Nur beobachtete Zeit zaehlt:
# ist eine Dose offline, verfaelscht das weder die mittlere Leistung noch die Einschaltdauer.
STAT_MAX_SECS = STAT_WINDOWS[-1][1] + 3600


def stats_new(now):
    return {"min": {}, "hour": {}, "since": now}


def stats_add(st, now, wh, on_secs, obs_secs):
    """Verbuchte Zeitspanne (endet bei `now`) in den Minuten- und Stundenpuffer eintragen."""
    for key, size in (("min", 60), ("hour", 3600)):
        b = st[key].setdefault(int(now // size) * size, [0.0, 0.0, 0.0])
        b[0] += wh
        b[1] += on_secs
        b[2] += obs_secs
    st.setdefault("since", now)


def stats_prune(st, now):
    st["min"] = {t: v for t, v in st["min"].items() if t > now - 3600 - 60}
    st["hour"] = {t: v for t, v in st["hour"].items() if t > now - STAT_MAX_SECS}


def stats_summary(st, now):
    """Je Zeitraum: mittlere Leistung (W), Energie (kWh), Einschaltdauer (%), beobachtete Zeit (s).
    Die Stunde kommt aus den Minutenwerten, alles andere aus den Stundenwerten (die laufende Stunde zaehlt mit)."""
    out = {}
    for k, secs, _label in STAT_WINDOWS:
        if k == "h":
            items = [v for t, v in st.get("min", {}).items() if t > now - secs]
        else:
            items = [v for t, v in st.get("hour", {}).items() if t > now - secs]
        wh = sum(v[0] for v in items)
        on = sum(v[1] for v in items)
        obs = sum(v[2] for v in items)
        if obs <= 0:
            out[k] = {"avg_power": None, "energy": None, "on": None, "secs": 0}
        else:
            out[k] = {"avg_power": round(wh * 3600.0 / obs, 1), "energy": round(wh / 1000.0, 3),
                      "on": round(min(100.0, on * 100.0 / obs), 1), "secs": int(obs)}
    return out


def stats_load(raw, now):
    """stats.json -> interne Form (Zeitstempel als int)."""
    st = stats_new(now)
    if not isinstance(raw, dict):
        return st
    for key in ("min", "hour"):
        for row in raw.get(key) or []:
            try:
                t, wh, on, obs = int(row[0]), float(row[1]), float(row[2]), float(row[3])
            except (TypeError, ValueError, IndexError):
                continue
            st[key][t] = [wh, on, obs]
    try:
        st["since"] = float(raw.get("since") or now)
    except (TypeError, ValueError):
        pass
    stats_prune(st, now)
    return st


def stats_dump(st):
    return {"since": st.get("since"),
            "min": [[t] + [round(x, 4) for x in v] for t, v in sorted(st["min"].items())],
            "hour": [[t] + [round(x, 4) for x in v] for t, v in sorted(st["hour"].items())]}


def within_deadband(old, new, band):
    """True, wenn `new` sich gegenueber dem zuletzt gesendeten `old` um weniger als `band` unterscheidet
    (dann wird nicht gesendet). Wechsel von/auf 0 und nicht-numerische Werte zaehlen immer als Aenderung."""
    if not band or old in (None, ""):
        return False
    try:
        o, n = float(old), float(new)
    except (TypeError, ValueError):
        return False
    if o == 0 or n == 0:
        return o == n
    return abs(n - o) < band - 1e-9


def offline_secs(cfg):
    """Sekunden ohne Antwort, bis eine Dose als offline gemeldet wird (mindestens 10)."""
    env = os.environ.get("LT_OFFLINE_SECS")
    try:
        return float(env) if env else max(10.0, float(cfg.get("offline_secs") or OFFLINE_AFTER_SECS))
    except (TypeError, ValueError):
        return OFFLINE_AFTER_SECS


def offline_due(fails, was_online, last_seen, now, secs=OFFLINE_AFTER_SECS):
    """True, wenn eine Dose nach `fails` fehlgeschlagenen Abfragen in Folge als offline gilt.
    War sie online, muss zusaetzlich ihre letzte Antwort `secs` Sekunden zurueckliegen."""
    if fails < OFFLINE_AFTER_FAILS:
        return False
    return not was_online or now - (last_seen or 0) >= secs


def safe_callback(fn):
    """Fehler in MQTT-Callbacks abfangen: eine Ausnahme wuerde sonst den MQTT-Thread beenden
    (danach kaemen keine Befehle mehr an, waehrend die Oberflaeche weiter 'verbunden' zeigt)."""
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception:  # noqa: BLE001
            log.exception("Fehler im MQTT-Callback %s", fn.__name__)
    wrapper.__name__ = fn.__name__
    return wrapper


# --------------------------------------------------------------- Worker je Dose
class DeviceWorker:
    """Eigener Thread je Steckdose: Abfragen und Schaltbefehle einer Dose laufen nacheinander und
    koennen die anderen Dosen nie blockieren. Haengt eine Aktion, erkennt der Watchdog das an `current`."""

    def __init__(self, dm, name):
        self.dm, self.name = dm, name
        self.cv = threading.Condition()
        self.cmds = collections.deque()  # (cmd, cid)
        self.want_poll = False
        self.poll_at = []                # geplante Nachabfragen (Zeitpunkte)
        self.current = None              # (Beschreibung, Startzeit) der laufenden Aktion
        self.abandoned = False
        self.thread = threading.Thread(target=self._loop, name=f"dose-{name}", daemon=True)
        self.thread.start()

    def request_poll(self, delay=0.0):
        with self.cv:
            if delay > 0:
                self.poll_at.append(time.time() + delay)
            else:
                self.want_poll = True
            self.cv.notify()

    def put_cmd(self, cmd, cid):
        """False, wenn schon zu viele Befehle warten (Dose haengt oder Befehle kommen zu schnell)."""
        with self.cv:
            if len(self.cmds) >= MAX_PENDING_CMDS:
                return False
            self.cmds.append((cmd, cid))
            self.cv.notify()
            return True

    def pending_cmds(self):
        with self.cv:
            return len(self.cmds) + (1 if self.current and self.current[0] != "Abfrage" else 0)

    def drain(self):
        """Wartende Befehle herausnehmen (beim Aufgeben eines haengenden Workers)."""
        with self.cv:
            out = list(self.cmds)
            self.cmds.clear()
            return out

    def _next(self):
        with self.cv:
            while not self.abandoned and self.dm.running:
                now = time.time()
                if self.cmds:
                    return ("cmd",) + self.cmds.popleft()
                due = [t for t in self.poll_at if t <= now]
                if self.want_poll or due:
                    self.want_poll = False
                    self.poll_at = [t for t in self.poll_at if t > now]
                    return ("poll",)
                wait = min([t - now for t in self.poll_at] + [1.0])
                self.cv.wait(max(0.05, wait))
            return None

    def _loop(self):
        while True:
            job = self._next()
            if job is None:
                return
            self.current = ("Abfrage" if job[0] == "poll" else f"Befehl {job[1]}", time.time())
            try:
                if job[0] == "poll":
                    self.dm.poll(self.name, self)
                else:
                    self.dm.run_cmd(self.name, job[1], job[2], self)
            except Exception:  # noqa: BLE001
                log.exception("%s: Fehler bei %s", self.name, self.current[0])
            finally:
                if self.abandoned:
                    log.warning("%s: aufgegebene Aktion %s nach %.0f s doch beendet", self.name,
                                self.current[0], time.time() - self.current[1])
                    return
                self.current = None


# ------------------------------------------------------------------------ Daemon
class Daemon:
    def __init__(self):
        self.cfg = load_cfg()
        self.base = base_topic(self.cfg)
        self.interval = max(2, int(self.cfg.get("poll_interval") or 10))
        self.order = []
        self.devs = {}
        for d in self.cfg["devices"]:
            n = d.get("name")
            if n and d.get("id") and d.get("key") and n not in self.devs:
                self.devs[n] = d
                self.order.append(n)
        self.slock = threading.Lock()
        self.state = {n: {"online": False, "error": "wartet auf erste Abfrage",
                          "energy_mode": energy_mode(self.devs[n])} for n in self.devs}
        self.last_ok = {}
        self.fails = {n: 0 for n in self.devs}  # fehlgeschlagene Abfragen in Folge
        self.offline_secs = offline_secs(self.cfg)
        self.sent = {}       # Topic -> zuletzt gesendeter Wert: nur Aenderungen werden publiziert
        self.plock = threading.Lock()
        self.known = set()   # Dosen mit feststehendem Zustand (online oder sicher offline): erst dann wird publiziert
        self.energy = {n: float(v) for n, v in read_json(ENERGY, {}).items() if n in self.devs}
        # Leistung Min/Max je Steckdose (bleibt ueber Neustarts erhalten, Reset per Befehl reset_power)
        ps = read_json(POWERSTATS, {})
        self.pstats = {n: dict(ps[n]) if isinstance(ps.get(n), dict) else {} for n in self.devs}
        self.pstats_dirty = False
        # Verbrauchsstatistik je Steckdose (bleibt ueber Neustarts und Updates erhalten, Reset per reset_stats)
        raw = read_json(STATS, {})
        t0 = time.time()
        self.ustats = {n: stats_load(raw.get(n) if isinstance(raw, dict) else None, t0) for n in self.devs}
        self.workers = {}
        self.running = True
        self.client = None
        self.mqtt_info = {"connected": False, "error": "", "host": "", "port": 0, "source": ""}
        self.mqtt_check_at = time.time()
        self.gateway = {}
        self.cfg_mtime = self._mtime()
        self.bases = sorted({self.base} | set(read_json(REGISTERED, {}).get("bases", [])))
        self.stale_at = 0.0
        self.dirty = False
        self.status_at = 0.0
        self.expect = {}     # Name -> (erwarteter Schaltzustand, gueltig bis)
        self.cmd_done = {}   # Name -> Zeitpunkt, an dem der letzte Schaltbefehl fertig war
        self.started = time.time()
        self.cmd_gen = {}    # Name -> Zaehler der angenommenen Schaltbefehle (macht laufende Abfragen ungueltig)
        self.auto_on_at = {}  # Name -> letzter Einschaltversuch durch die Energiemessung
        self.loglevel = lb_loglevel()
        self.loglevel_at = time.time()
        self.main_at = time.time()  # Lebenszeichen der Hauptschleife (fuer den Watchdog-Thread)
        self.dump_req = False
        self.heartbeat_at = time.time()
        self.stats = {"polls": 0, "poll_fails": 0, "cmds": 0, "cmd_fails": 0, "rejected": 0}
        self.watchdog = read_json(WATCHDOG, {})
        if not isinstance(self.watchdog, dict):
            self.watchdog = {}
        self.restarting = False

    @staticmethod
    def _mtime():
        try:
            return os.stat(CFG).st_mtime
        except OSError:
            return 0

    def emode(self, name):
        return energy_mode(self.devs[name])

    def is_ready(self):
        """Dienst ist stabil: seit READY_AFTER_SECS gestartet und jede Steckdose mindestens einmal abgefragt
        (spaetestens nach READY_MAX_SECS, damit eine haengende Dose die anderen nicht sperrt)."""
        up = time.time() - self.started
        if up < READY_AFTER_SECS:
            return False
        if up >= READY_MAX_SECS:
            return True
        with self.slock:
            return all(self.state[n].get("updated") for n in self.devs)

    # ---- Befehlsquittungen (control.php wartet auf die Kennung)
    def ack(self, name, cid, error="", blocked=False):
        """Quittung fuer einen Befehl. Liegt in status.json, bis CMD_ACK_KEEP neuere da sind, damit
        control.php sie sicher findet (auch wenn kurz danach schon der naechste Befehl laeuft)."""
        if cid is None or name not in self.state:
            return
        with self.slock:
            s = self.state[name]
            acks = s.setdefault("cmd_ack", {})
            acks[cid] = {"error": error, "blocked": bool(blocked), "t": round(time.time(), 1)}
            while len(acks) > CMD_ACK_KEEP:
                acks.pop(next(iter(acks)))
            s["cmd_id"] = cid
            s["blocked_id"] = cid if blocked else None
            s["updated"] = time.time()
        self.dirty = True

    def reject_cmd(self, name, cmd, cid, reason):
        log.warning("%s: Befehl %s verworfen - %s", name, cmd, reason)
        self.stats["rejected"] += 1
        if name in self.state:
            self.ack(name, cid, reason)

    def split_topic(self, topic):
        """(Basistopic, Steckdose, Wert), wenn das Topic zu diesem Plugin gehoert."""
        for b in self.bases:
            if topic.startswith(b + "/"):
                rest = topic[len(b) + 1:].split("/")
                if len(rest) == 2 and rest[0] and rest[1]:
                    return b, rest[0], rest[1]
        return None

    def _finder_reset_bg(self):
        try:
            reset_finder()
        except Exception:  # noqa: BLE001
            log.exception("Finder-Reset fehlgeschlagen")

    # ---- MQTT
    def setup_mqtt(self):
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self.mqtt_info["error"] = "Python-Modul paho-mqtt fehlt (apt install python3-paho-mqtt)"
            log.error(self.mqtt_info["error"])
            return
        p = broker_params(self.cfg)
        self.mqtt_info.update(host=p["host"], port=p["port"], source=p["source"])
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        except AttributeError:  # paho < 2
            client = mqtt.Client()
        if hasattr(client, "suppress_exceptions"):
            client.suppress_exceptions = True  # Fehler in Callbacks beenden den MQTT-Thread nicht
        if p["user"] and p["pass"]:
            client.username_pw_set(p["user"], p["pass"])
        if p["tls"]:
            client.tls_set(ca_certs=p["cafile"])
            client.tls_insecure_set(not p["verify"])

        @safe_callback
        def on_connect(c, userdata, *args):
            rc = args[1] if len(args) > 1 else 0
            failed = rc.is_failure if hasattr(rc, "is_failure") else rc != 0
            if failed:
                self.mqtt_info.update(connected=False, error=f"Verbindung abgelehnt ({rc})")
                log.error("MQTT abgelehnt: %s", rc)
                return
            self.mqtt_info.update(connected=True, error="")
            log.log(OK, "MQTT verbunden mit %s:%s (%s)", p["host"], p["port"], p["source"])
            for b in self.bases:  # Befehle + alte retained Topics (auch frueherer Basistopics) aufraeumen
                c.subscribe(f"{b}/+/+")
            with self.plock:
                self.sent.clear()  # nach (Wieder-)Verbindung alles einmal neu senden
            for n in self.devs:
                self.publish_device(n)

        @safe_callback
        def on_disconnect(c, userdata, *args):
            if self.mqtt_info["connected"]:
                log.warning("MQTT getrennt")
            self.mqtt_info["connected"] = False

        @safe_callback
        def on_connect_fail(c, userdata):
            self.mqtt_info["error"] = f"Broker {p['host']}:{p['port']} nicht erreichbar"
            log.debug("MQTT: %s", self.mqtt_info["error"])

        @safe_callback
        def on_message(c, userdata, msg):
            sp = self.split_topic(msg.topic)
            if not sp:
                return
            b, name, field = sp
            if field == "cmd":
                if msg.retain:
                    # Gespeicherte (retained) Befehle nie ausfuehren, sonst wuerde jeder Neustart schalten
                    log.warning("Retained Befehl ignoriert: %s", msg.topic)
                    return
                raw = msg.payload.decode(errors="ignore")
                cmd = norm_cmd(raw)
                log.debug("MQTT-Befehl %s: %r", msg.topic, raw)
                if cmd and b == self.base:
                    self.dispatch(name, cmd, None)
                elif not cmd:
                    log.warning("Unbekannter MQTT-Befehl %r fuer %s", raw, name)
            elif (msg.retain and msg.payload and field in STALE_FIELDS
                  and (b != self.base or name not in self.devs)):
                # retained Reste einer umbenannten/geloeschten Steckdose oder eines alten Basistopics
                c.publish(msg.topic, b"", retain=True)
                self.stale_at = time.time()
                log.info("Altes retained Topic entfernt: %s", msg.topic)

        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        try:
            client.on_connect_fail = on_connect_fail
        except Exception:  # noqa: BLE001
            pass
        client.reconnect_delay_set(1, 30)
        self.mqtt_info["error"] = "verbinde ..."
        client.connect_async(p["host"], p["port"], 60)
        client.loop_start()
        self.client = client

    def check_mqtt(self, now):
        """Lebt der MQTT-Netzwerkthread noch? Wenn nicht: Client neu aufbauen."""
        if now - self.mqtt_check_at < MQTT_CHECK_SECS or self.client is None:
            return
        self.mqtt_check_at = now
        th = getattr(self.client, "_thread", None)
        if isinstance(th, threading.Thread) and not th.is_alive():
            log.error("MQTT-Thread ist beendet - MQTT wird neu verbunden")
            old, self.client = self.client, None
            self.mqtt_info.update(connected=False, error="neu verbinden ...")
            try:
                old.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.setup_mqtt()

    def pub(self, topic, value, band=0.0):
        """Sendet retained, aber nur wenn sich der Wert geaendert hat (bei `band` um mindestens diesen Betrag).
        Der MQTT Gateway leitet sonst (bei \"Noncached\") jede Wiederholung an den Miniserver weiter.
        Gibt True zurueck, wenn gesendet wurde."""
        client = self.client
        if client is None or not self.mqtt_info["connected"]:
            return False
        v = str(value)
        with self.plock:
            old = self.sent.get(topic)
            if old == v or within_deadband(old, value, band):
                return False
            self.sent[topic] = v
        try:
            client.publish(topic, value, retain=True)
        except Exception as e:  # noqa: BLE001
            with self.plock:
                self.sent.pop(topic, None)
            log.warning("publish %s: %s", topic, e)
            return False
        return True

    def publish_device(self, name):
        if name not in self.known:
            # Noch kein Ergebnis (z. B. direkt nach dem Start): nichts senden, sonst kaeme online=0,
            # obwohl die Dose erreichbar ist. Die retained Werte des letzten Laufs bleiben bis dahin stehen.
            return
        with self.slock:  # Momentaufnahme: andere Threads aendern den Zustand gleichzeitig
            s = dict(self.state[name])
            ps = dict(self.pstats.get(name) or {})
            energy = self.energy.get(name)
            us = stats_summary(self.ustats[name], time.time()) if name in self.ustats else {}
        b = f"{self.base}/{name}"
        sent = [self.pub(f"{b}/online", "1" if s.get("online") else "0")]
        if s.get("state"):
            sent.append(self.pub(f"{b}/state", s["state"]))
            sent.append(self.pub(f"{b}/switch", "1" if s["state"] == "ON" else "0"))
        for k in ("power", "voltage", "current"):
            if k in s:
                sent.append(self.pub(f"{b}/{k}", s[k], DEADBAND.get(k, 0.0)))
        if energy is not None:
            sent.append(self.pub(f"{b}/energy", round(energy, 4), DEADBAND["energy"]))
        for k in ("min", "max"):
            # nach einem Reset (noch kein Messwert) das alte retained Topic leeren
            sent.append(self.pub(f"{b}/power_{k}", ps[k] if k in ps else ""))
        sent.append(self.pub(f"{b}/energy_mode", "1" if s.get("energy_mode") else "0"))
        for k, v in us.items():
            # Statistik: noch keine beobachtete Zeit -> nichts senden
            for field, band in (("avg_power", DEADBAND["avg_power"]), ("energy", DEADBAND["energy_p"]),
                                ("on", DEADBAND["on"])):
                if v.get(field) is not None:
                    self.pub(f"{b}/{field}_{k}", v[field], band)
        s["stats"] = us
        # JSON (mit Zeitstempeln) nur, wenn sich auch ein Einzelwert geaendert hat
        if any(sent) or f"{b}/json" not in self.sent:
            with self.plock:
                self.sent.pop(f"{b}/json", None)
            self.pub(f"{b}/json", json.dumps(self._json_state(s, ps)))

    @staticmethod
    def _json_state(s, ps):
        out = {k: v for k, v in s.items() if k not in ("dps", "cmd_ack", "blocked_id")}
        if "stats" in out:  # kompakt: je Zeitraum nur die drei Kennzahlen
            out["stats"] = {k: {f: v.get(f) for f in ("avg_power", "energy", "on")} for k, v in out["stats"].items()}
        if "min" in ps:
            out["power_min"], out["power_max"] = ps["min"], ps["max"]
        return out

    # ---- Geraete
    def poll(self, name, worker=None):
        d = self.devs[name]
        gen = self.cmd_gen.get(name, 0)
        t_req = time.time()
        st, err = None, ""
        for attempt in range(2):
            try:
                st, err = get_status(d), ""
                break
            except Exception as e:  # noqa: BLE001
                err = str(e) or e.__class__.__name__
                if attempt == 0 and self.running and gen == self.cmd_gen.get(name, 0):
                    log.debug("%s: Abfrage ohne Antwort (%s) - frage gleich noch einmal", name, err)
                    time.sleep(POLL_RETRY_SECS)
        if worker is not None and worker.abandoned:
            return  # Watchdog hat diese Aktion aufgegeben: Ergebnis ist veraltet
        if gen != self.cmd_gen.get(name, 0) or t_req < self.cmd_done.get(name, 0.0):
            # Diese Abfrage lief VOR einem inzwischen ausgefuehrten Schaltbefehl: Antwort ist veraltet
            log.debug("%s: veraltete Abfrage verworfen", name)
            return
        self.stats["polls"] += 1
        if st is not None:
            log.debug("%s: DPS %s", name, json.dumps(st["dps"], sort_keys=True))
        else:
            self.stats["poll_fails"] += 1
        self._apply(name, st, err)

    def _apply_dps(self, name, dps, final):
        """Uebernimmt (Teil-)Datenpunkte aus der Antwort auf einen Schaltbefehl sofort."""
        d = self.devs[name]
        with self.slock:
            merged = dict(self.state[name].get("dps") or {})
        merged.update({str(k): v for k, v in dps.items()})
        sw = dps_index(d, "dps_switch")
        if not final and sw in dps:
            # Bestaetigten Schaltzustand 20 s festhalten: abweichende Zustandstelegramme werden ignoriert
            self.expect[name] = (bool(dps[sw]), time.time() + STATE_HOLD_SECS)
        if not final and dps.get(sw) is False:
            # Aus: Leistung/Strom sofort auf 0, statt bis zur naechsten Messung den alten Wert zu zeigen
            for key in ("dps_power", "dps_current"):
                idx = dps_index(d, key)
                if idx in merged:
                    merged[idx] = 0
        # Aus der Schaltantwort stammt kein neuer Messwert (nur der alte oder 0): nicht in Min/Max uebernehmen
        self._apply(name, parse_status(d, merged), "", measured=False)

    def _apply(self, name, st, err, measured=True):
        now = time.time()
        exp = self.expect.get(name)
        if st is not None and exp and now < exp[1]:
            sw = dps_index(self.devs[name], "dps_switch")
            cur = st["dps"].get(sw)
            if cur is not None and bool(cur) != exp[0]:
                # Zustandstelegramm passt nicht zum bestaetigten Schaltzustand (Dose meldet nach dem Schalten
                # noch lange den alten Zustand): komplett verwerfen, auch Leistung/Strom daraus.
                log.debug("%s: Zustandstelegramm %s verworfen (erwartet %s)", name, cur, exp[0])
                with self.slock:
                    s = self.state[name]
                    if not s.get("online"):
                        s["online_since"] = now
                    s.update(online=True, error="", last_seen=now, updated=now)
                    s.pop("poll_error", None)
                    self.fails[name] = 0
                    self.known.add(name)
                self.dirty = True
                return
        with self.slock:
            s = self.state[name]
            was_online, old_err = s.get("online"), s.get("error")
            transient = False
            if st is not None:
                self.fails[name] = 0
                self.known.add(name)
                s.pop("poll_error", None)
                prev = self.last_ok.get(name)
                if "power" in st:
                    # Energie (kWh) selbst aus der Leistung aufsummieren
                    e = self.energy.get(name, 0.0)
                    if prev and 0 < now - prev <= max(60, self.interval * 4):
                        dt = now - prev
                        e += st["power"] * dt / 3.6e6
                        on = dt if st.get("state", "ON") == "ON" else 0.0
                        stats_add(self.ustats.setdefault(name, stats_new(now)), now, st["power"] * dt / 3600.0, on, dt)
                    self.energy[name] = e
                    # Min/Max nur aus echten Messungen bei eingeschalteter Dose (aus = immer 0 W)
                    if measured and st.get("state", "ON") == "ON":
                        if update_power_stats(self.pstats.setdefault(name, {}), st["power"], now):
                            self.pstats_dirty = True
                self.last_ok[name] = now
                for k in ("state", "power", "voltage", "current"):
                    if k in st:
                        s[k] = st[k]
                    else:
                        s.pop(k, None)
                if not was_online:
                    s["online_since"] = now
                    s.pop("offline_since", None)
                s.update(online=True, error="", dps=st["dps"], last_seen=now)
            else:
                fails = self.fails[name] = self.fails.get(name, 0) + 1
                s["fail_count"] = s.get("fail_count", 0) + 1  # Aussetzer seit Dienststart (Diagnose)
                if offline_due(fails, was_online, s.get("last_seen"), now, self.offline_secs):
                    if was_online or "offline_since" not in s:
                        s["offline_since"] = now
                    s.update(online=False, error=err)
                    s.pop("online_since", None)
                    s.pop("poll_error", None)
                    self.known.add(name)
                else:
                    # Einzelner Aussetzer: bisherigen Zustand behalten und nichts publizieren
                    transient = True
                    s["poll_error"] = f"{err} ({fails}x)"
            s["updated"] = now
        self.dirty = True
        if transient:
            log.debug("%s: keine Antwort (%d. Versuch in Folge, Zustand bleibt): %s", name, fails, err)
            return
        if st is not None and not was_online:
            log.log(OK, "%s: online", name)
        if st is None and (was_online or old_err != err):
            # nicht erreichbar (z. B. ausgesteckt) ist ein Zustand, kein Fehler
            log.info("%s: nicht erreichbar nach %d Abfragen ohne Antwort (%s) - online=0", name, self.fails.get(name, 0), err)
        self.publish_device(name)

    def check_energy_mode(self, now):
        """Energiemessung: eine ausgeschaltete Dose, die seit ENERGY_ON_AFTER_SECS online ist, einschalten
        (z. B. in der App ausgeschaltet oder nach einem Stromausfall aus)."""
        if not self.is_ready():
            return
        for n in self.order:
            if not self.emode(n):
                continue
            with self.slock:
                s = self.state[n]
                if not s.get("online") or s.get("state") != "OFF":
                    continue
                since = s.get("online_since") or now
            if now - since < ENERGY_ON_AFTER_SECS or now - self.auto_on_at.get(n, 0.0) < ENERGY_ON_AFTER_SECS:
                continue
            exp = self.expect.get(n)
            if exp and exp[0] and now < exp[1]:
                continue  # wurde gerade eingeschaltet, die Dose meldet nur noch den alten Zustand
            w = self.workers.get(n)
            if w is None or w.pending_cmds():
                continue
            self.auto_on_at[n] = now
            log.warning("%s: ist ausgeschaltet - wird eingeschaltet (Energiemessung)", n)
            self.cmd_gen[n] = self.cmd_gen.get(n, 0) + 1
            w.put_cmd("on", None)

    def reset_power(self, name):
        """Min/Max neu beginnen; ist die Dose gerade an, zaehlt der aktuelle Messwert als Startwert."""
        now = time.time()
        with self.slock:
            s = self.state[name]
            ps = {"since": now}
            if s.get("online") and s.get("state", "ON") == "ON" and isinstance(s.get("power"), (int, float)):
                update_power_stats(ps, s["power"], now)
            self.pstats[name] = ps
        self.save_pstats()
        log.log(OK, "%s: Leistung Min/Max zurueckgesetzt", name)

    def dispatch(self, name, cmd, cid):
        """Nimmt einen Befehl an (Hauptschleife oder MQTT-Thread) und reicht ihn an den Worker der Dose.
        Befehle ohne Schalten laufen sofort; Schaltbefehle nur, wenn sie die Dose auch erreichen koennen."""
        if name not in self.devs:
            log.warning("Befehl fuer unbekanntes Geraet %s", name)
            return
        if cmd in NO_READY_CMDS:
            self.run_reset(name, cmd, cid)
            return
        if not self.is_ready():
            self.reject_cmd(name, cmd, cid, "Dienst startet noch - Befehl verworfen")
            return
        with self.slock:
            s = self.state[name]
            offline = not s.get("online") and name in self.known
        if offline:
            # Nicht erreichbare Dose: sofort ablehnen statt Befehle aufzustauen (jeder Versuch dauert Sekunden)
            self.reject_cmd(name, cmd, cid, "Steckdose offline - Befehl nicht ausgefuehrt")
            return
        w = self.workers.get(name)
        self.cmd_gen[name] = self.cmd_gen.get(name, 0) + 1
        if w is None or not w.put_cmd(cmd, cid):
            self.reject_cmd(name, cmd, cid, "Steckdose beschaeftigt - zu viele wartende Befehle")

    def run_reset(self, name, cmd, cid):
        if cmd == "reset_energy":
            with self.slock:
                self.energy[name] = 0.0
            self.save_energy()
            log.log(OK, "%s: Energiezaehler zurueckgesetzt", name)
        elif cmd == "reset_stats":
            with self.slock:
                self.ustats[name] = stats_new(time.time())
            self.save_stats()
            with self.plock:  # alte Statistikwerte neu senden (bzw. leeren)
                for f in STAT_FIELDS:
                    self.sent.pop(f"{self.base}/{name}/{f}", None)
            for f in STAT_FIELDS:
                self.pub(f"{self.base}/{name}/{f}", "")
            log.log(OK, "%s: Verbrauchsstatistik zurueckgesetzt", name)
        else:
            self.reset_power(name)
        self.publish_device(name)
        self.ack(name, cid)

    def run_cmd(self, name, cmd, cid=None, worker=None):
        log.debug("%s: Befehl %s (Kennung %s)", name, cmd, cid)
        blocked = False
        if self.emode(name) and cmd in ("off", "toggle"):
            # Energiemessung: Ausschalten ist gesperrt. Der Befehl bleibt gueltig, schaltet aber nur ein.
            with self.slock:
                blocked = cmd == "off" or self.state[name].get("state") != "OFF"
            if blocked:
                log.warning("%s: Befehl %s abgelehnt - Ausschalten gesperrt (Energiemessung)", name, cmd)
            cmd = "on"
        t0 = time.time()
        self.stats["cmds"] += 1
        try:
            try:
                switch_device(self.devs[name], cmd,
                              lambda dps, final: None if (worker and worker.abandoned)
                              else self._apply_dps(name, dps, final))
            finally:
                self.cmd_done[name] = time.time()
            if worker is not None and worker.abandoned:
                return
            log.log(OK, "%s: %s (%.1f s)", name, cmd, time.time() - t0)
            self.ack(name, cid, "", blocked)
        except Exception as e:  # noqa: BLE001
            if worker is not None and worker.abandoned:
                return
            err = str(e) or e.__class__.__name__
            self.stats["cmd_fails"] += 1
            log.error("%s: Befehl %s fehlgeschlagen: %s", name, cmd, err)
            with self.slock:
                self.state[name]["error"] = f"Befehl fehlgeschlagen: {err}"
            self.ack(name, cid, f"Befehl fehlgeschlagen: {err}", blocked)
            self.publish_device(name)
            if worker is not None:
                worker.request_poll()  # tatsaechlichen Zustand ermitteln
            return
        # Messwerte (Leistung, Strom) aktualisiert die Dose erst nach einiger Zeit: spaeter noch zweimal nachlesen
        if worker is not None:
            for delay in POLL_AFTER_CMD:
                worker.request_poll(delay)

    # ---- Watchdog
    def start_worker(self, name):
        self.workers[name] = DeviceWorker(self, name)

    def check_workers(self, now):
        """Haengt eine Aktion einer Dose laenger als HANG_SECS: Stacktrace ins Log, dann Dienst neu starten
        (trennt die haengende Verbindung). Liegt der letzte Neustart weniger als RESTART_MIN_SECS zurueck,
        wird stattdessen nur der Worker dieser Dose ersetzt - die anderen Dosen laufen ohnehin weiter."""
        for n, w in list(self.workers.items()):
            cur = w.current
            if not cur or now - cur[1] < HANG_SECS:
                continue
            log.error("%s: %s haengt seit %.0f s\n%s", n, cur[0], now - cur[1], thread_dump(w.thread.ident))
            last = float(self.watchdog.get("last_restart") or 0)
            if now - last >= RESTART_MIN_SECS:
                self.restart(f"{n}: {cur[0]} haengt seit {now - cur[1]:.0f} s")
                return
            log.error("%s: letzter Neustart erst vor %.0f s - nur der Worker dieser Dose wird ersetzt", n, now - last)
            w.abandoned = True
            for cmd, cid in w.drain():
                self.ack(n, cid, "Steckdose reagiert nicht - Befehl verworfen")
            with self.slock:
                self.state[n]["error"] = f"{cur[0]} haengt - Verbindung wird neu aufgebaut"
            self.dirty = True
            self.start_worker(n)
            self.workers[n].request_poll()

    def mainloop_watch(self):
        """Eigener Thread: steht die Hauptschleife (Befehle, Status-Datei), wird der Dienst neu gestartet."""
        while self.running:
            time.sleep(5)
            if self.restarting or not self.running:
                return
            stuck = time.time() - self.main_at
            if stuck >= MAINLOOP_HANG_SECS:
                log.error("Hauptschleife steht seit %.0f s\n%s", stuck, thread_dump())
                self.restart(f"Hauptschleife steht seit {stuck:.0f} s", save=False)
                return

    def restart(self, reason, save=True):
        """Dienst neu starten (gleiche PID, alle Threads und Verbindungen weg). Grund wird gemerkt
        und nach dem Start in status.json/Oberflaeche angezeigt."""
        if self.restarting:
            return
        self.restarting = True
        now = time.time()
        count = int(self.watchdog.get("count") or 0) + 1
        try:
            write_json_atomic(WATCHDOG, {"last_restart": now, "reason": reason, "count": count})
        except OSError:
            pass
        log.log(ALERT, "Watchdog: Dienst wird neu gestartet (%s)", reason)
        try:
            if save:
                self.save_energy()
                self.save_stats()
                if self.slock.acquire(timeout=2):
                    self.slock.release()
                    self.save_pstats()
            for h in log.handlers:
                h.flush()
        except Exception:  # noqa: BLE001
            pass
        os.execv(sys.executable, [sys.executable, SCRIPT, "daemon"])

    def heartbeat(self, now):
        if now - self.heartbeat_at < HEARTBEAT_SECS:
            return
        self.heartbeat_at = now
        try:
            fds = len(os.listdir("/proc/self/fd"))
        except OSError:
            fds = -1
        with self.slock:
            on = sum(1 for n in self.devs if self.state[n].get("online"))
        st = self.stats
        log.info("Lebenszeichen: Laufzeit %.1f h, %d/%d Dosen online, %d Threads, %d Dateien offen, "
                 "Abfragen %d (%d ohne Antwort), Befehle %d (%d Fehler, %d abgelehnt), MQTT %s",
                 (now - self.started) / 3600, on, len(self.devs), threading.active_count(), fds,
                 st["polls"], st["poll_fails"], st["cmds"], st["cmd_fails"], st["rejected"],
                 "verbunden" if self.mqtt_info["connected"] else "getrennt")

    # ---- Dateien
    def save_energy(self):
        with self.slock:
            data = {n: round(v, 6) for n, v in self.energy.items()}
        try:
            write_json_atomic(ENERGY, data)
        except OSError as e:
            log.warning("energy.json: %s", e)

    def save_stats(self):
        now = time.time()
        with self.slock:
            for st in self.ustats.values():
                stats_prune(st, now)
            data = {n: stats_dump(st) for n, st in self.ustats.items()}
        try:
            write_json_atomic(STATS, data)
        except OSError as e:
            log.warning("stats.json: %s", e)

    def save_pstats(self):
        with self.slock:
            data = {n: dict(v) for n, v in self.pstats.items()}
            self.pstats_dirty = False
        try:
            write_json_atomic(POWERSTATS, data)
        except OSError as e:
            log.warning("powerstats.json: %s", e)

    def write_pid(self):
        try:
            if read_pid() != os.getpid():
                with open(PIDFILE, "w") as f:
                    f.write(str(os.getpid()))
        except OSError:
            pass

    def write_status(self):
        now = time.time()
        with self.slock:
            devs = []
            for n in self.order:
                s = dict(self.state[n])
                if "cmd_ack" in s:
                    s["cmd_ack"] = dict(s["cmd_ack"])
                s.update(name=n, ip=self.devs[n].get("ip", ""), label=str(self.devs[n].get("label") or ""))
                if n in self.energy:
                    s["energy"] = round(self.energy[n], 3)
                ps = self.pstats.get(n) or {}
                if "min" in ps:
                    s.update(power_min=ps["min"], power_max=ps["max"],
                             power_min_at=ps.get("min_at"), power_max_at=ps.get("max_at"))
                if ps.get("since"):
                    s["power_since"] = ps["since"]
                us = self.ustats.get(n)
                if us is not None:
                    s["stats"] = stats_summary(us, now)
                    s["stats_since"] = us.get("since")
                w = self.workers.get(n)
                if w is not None and w.current:
                    s["busy"] = {"what": w.current[0], "secs": round(now - w.current[1], 1)}
                devs.append(s)
        data = {"updated": now, "pid": os.getpid(), "interval": self.interval,
                "version": VERSION, "started": self.started, "ready": self.is_ready(),
                "loglevel": self.loglevel, "watchdog": self.watchdog,
                "basetopic": self.base, "mqtt": dict(self.mqtt_info), "gateway": self.gateway,
                "devices": devs}
        try:
            write_json_atomic(STATUS, data)
        except OSError as e:
            log.warning("status.json: %s", e)

    def read_cmd_files(self):
        for f in sorted(glob.glob(f"{CMDDIR}/*.cmd")):
            try:
                c = read_json(f, {})
                os.remove(f)
            except OSError:
                continue
            if not isinstance(c, dict):
                continue
            cmd = norm_cmd(c.get("cmd"))
            name = c.get("name")
            if cmd and name:
                self.dispatch(name, cmd, str(c.get("id") or "") or None)

    def check_loglevel(self, now):
        """Loglevel aus der LoxBerry-Pluginverwaltung uebernehmen, ohne den Dienst neu zu starten."""
        if now - self.loglevel_at < LOGLEVEL_CHECK_SECS:
            return
        self.loglevel_at = now
        lvl = lb_loglevel()
        if lvl != self.loglevel:
            self.loglevel = lvl
            apply_loglevel(lvl)
            log.log(max(OK, LB_LEVELS[lvl]), "Loglevel geaendert: %d (%s)", lvl, LB_LEVEL_NAMES[lvl])
            self.dirty = True

    # ---- Hauptschleife
    def run(self):
        for p in (DATADIR, CMDDIR):
            os.makedirs(p, exist_ok=True)
        self.write_pid()
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "running", False))
        signal.signal(signal.SIGINT, lambda *a: setattr(self, "running", False))
        log.log(max(OK, LB_LEVELS[self.loglevel]),
                "Start Version %s (PID %d): %d Geraet(e), Basistopic '%s', Intervall %ss, offline nach %ds, Loglevel %d (%s)",
                VERSION, os.getpid(), len(self.devs), self.base, self.interval, self.offline_secs, self.loglevel,
                LB_LEVEL_NAMES[self.loglevel])
        if self.watchdog.get("last_restart") and time.time() - float(self.watchdog["last_restart"]) < 120:
            log.warning("Neustart durch Watchdog: %s", self.watchdog.get("reason"))
        em = [n for n in self.order if self.emode(n)]
        if em:
            log.info("Energiemessung aktiv fuer: %s", ", ".join(em))
        try:
            self.gateway = register_gateway(self.cfg)
        except Exception as e:  # noqa: BLE001
            log.exception("Gateway-Anmeldung fehlgeschlagen")
            self.gateway = {"error": str(e)}
        for n in self.order:
            self.start_worker(n)
        try:
            self.setup_mqtt()
        except Exception as e:  # noqa: BLE001
            log.exception("MQTT-Start fehlgeschlagen")
            self.mqtt_info["error"] = str(e)
        threading.Thread(target=self.mainloop_watch, name="watchdog", daemon=True).start()
        last_poll = last_save = 0.0
        last_pid = time.time()
        while self.running:
            self.main_at = time.time()
            try:
                self.read_cmd_files()
                now = time.time()
                if now - last_poll >= self.interval:
                    last_poll = now
                    for n, w in self.workers.items():
                        if not w.pending_cmds():  # nach einem Befehl liest der Worker ohnehin nach
                            w.request_poll()
                self.check_workers(now)
                self.check_energy_mode(now)
                self.check_loglevel(now)
                self.check_mqtt(now)
                self.heartbeat(now)
                if now - last_save >= 60:
                    last_save = now
                    self.save_energy()
                    self.save_stats()
                    if self.pstats_dirty:
                        self.save_pstats()
                if now - last_pid >= 60:
                    last_pid = now
                    self.write_pid()
                if self.stale_at and time.time() - self.stale_at > 4:
                    # alte Topics sind im Broker geloescht -> Finder vergisst sie, damit der Gateway sie nicht mehr anbietet
                    self.stale_at = 0.0
                    threading.Thread(target=self._finder_reset_bg, daemon=True).start()
                if self.dirty or time.time() - self.status_at >= 1.0:
                    self.dirty = False
                    self.status_at = time.time()
                    self.write_status()
                if self.dump_req:
                    self.dump_req = False
                    log.warning("Thread-Uebersicht (SIGUSR1):\n%s", thread_dump())
                if self._mtime() != self.cfg_mtime:
                    log.info("Konfiguration geaendert - Neustart")
                    self.shutdown()
                    os.execv(sys.executable, [sys.executable, SCRIPT, "daemon"])
            except Exception:  # noqa: BLE001 - die Hauptschleife darf nie aussteigen
                log.exception("Fehler in der Hauptschleife")
                time.sleep(1)
            time.sleep(0.1)
        self.shutdown()
        log.info("Beendet")

    def shutdown(self):
        self.running = False
        self.restarting = True  # Watchdog-Thread nicht mehr eingreifen lassen
        for w in self.workers.values():
            with w.cv:
                w.cv.notify_all()
        self.save_energy()
        self.save_pstats()
        self.save_stats()
        if self.client is not None:
            try:
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if read_pid() == os.getpid():
            try:
                os.remove(PIDFILE)
            except OSError:
                pass


def read_pid():
    try:
        return int(open(PIDFILE).read().strip())
    except (OSError, ValueError):
        return 0


def acquire_lock():
    """Nur ein Dienst darf laufen (die Dose erlaubt nur eine Verbindung; zwei Dienste fragen parallel ab,
    viele Abfragen scheitern und es kommt zu online=0-Impulsen). Gibt die offene Sperrdatei zurueck
    oder None, wenn bereits ein Dienst die Sperre haelt. Die Sperre endet mit dem Prozess (auch bei execv,
    da Python-Dateien nicht vererbt werden)."""
    os.makedirs(DATADIR, exist_ok=True)
    f = open(LOCKFILE, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def other_daemon_pids():
    """PIDs weiterer Dienstprozesse - auch aus anderen Plugin-Ordnern (z. B. Reste einer parallelen
    Installation wie bin/plugins/localtuya_1db). Es darf nur EIN Dienst laufen: die Dosen erlauben nur
    eine lokale Verbindung."""
    pat = re.escape(f"{LBHOME}/bin/plugins/") + r"[^/ ]+/localtuya[.]py daemon"
    r = subprocess.run(["pgrep", "-f", "--", pat], capture_output=True, text=True)
    own = {os.getpid(), os.getppid()}
    return [int(p) for p in r.stdout.split() if p.isdigit() and int(p) not in own]


def foreign_cmdline(pid):
    """Befehlszeile eines Prozesses, wenn er ein Local-Tuya-Dienst aus einem ANDEREN Ordner ist, sonst ''."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = [a.decode(errors="ignore") for a in f.read().split(b"\0") if a]
    except OSError:
        return ""
    for a in args:
        if a.endswith("/localtuya.py") and os.path.abspath(a) != SCRIPT:
            return " ".join(args)
    return ""


def stop_other_daemons():
    """Beendet uebrig gebliebene Dienste (laufen ohne Sperre, also aeltere Versionen oder Reste)."""
    pids = other_daemon_pids()
    if not pids:
        return []
    log.warning("Weitere Dienstprozesse gefunden (PID %s) - werden beendet", ", ".join(map(str, pids)))
    for sig, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 1.0)):
        for p in pids:
            try:
                os.kill(p, sig)
            except OSError:
                pass
        t = time.time()
        while time.time() - t < wait and any(os.path.exists(f"/proc/{p}") for p in pids):
            time.sleep(0.2)
        pids = [p for p in pids if os.path.exists(f"/proc/{p}")]
        if not pids:
            break
    return pids


def _finder_pids_running():
    pat = f"{LBHOME}/sbin/[m]qttfinder\\.pl"  # [m]: pgrep findet sich nicht selbst
    return subprocess.run(["pgrep", "-f", "--", pat], capture_output=True).returncode == 0


def reset_finder():
    """Setzt den MQTT-Finder von LoxBerry zurueck. Er merkt sich jedes gesehene Topic 7 Tage
    (auch nach dem Loeschen im Broker) und die Gateway-Oberflaeche bietet sie weiter an.
    Nach dem Neustart kennt er nur noch, was der Broker wirklich hat."""
    finder = f"{LBHOME}/sbin/mqttfinder.pl"
    if not os.path.exists(finder):
        return {"ok": False, "error": "MQTT-Finder nicht gefunden"}
    if str(read_json(GENERAL, {}).get("Mqtt", {}).get("Finderdisabled", "")).lower() in ("1", "true", "yes"):
        return {"ok": True, "info": "Finder ist deaktiviert"}
    pat = f"{LBHOME}/sbin/[m]qttfinder\\.pl"
    subprocess.run(["pkill", "-TERM", "-f", "--", pat])
    for _ in range(12):
        if not _finder_pids_running():
            break
        time.sleep(0.5)
    else:
        subprocess.run(["pkill", "-KILL", "-f", "--", pat])
        time.sleep(0.5)
    # Der Finder hat keinen Schutz gegen Doppelstart: nur starten, wenn (z. B. durch den
    # LoxBerry-Watchdog) nicht schon wieder einer laeuft.
    if not _finder_pids_running():
        env = dict(os.environ, PERL5LIB=f"{LBHOME}/libs/perllib")
        subprocess.Popen([finder], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    log.log(OK, "MQTT-Finder zurueckgesetzt")
    return {"ok": True, "info": "Finder neu gestartet"}


def find(cfg, name):
    for d in cfg["devices"]:
        if d.get("name") == name:
            return d
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    action = sys.argv[1]
    socket.setdefaulttimeout(SOCKET_DEFAULT_TIMEOUT)
    if action == "daemon":
        setup_logging(True)
        lock = acquire_lock()
        if lock is None:
            # Haelt ein Dienst aus einem anderen Plugin-Ordner die Sperre (Rest einer parallelen Installation,
            # meist eine alte Version), wird er beendet und dieser Dienst uebernimmt.
            holder = read_pid()
            cmd = foreign_cmdline(holder) if holder else ""
            if cmd:
                log.warning("Fremder Dienst haelt die Sperre (PID %d: %s) - wird beendet", holder, cmd)
                stop_other_daemons()
                for _ in range(20):
                    lock = acquire_lock()
                    if lock is not None:
                        break
                    time.sleep(0.5)
        if lock is None:
            log.warning("Dienst laeuft bereits (PID %s) - zweiter Start beendet (PID %d)", read_pid() or "?", os.getpid())
            return 0
        setup_diagnostics()
        stop_other_daemons()
        dm = Daemon()
        # SIGUSR1: faulthandler schreibt sofort nach threads.log, die Hauptschleife zusaetzlich ins Log
        signal.signal(signal.SIGUSR1, lambda *a: setattr(dm, "dump_req", True))
        try:
            # erst nach signal.signal registrieren (sonst ueberschreibt dieses faulthandler). Funktioniert auch,
            # wenn die Hauptschleife in einem C-Aufruf haengt; chain ruft danach den Python-Handler auf.
            faulthandler.unregister(signal.SIGUSR1)
            faulthandler.register(signal.SIGUSR1, file=setup_diagnostics.file, all_threads=True, chain=True)
        except (AttributeError, ValueError, RuntimeError):
            pass
        dm.run()
        return 0
    setup_logging(False)
    if action == "register":
        print(json.dumps(register_gateway(load_cfg())))
        return 0
    if action == "unregister":
        unregister_gateway(load_cfg())
        return 0
    if action == "finder-reset":
        print(json.dumps(reset_finder()))
        return 0
    if len(sys.argv) < 3 or action not in ("status", "on", "off", "toggle"):
        print(__doc__)
        return 1
    d = find(load_cfg(), sys.argv[2])
    if not d:
        print(json.dumps({"ok": False, "error": "unbekanntes Geraet"}))
        return 1
    if action in ("off", "toggle") and energy_mode(d):
        print(json.dumps({"ok": False, "blocked": True, "error": "Ausschalten gesperrt (Energiemessung)"}))
        return 1
    try:
        if action != "status":
            set_state(d, action)
            time.sleep(0.5)
        st = get_status(d)
        print(json.dumps({"ok": True, **st}))
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
