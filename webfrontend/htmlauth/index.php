<?php
require_once "loxberry_web.php";

// Werte, die ans MQTT Gateway (und damit an den Miniserver) gemeldet werden koennen
const LT_FIELDS_BASE = array("switch", "power", "voltage", "current", "energy", "online", "power_min", "power_max", "energy_mode");
// Verbrauchsstatistik: je Zeitraum (h Stunde, d Tag, w Woche, m Monat) mittlere Leistung, Energie, Einschaltdauer
const LT_PERIODS = array("h" => "Stunde", "d" => "Tag", "w" => "Woche", "m" => "Monat");
const LT_STATKINDS = array("avg_power" => array("Ø Leistung", "W"), "energy" => array("Energie", "kWh"), "on" => array("Einschaltdauer", "%"));
function lt_stat_fields() {
    $o = array();
    foreach (LT_PERIODS as $p => $pl) foreach (LT_STATKINDS as $k => $kl) $o[] = $k . "_" . $p;
    return $o;
}
define("LT_FIELDS", array_merge(LT_FIELDS_BASE, lt_stat_fields()));
$page = $_GET["page"] ?? "status";
if (!in_array($page, array("status", "settings", "help", "log"))) $page = "status";
$cfgfile = LBPCONFIGDIR . "/localtuya.json";
$h = function ($s) { return htmlspecialchars((string)$s, ENT_QUOTES); };

function lt_load_cfg($f) {
    $c = @json_decode(@file_get_contents($f), true);
    if (!is_array($c)) $c = array();
    $c += array("mqtt" => array(), "poll_interval" => 10, "offline_secs" => 60, "devices" => array(), "gw_fields" => array());
    $c["mqtt"] += array("host" => "", "port" => 1883, "user" => "", "pass" => "", "basetopic" => "localtuya");
    return $c;
}
// Modus Energiemessung (Ausschalten gesperrt) aus einem gespeicherten Wert
function lt_bool($v) {
    return $v === true || in_array(strtolower(trim(strval($v))), array("1", "true", "yes", "on", "ja"), true);
}
// Einsatzzweck: freier Anzeigetext, ersetzt in der Statusseite den Namen (MQTT-Name bleibt unveraendert)
function lt_label($v) {
    $v = trim(preg_replace('/\s+/u', ' ', strval($v)));
    return function_exists("mb_substr") ? mb_substr($v, 0, 60) : substr($v, 0, 60);
}
$ltcfg = lt_load_cfg($cfgfile);

// ---- Speichern (vor jeder Ausgabe, danach Redirect)
if ($_SERVER["REQUEST_METHOD"] === "POST" && ($_POST["action"] ?? "") === "save") {
    $new = $ltcfg;
    $new["mqtt"] = array(
        "host" => trim($_POST["mqtt_host"] ?? ""),
        "port" => intval($_POST["mqtt_port"] ?? 1883) ?: 1883,
        "user" => trim($_POST["mqtt_user"] ?? ""),
        "pass" => $_POST["mqtt_pass"] ?? "",
        "basetopic" => trim($_POST["mqtt_base"] ?? "", " /") ?: "localtuya"
    );
    $new["poll_interval"] = max(2, intval($_POST["poll_interval"] ?? 10));
    $new["offline_secs"] = max(10, intval($_POST["offline_secs"] ?? 60));
    $new["gw_fields"] = array_values(array_intersect(LT_FIELDS, (array)($_POST["gw_fields"] ?? array())));
    $new["devices"] = array();
    $seen = array();
    $n = count($_POST["d_name"] ?? array());
    for ($i = 0; $i < $n; $i++) {
        $name = preg_replace('/[^A-Za-z0-9_-]/', '_', trim($_POST["d_name"][$i]));
        if ($name === "" || trim($_POST["d_id"][$i]) === "" || isset($seen[$name])) continue;
        $seen[$name] = 1;
        $new["devices"][] = array(
            "name" => $name,
            "label" => lt_label($_POST["d_label"][$i] ?? ""),
            "id" => trim($_POST["d_id"][$i]),
            "ip" => trim($_POST["d_ip"][$i]),
            "key" => trim($_POST["d_key"][$i]),
            "version" => trim($_POST["d_ver"][$i]) ?: "3.3",
            "energy_mode" => ($_POST["d_em"][$i] ?? "0") === "1",
            "dps_switch" => trim($_POST["d_sw"][$i]),
            "dps_power" => trim($_POST["d_pw"][$i]),
            "dps_voltage" => trim($_POST["d_vo"][$i]),
            "dps_current" => trim($_POST["d_cu"][$i])
        );
    }
    @mkdir(LBPCONFIGDIR, 0775, true);
    file_put_contents($cfgfile, json_encode($new, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES));
    // Der Dienst erkennt die geaenderte Datei selbst und startet neu.
    header("Location: index.php?page=settings&saved=1");
    exit;
}

// ---- Konfiguration bereinigen (Import)
function lt_clean_cfg($in) {
    $mq = is_array($in["mqtt"] ?? null) ? $in["mqtt"] : array();
    $out = array("mqtt" => array(
        "host" => trim(strval($mq["host"] ?? "")),
        "port" => intval($mq["port"] ?? 1883) ?: 1883,
        "user" => trim(strval($mq["user"] ?? "")),
        "pass" => strval($mq["pass"] ?? ""),
        "basetopic" => trim(strval($mq["basetopic"] ?? ""), " /") ?: "localtuya"
    ));
    $out["poll_interval"] = max(2, intval($in["poll_interval"] ?? 10));
    $out["offline_secs"] = max(10, intval($in["offline_secs"] ?? 60));
    $out["gw_fields"] = array_values(array_intersect(LT_FIELDS, (array)($in["gw_fields"] ?? array())));
    $out["devices"] = array();
    $seen = array();
    foreach ($in["devices"] as $d) {
        if (!is_array($d)) continue;
        $name = preg_replace('/[^A-Za-z0-9_-]/', '_', trim(strval($d["name"] ?? "")));
        $id = trim(strval($d["id"] ?? ""));
        if ($name === "" || $id === "" || isset($seen[$name])) continue;
        $seen[$name] = 1;
        $out["devices"][] = array(
            "name" => $name, "id" => $id,
            "label" => lt_label($d["label"] ?? ""),
            "ip" => trim(strval($d["ip"] ?? "")),
            "key" => trim(strval($d["key"] ?? "")),
            "version" => trim(strval($d["version"] ?? "")) ?: "3.3",
            "energy_mode" => lt_bool($d["energy_mode"] ?? false),
            "dps_switch" => trim(strval($d["dps_switch"] ?? "")),
            "dps_power" => trim(strval($d["dps_power"] ?? "")),
            "dps_voltage" => trim(strval($d["dps_voltage"] ?? "")),
            "dps_current" => trim(strval($d["dps_current"] ?? ""))
        );
    }
    return $out;
}

// ---- Export: Konfiguration als Datei herunterladen
if (($_GET["export"] ?? "") === "1") {
    header("Content-Type: application/json");
    header('Content-Disposition: attachment; filename="localtuya-config-' . date("Ymd-His") . '.json"');
    header("Cache-Control: no-store");
    echo json_encode(array("plugin" => "localtuya", "format" => 1, "exported" => date("c")) + $ltcfg,
        JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES);
    exit;
}

// ---- Import: Konfiguration aus Datei laden
if ($_SERVER["REQUEST_METHOD"] === "POST" && ($_POST["action"] ?? "") === "import") {
    $err = "";
    $count = 0;
    $f = $_FILES["cfgfile"] ?? null;
    if (!$f || $f["error"] !== UPLOAD_ERR_OK) {
        $err = "Keine Datei hochgeladen.";
    } elseif ($f["size"] > 262144) {
        $err = "Datei ist zu groß.";
    } else {
        $in = json_decode(file_get_contents($f["tmp_name"]), true);
        if (!is_array($in) || !isset($in["devices"]) || !is_array($in["devices"])) {
            $err = "Das ist keine gültige Local-Tuya-Konfiguration.";
        } else {
            $new = lt_clean_cfg($in);
            $count = count($new["devices"]);
            @mkdir(LBPCONFIGDIR, 0775, true);
            @copy($cfgfile, $cfgfile . ".bak");
            file_put_contents($cfgfile, json_encode($new, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES));
        }
    }
    header("Location: index.php?page=settings&" . ($err ? "err=" . urlencode($err) : "imported=" . $count));
    exit;
}

$navbar[1]["Name"] = "Status";
$navbar[1]["URL"] = "index.php?page=status";
$navbar[2]["Name"] = "Einstellungen";
$navbar[2]["URL"] = "index.php?page=settings";
$navbar[3]["Name"] = "Hilfe";
$navbar[3]["URL"] = "index.php?page=help";
$navbar[4]["Name"] = "Log";
$navbar[4]["URL"] = "index.php?page=log";
$navbar[array("status" => 1, "settings" => 2, "help" => 3, "log" => 4)[$page]]["active"] = true;

LBWeb::lbheader("Local Tuya", "", "");
?>
<style>
.lt { max-width: 1100px; font-size: 15px; }
.lt * { box-sizing: border-box; }
.lt .bar { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 16px; }
.lt .pill { padding: 5px 12px; border-radius: 14px; background: #eceff1; color: #333; font-size: 13px; }
.lt .pill.ok { background: #dff0d0; color: #2c5e0a; }
.lt .pill.bad { background: #f8d9d6; color: #8a1f14; }
.lt .pill.warn { background: #fdf0c8; color: #6b5200; }
.lt .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 14px; }
.lt .card { background: #fff; border: 1px solid #d5dade; border-radius: 12px; padding: 14px 16px; }
.lt .card.off { opacity: .6; }
.lt .head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.lt .head b { font-size: 17px; word-break: break-all; }
.lt .tname { font-size: 11px; color: #6b757c; font-family: monospace; }
.lt .em { display: inline-block; margin: 4px 0 0 6px; vertical-align: middle; padding: 2px 8px; border-radius: 10px; background: #e3eefb; color: #1d4f86; font-size: 11px; font-weight: 600; }
.lt .sw { border: 0; border-radius: 20px; padding: 8px 20px; font-weight: bold; font-size: 15px; cursor: pointer; color: #fff; background: #9aa3a9; }
.lt .sw.on { background: #6dac20; }
.lt .sw:disabled { opacity: .5; cursor: wait; }
.lt .sw.lock:disabled { opacity: .8; cursor: not-allowed; }
.lt .vals { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px; margin: 14px 0 6px; }
.lt .v small { display: block; color: #6b757c; font-size: 12px; }
.lt .v span { font-size: 22px; font-weight: 600; }
.lt .v span i { font-style: normal; font-size: 13px; font-weight: normal; color: #6b757c; margin-left: 3px; }
.lt .mm { display: flex; align-items: center; gap: 6px 14px; flex-wrap: wrap; margin: 8px 0 2px; padding: 6px 10px; background: #f4f6f7; border-radius: 8px; font-size: 13px; color: #444; }
.lt .mm b { font-size: 15px; color: #222; }
.lt .mm i { font-style: normal; color: #6b757c; }
.lt .mm .rst { margin-left: auto; border: 1px solid #b9c1c6; background: #fff; color: #333; border-radius: 6px; padding: 3px 9px; font-size: 12px; cursor: pointer; }
.lt .mm .rst:disabled { opacity: .5; cursor: wait; }
.lt .mm .since { flex-basis: 100%; font-size: 11px; color: #6b757c; }
.lt table.st { width: 100%; border-collapse: collapse; margin: 8px 0 2px; font-size: 13px; }
.lt table.st th, .lt table.st td { padding: 3px 4px; text-align: right; border-bottom: 1px solid #eceff1; }
.lt table.st th:first-child, .lt table.st td:first-child { text-align: left; color: #555; }
.lt table.st th { font-weight: 600; color: #6b757c; font-size: 12px; }
.lt .bar-on { display: inline-block; height: 6px; border-radius: 3px; background: #6dac20; vertical-align: middle; margin-right: 4px; }
.lt .msg { height: 2.8em; line-height: 1.4em; overflow: hidden; margin-top: 6px; font-size: 12px; color: #6b757c; }
.lt .msg.err { color: #8a1f14; font-size: 12px; margin-top: 6px; }
.lt .err { color: #8a1f14; font-size: 13px; margin-top: 6px; }
.lt .meta { color: #6b757c; font-size: 12px; margin-top: 6px; }
.lt .link { color: #3b6d0a; cursor: pointer; font-size: 12px; text-decoration: underline; background: none; border: 0; padding: 0; }
.lt details { margin-top: 6px; font-size: 12px; color: #444; }
.lt pre { background: #f4f6f7; padding: 8px; border-radius: 6px; overflow: auto; max-height: 360px; font-size: 12px; }
.lt fieldset { border: 1px solid #d5dade; border-radius: 10px; margin: 0 0 16px; padding: 10px 14px 14px; background: #fff; }
.lt legend { font-weight: bold; padding: 0 6px; }
.lt .f { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px 14px; }
.lt label { display: block; font-size: 12px; color: #555; }
.lt input, .lt select { width: 100%; padding: 7px 8px; border: 1px solid #b9c1c6; border-radius: 6px; font-size: 14px; background: #fff; }
.lt .btn { display: inline-block; width: auto; border: 0; border-radius: 8px; padding: 9px 18px; font-size: 14px; cursor: pointer; color: #fff; background: #6dac20; }
.lt .btn.sec { background: #8a949a; }
.lt .btn.del { background: #c0453a; padding: 5px 12px; font-size: 12px; }
.lt .note { font-size: 13px; color: #555; margin: 4px 0 10px; }
.lt code { background: #eef1f3; padding: 1px 5px; border-radius: 4px; font-size: 12px; }
.lt .saved { background: #dff0d0; border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; }
.lt .log { max-height: 640px; white-space: pre-wrap; word-break: break-word; }
.lt .log .l-DEBUG { color: #7a848a; }
.lt .log .l-OK { color: #2c7a0a; }
.lt .log .l-WARNING { color: #9a6a00; }
.lt .log .l-ERROR, .lt .log .l-CRITICAL, .lt .log .l-ALERT, .lt .log .l-EMERGE { color: #b0261a; font-weight: 600; }
.lt .log .l-head { color: #1d4f86; font-weight: 600; }
</style>
<div class="lt">
<?php require_once __DIR__ . "/lt_common.php"; ?>
<p class="note" style="text-align:right;margin:0 0 6px">Local Tuya Version <b><?=htmlspecialchars(lt_installed_version() ?: "?")?></b></p>
<?php if ($page === "status") { ?>

<div class="bar" id="bar"></div>
<div class="grid" id="grid"></div>
<p class="note" id="empty" style="display:none">Noch keine Steckdosen angelegt – bitte unter „Einstellungen“ hinzufügen.</p>
<p class="note" id="foot"></p>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  function pill(text, kind) { return el("span", "pill " + (kind || ""), text); }
  function num(v, d) { return (typeof v === "number") ? v.toFixed(d).replace(".", ",") : "–"; }
  var srvOff = 0;   // Uhrzeit-Unterschied zwischen LoxBerry und Browser (Zeitstempel kommen vom LoxBerry)
  function ago(ts) { if (!ts) return "nie"; var s = Math.max(0, Math.round(Date.now() / 1000 + srvOff - ts)); return s < 90 ? "vor " + s + " s" : (s < 5400 ? "vor " + Math.round(s / 60) + " min" : "vor " + (s / 3600).toFixed(1).replace(".", ",") + " h"); }
  function when(ts) {   // absoluter Zeitpunkt (Serverzeit in Browserzeit umgerechnet)
    if (!ts) return "";
    var d = new Date((ts - srvOff) * 1000), p = function (n) { return (n < 10 ? "0" : "") + n; };
    return p(d.getDate()) + "." + p(d.getMonth() + 1) + "." + d.getFullYear() + " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }
  var busy = {};
  var hold = {};      // Name -> {state, until}: nach dem Schalten bestaetigter Zustand
  var cmdSeq = 0;     // zaehlt abgeschlossene Schaltbefehle, um veraltete Statusantworten zu erkennen
  var openDps = {};   // geoeffnete Rohdaten bleiben bei der Aktualisierung offen, bis der Reiter verlassen wird
  var RESET = { reset_energy: 1, reset_power: 1, reset_stats: 1 };   // Befehle ohne Schalten
  var cmdErr = {};    // Name -> Fehlermeldung des letzten Befehls (wird einige Sekunden angezeigt)

  function call(name, cmd) {
    busy[name] = true; render(last);
    return fetch("control.php?name=" + encodeURIComponent(name) + "&cmd=" + cmd, { cache: "no-store" })
      .then(function (r) { return r.json(); }).catch(function () { return null; })
      .then(function (j) {
        busy[name] = false; cmdSeq++;
        if (!j) cmdErr[name] = { text: "Keine Antwort vom LoxBerry", until: Date.now() + 8000 };
        else if (!j.ok && !j.blocked && j.error) cmdErr[name] = { text: j.error, until: Date.now() + 8000 };
        // Antwort der Steckdose sofort anzeigen, ohne auf die naechste Aktualisierung zu warten
        // (nach einem Reset den gemeldeten Stand komplett uebernehmen, damit alte Min/Max-Werte verschwinden)
        if (j && j.name && last) last.devices = last.devices.map(function (x) {
          return x.name === j.name ? (RESET[cmd] ? j : Object.assign({}, x, j)) : x; });
        // bestaetigten Schaltzustand 20 s festhalten (wie im Dienst): abweichende Telegramme werden ignoriert
        if (j && (j.ok || j.blocked) && (j.state === "ON" || j.state === "OFF") && !RESET[cmd]) hold[name] = { state: j.state, until: Date.now() + 20000 };
        render(last);
        return load();
      });
  }

  function card(d) {
    var c = el("div", "card" + (d.online ? "" : " off"));
    var head = el("div", "head");
    // Einsatzzweck ersetzt den Namen in der Anzeige; der technische Name (MQTT/Loxone) steht klein darunter
    var title = el("div"); title.appendChild(el("b", "", d.label || d.name));
    if (d.label) { var tn = el("div", "tname", d.name); tn.title = "Name für MQTT und Loxone"; title.appendChild(tn); }
    if (d.energy_mode) {
      var em = el("div", "em", "⚡ Energiemessung");
      em.title = "Ausschalten gesperrt (App und Loxone). Ist die Dose aus und länger als 20 s online, wird sie eingeschaltet.";
      title.appendChild(em);
    }
    head.appendChild(title);
    var sw = el("button", "sw" + (d.state === "ON" ? " on" : ""), d.state === "ON" ? "EIN" : (d.state === "OFF" ? "AUS" : "?"));
    sw.setAttribute("data-role", "none"); sw.disabled = !!busy[d.name] || !d.online || !(last && last.switch_ok);
    if (last && !last.switch_ok) sw.title = last.switch_msg || "Schalten gesperrt";
    if (d.energy_mode && d.state === "ON") {   // Energiemessung: nur Einschalten moeglich
      sw.disabled = true; sw.className += " lock"; sw.textContent = "🔒 EIN"; sw.title = "Energiemessung: Ausschalten gesperrt";
    }
    sw.onclick = function () { call(d.name, d.energy_mode ? "on" : "toggle"); };
    head.appendChild(sw); c.appendChild(head);
    var vals = el("div", "vals");
    [["Spannung", num(d.voltage, 1), "V"], ["Leistung", num(d.power, 1), "W"],
     ["Strom", num(d.current, 3), "A"], ["Energie", num(d.energy, 3), "kWh"]].forEach(function (x) {
      var v = el("div", "v"); v.appendChild(el("small", "", x[0]));
      var s = el("span", "", x[1]); s.appendChild(el("i", "", x[2])); v.appendChild(s); vals.appendChild(v);
    });
    c.appendChild(vals);
    // Leistung Min/Max (nur Messwerte bei eingeschalteter Dose) mit Reset-Knopf
    var mm = el("div", "mm");
    [["Min", d.power_min, d.power_min_at], ["Max", d.power_max, d.power_max_at]].forEach(function (x) {
      var s = el("span", "", x[0] + " "); s.appendChild(el("b", "", num(x[1], 1))); s.appendChild(el("i", "", " W"));
      if (x[2]) s.title = x[0] + " gemessen am " + when(x[2]);
      mm.appendChild(s);
    });
    var rp = el("button", "rst", "↺ Reset"); rp.setAttribute("data-role", "none");
    rp.title = "Leistung Min/Max von " + (d.label || d.name) + " zurücksetzen";
    rp.disabled = !!busy[d.name];
    rp.onclick = function () { if (confirm("Min/Max der Leistung von " + (d.label || d.name) + " zurücksetzen?")) call(d.name, "reset_power"); };
    mm.appendChild(rp);
    if (d.power_since) mm.appendChild(el("span", "since", "Leistung Min/Max seit " + when(d.power_since)));
    c.appendChild(mm);
    // Verbrauchsstatistik: gleitende Zeitraeume (letzte 60 min, 24 h, 7 Tage, 30 Tage)
    if (d.stats) {
      var tb = el("table", "st"), hr = el("tr");
      ["Zeitraum", "Ø Leistung", "Energie", "Ein"].forEach(function (t) { hr.appendChild(el("th", "", t)); });
      tb.appendChild(hr);
      [["h", "Stunde", 3600], ["d", "Tag", 86400], ["w", "Woche", 604800], ["m", "Monat", 2592000]].forEach(function (p) {
        var v = d.stats[p[0]] || {}, tr = el("tr");
        var lbl = el("td", "", p[1]);
        lbl.title = "gleitend: letzte " + ({h: "60 Minuten", d: "24 Stunden", w: "7 Tage", m: "30 Tage"})[p[0]] +
          (v.secs && v.secs < p[2] * 0.95 ? " – bisher " + (v.secs / 3600).toFixed(1).replace(".", ",") + " h erfasst" : "");
        if (v.secs && v.secs < p[2] * 0.95) lbl.textContent = p[1] + " *";
        tr.appendChild(lbl);
        tr.appendChild(el("td", "", v.avg_power == null ? "–" : num(v.avg_power, 1) + " W"));
        tr.appendChild(el("td", "", v.energy == null ? "–" : num(v.energy, 3) + " kWh"));
        var on = el("td");
        if (v.on == null) on.textContent = "–";
        else { var b = el("span", "bar-on"); b.style.width = Math.max(1, Math.round(v.on * 0.4)) + "px"; on.appendChild(b); on.appendChild(document.createTextNode(num(v.on, 1) + " %")); }
        tr.appendChild(on); tb.appendChild(tr);
      });
      c.appendChild(tb);
      var sl = el("div", "meta", "Ø = mittlere Leistung im Zeitraum, Ein = Einschaltdauer. * = Zeitraum noch nicht vollständig erfasst." +
        (d.stats_since ? " Statistik seit " + when(d.stats_since) + "." : ""));
      c.appendChild(sl);
    }
    // Meldezeile mit fester Hoehe: immer genau EINE Meldung (die wichtigste), damit die Karten nicht springen.
    // Nicht erreichbar (z. B. ausgesteckt) ist ein Zustand, kein Fehler: grau statt rot, Fehlertext als Tooltip.
    var msg = null, ce = cmdErr[d.name];
    if (ce && Date.now() < ce.until) msg = ["err", "Befehl: " + ce.text];
    else if (d.online && d.busy && d.busy.secs >= 15) msg = ["err", d.busy.what + " läuft seit " + Math.round(d.busy.secs) + " s"];
    else if (d.online && d.error) msg = ["err", d.error];
    else if (!d.online && d.offline_since) msg = ["meta", "Nicht erreichbar seit " + when(d.offline_since) + " – ausgesteckt oder ausgeschaltet?"];
    else if (!d.online) msg = ["meta", "Noch keine Antwort von der Steckdose"];
    else if (d.poll_error) msg = ["meta", "Letzte Abfrage ohne Antwort – die Steckdose gilt weiter als erreichbar"];
    var mb = el("div", "msg " + (msg ? msg[0] : ""), msg ? msg[1] : "");
    var tip = [];
    if (d.error) tip.push(d.error);
    if (d.poll_error) tip.push("Letzte Abfrage: " + d.poll_error);
    if (d.fail_count) tip.push("Abfragen ohne Antwort seit Dienststart: " + d.fail_count);
    if (tip.length) mb.title = tip.join("\n");
    c.appendChild(mb);
    c.appendChild(el("div", "meta", (d.online ? "erreichbar" : "nicht erreichbar") + " · " + (d.ip || "IP automatisch") + " · letzte Antwort " + ago(d.last_seen)));
    var rs = el("button", "link", "Energiezähler zurücksetzen"); rs.setAttribute("data-role", "none");
    rs.onclick = function () { if (confirm("Energiezähler von " + (d.label || d.name) + " auf 0 setzen?")) call(d.name, "reset_energy"); };
    c.appendChild(rs);
    c.appendChild(document.createTextNode(" · "));
    var rst = el("button", "link", "Statistik zurücksetzen"); rst.setAttribute("data-role", "none");
    rst.onclick = function () { if (confirm("Verbrauchsstatistik von " + (d.label || d.name) + " löschen?")) call(d.name, "reset_stats"); };
    c.appendChild(rst);
    if (d.dps) { var dt = el("details"); if (openDps[d.name]) dt.open = true;
      dt.addEventListener("toggle", function () { openDps[d.name] = dt.open; }); dt.appendChild(el("summary", "", "Rohdaten (DPS)")); dt.appendChild(el("pre", "", JSON.stringify(d.dps, null, 1))); c.appendChild(dt); }
    return c;
  }

  var last = null;
  function render(s) {
    if (!s) return; last = s;
    var bar = $("bar"); bar.textContent = "";
    var devs = s.devices || [];
    bar.appendChild(pill(s.running ? "Dienst läuft" : "Dienst gestoppt", s.running ? "ok" : "bad"));
    if (s.running && s.version) bar.appendChild(pill("Dienst v" + s.version, s.version_ok === false ? "bad" : ""));
    if (s.running && !s.switch_ok) bar.appendChild(pill("🔒 " + (s.switch_msg || "Schalten gesperrt"), "warn"));
    var wd = s.watchdog || {};
    if (wd.last_restart && Date.now() / 1000 + srvOff - wd.last_restart < 86400) {
      var wp = pill("Watchdog-Neustart " + when(wd.last_restart) + (wd.count > 1 ? " (" + wd.count + "× insgesamt)" : ""), "warn");
      wp.title = wd.reason || ""; bar.appendChild(wp);
    }
    if (!s.running) {
      var b = el("button", "btn", "Dienst starten"); b.setAttribute("data-role", "none");
      b.onclick = function () { fetch("control.php?cmd=daemon_start").then(function () { setTimeout(load, 2500); }); };
      bar.appendChild(b);
    }
    var m = s.mqtt || {};
    if (s.running) {
      bar.appendChild(pill(m.connected ? "MQTT verbunden (" + m.host + ":" + m.port + ")" : "MQTT: " + (m.error || "nicht verbunden"), m.connected ? "ok" : "bad"));
      var g = s.gateway || {};
      if (g.error) bar.appendChild(pill("Gateway: " + g.error, "bad"));
      if (g.error) { /* oben angezeigt */ }
      else if (g.version && !g.topics) bar.appendChild(pill("MQTT Gateway: keine Werte ausgewählt (Einstellungen)", "warn"));
      else if (g.version) bar.appendChild(pill("MQTT Gateway v" + g.version + ": " + g.topics + " Topics angemeldet", "ok"));
    }
    var tot = 0, on = 0, reach = 0; devs.forEach(function (d) { if (!d.online) return; reach++; if (typeof d.power === "number") tot += d.power; if (d.state === "ON") on++; });
    if (devs.length) bar.appendChild(pill(on + " von " + devs.length + " an" + (reach < devs.length ? " · " + (devs.length - reach) + " nicht erreichbar" : "") + " · gesamt " + num(tot, 1) + " W"));
    var grid = $("grid"); grid.textContent = "";
    devs.forEach(function (d) { grid.appendChild(card(d)); });
    $("empty").style.display = devs.length ? "none" : "";
    $("foot").textContent = s.running ? "Der Dienst fragt jede Steckdose alle " + s.interval + " s ab und sendet die Werte per MQTT unter " +
      s.basetopic + "/<Name>/… (z. B. " + s.basetopic + "/" + (devs[0] ? devs[0].name : "Steckdose1") + "/power). Diese Seite aktualisiert sich alle 3 s, Stand des Dienstes: " + ago(s.updated) + "." : "";
  }
  function load() {
    var seq = cmdSeq;
    return fetch("status.php", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (s) {
        if (seq !== cmdSeq) return;   // Anfrage lief vor einem Schaltbefehl: Antwort ist moeglicherweise veraltet
        if (s && s.now) srvOff = s.now - Date.now() / 1000;
        if (s && s.devices && last && last.devices) {
          s.devices = s.devices.map(function (d) {
            var h = hold[d.name];
            if (!h) return d;
            if (Date.now() > h.until) { delete hold[d.name]; return d; }
            if (d.state === h.state) return d;   // passt: Sperre bleibt bis zum Ablauf der 20 s bestehen
            // Zustand weicht vom bestaetigten Schaltzustand ab: Telegramm ignorieren, bisherigen Stand behalten
            var old = last.devices.filter(function (x) { return x.name === d.name; })[0];
            return old || d;
          });
        }
        render(s);
      }).catch(function () {});
  }
  load(); setInterval(load, 3000);
})();
</script>

<?php } elseif ($page === "settings") {
    $rows = $ltcfg["devices"];
    $blank = array("name" => "", "label" => "", "id" => "", "ip" => "", "key" => "", "version" => "3.3", "energy_mode" => false,
                   "dps_switch" => "", "dps_power" => "", "dps_voltage" => "", "dps_current" => "");
    if (!count($rows)) $rows[] = $blank;
    function lt_dev_form($d, $h) { $em = lt_bool($d["energy_mode"] ?? false); ?>
    <fieldset class="dev">
      <legend>Steckdose</legend>
      <div class="f">
        <label title="Technischer Name: steht im MQTT-Topic und in den Namen der virtuellen Eingänge in Loxone. Bei einem neuen Einsatzzweck nicht ändern.">Name für MQTT/Loxone (Buchstaben, Ziffern, _ -)<input data-role="none" name="d_name[]" value="<?=$h($d['name'])?>" placeholder="Steckdose1" pattern="[A-Za-z0-9_\-]+"></label>
        <label title="Freier Text für die Statusseite, z. B. „Kühlschrank Keller“. Ersetzt dort den Namen. MQTT-Topics und Loxone bleiben unverändert.">Einsatzzweck (Anzeige)<input data-role="none" name="d_label[]" value="<?=$h($d['label'] ?? '')?>" placeholder="z. B. Kühlschrank Keller" maxlength="60"></label>
        <label>Device ID<input data-role="none" name="d_id[]" value="<?=$h($d['id'])?>" placeholder="bf1234…"></label>
        <label>IP-Adresse (fest vergeben)<input data-role="none" name="d_ip[]" value="<?=$h($d['ip'])?>" placeholder="192.168.1.50"></label>
        <label>Local Key<input data-role="none" name="d_key[]" type="password" value="<?=$h($d['key'])?>" autocomplete="off" onfocus="this.type='text'" onblur="this.type='password'"></label>
        <label>Protokoll
          <select data-role="none" name="d_ver[]">
            <?php foreach (array("3.3", "3.4", "3.5", "3.1") as $v) echo '<option' . ($v == ($d['version'] ?: "3.3") ? ' selected' : '') . '>' . $v . '</option>'; ?>
          </select></label>
        <label title="Für kritische Verbraucher (z. B. Kühlschrank): Ausschalten in der App und durch Loxone wird verhindert, eine ausgeschaltete Dose wird nach 20 s online wieder eingeschaltet.">Modus
          <select data-role="none" name="d_em[]">
            <option value="0"<?=$em ? '' : ' selected'?>>Normal (Schalten)</option>
            <option value="1"<?=$em ? ' selected' : ''?>>Energiemessung (immer ein)</option>
          </select></label>
      </div>
      <details style="margin-top:10px"><summary>Erweitert: Datenpunkte (leer = Standard der Ledvance-Dosen)</summary>
        <div class="f" style="margin-top:8px">
          <label>Schalter (1)<input data-role="none" name="d_sw[]" value="<?=$h($d['dps_switch'])?>" placeholder="1"></label>
          <label>Leistung (19)<input data-role="none" name="d_pw[]" value="<?=$h($d['dps_power'])?>" placeholder="19"></label>
          <label>Spannung (20)<input data-role="none" name="d_vo[]" value="<?=$h($d['dps_voltage'])?>" placeholder="20"></label>
          <label>Strom (18)<input data-role="none" name="d_cu[]" value="<?=$h($d['dps_current'])?>" placeholder="18"></label>
        </div></details>
      <p style="margin:10px 0 0"><button type="button" class="btn del" data-role="none" onclick="this.closest('fieldset').remove()">Steckdose entfernen</button></p>
    </fieldset>
<?php } ?>

<?php if (isset($_GET["err"])) echo '<div class="saved" style="background:#f8d9d6">' . $h($_GET["err"]) . '</div>'; ?>
<?php if (isset($_GET["imported"])) echo '<div class="saved">Konfiguration geladen (' . intval($_GET["imported"]) . ' Steckdose(n)). Der Dienst übernimmt sie automatisch. Die vorherige Konfiguration liegt als <code>localtuya.json.bak</code> im Konfigurationsordner.</div>'; ?>
<?php if (isset($_GET["saved"])) echo '<div class="saved">Gespeichert. Der Dienst übernimmt die Änderungen automatisch (Neustart in wenigen Sekunden), die Topics werden beim MQTT Gateway angemeldet.</div>'; ?>
<form method="post" action="index.php?page=settings" data-ajax="false">
  <input type="hidden" name="action" value="save">
  <fieldset>
    <legend>MQTT</legend>
    <p class="note">Host leer lassen = MQTT-Broker von LoxBerry verwenden (Zugangsdaten werden automatisch gelesen).</p>
    <div class="f">
      <label>Host<input data-role="none" name="mqtt_host" value="<?=$h($ltcfg['mqtt']['host'])?>" placeholder="automatisch"></label>
      <label>Port<input data-role="none" name="mqtt_port" value="<?=$h($ltcfg['mqtt']['port'])?>"></label>
      <label>Benutzer<input data-role="none" name="mqtt_user" value="<?=$h($ltcfg['mqtt']['user'])?>"></label>
      <label>Passwort<input data-role="none" type="password" name="mqtt_pass" value="<?=$h($ltcfg['mqtt']['pass'])?>" autocomplete="off"></label>
      <label>Basis-Topic<input data-role="none" name="mqtt_base" value="<?=$h($ltcfg['mqtt']['basetopic'])?>"></label>
      <label>Abfrageintervall (s)<input data-role="none" name="poll_interval" value="<?=$h($ltcfg['poll_interval'])?>"></label>
      <label title="Erst wenn die Dose so lange (und mindestens 3 Abfragen in Folge) nicht antwortet, wird online=0 gemeldet.">Offline melden nach (s)<input data-role="none" name="offline_secs" value="<?=$h($ltcfg['offline_secs'])?>"></label>
    </div>
  </fieldset>

  <fieldset>
    <legend>Werte an MQTT Gateway / Miniserver melden</legend>
    <p class="note">Standardmäßig ist nichts angehakt. Alle Werte werden immer an den MQTT-Broker gesendet; nur die hier angehakten werden zusätzlich beim MQTT Gateway angemeldet und damit an den Miniserver weitergeleitet. Nicht angehakte Werte werden dort wieder entfernt.</p>
    <div class="f">
      <?php foreach (array("switch" => "Schalter (1/0)", "power" => "Leistung (W)", "voltage" => "Spannung (V)",
                           "current" => "Strom (A)", "energy" => "Energie (kWh)", "online" => "Online (1/0)",
                           "power_min" => "Leistung Min (W)", "power_max" => "Leistung Max (W)",
                           "energy_mode" => "Energiemessung (1/0)") as $k => $lbl) { ?>
      <label style="display:flex;gap:8px;align-items:center;font-size:14px;color:#222">
        <input data-role="none" type="checkbox" name="gw_fields[]" value="<?=$k?>" style="width:auto"<?=in_array($k, $ltcfg['gw_fields']) ? ' checked' : ''?>> <?=$lbl?>
      </label>
      <?php } ?>
    </div>
    <p class="note" style="margin-top:14px"><b>Verbrauchsstatistik</b> (gleitend: Stunde = letzte 60 min, Tag = 24 h, Woche = 7 Tage, Monat = 30 Tage). Ø Leistung in W entspricht dem Verbrauch in Wh pro Stunde.</p>
    <div class="f">
      <?php foreach (LT_PERIODS as $p => $pl) foreach (LT_STATKINDS as $k => $kl) { $f = $k . "_" . $p; ?>
      <label style="display:flex;gap:8px;align-items:center;font-size:14px;color:#222">
        <input data-role="none" type="checkbox" name="gw_fields[]" value="<?=$f?>" style="width:auto"<?=in_array($f, $ltcfg['gw_fields']) ? ' checked' : ''?>> <?=$h($kl[0] . " " . $pl . " (" . $kl[1] . ")")?>
      </label>
      <?php } ?>
    </div>
  </fieldset>

  <p class="note"><b>Modus „Energiemessung“</b> (je Steckdose) für kritische Verbraucher wie Kühlschränke: Die Dose lässt sich weder per Loxone noch über die Statusseite ausschalten. Wird sie in der App (oder am Taster) ausgeschaltet, schaltet das Plugin sie wieder ein, sobald sie länger als 20 s online ist. Die Befehle <code>off</code>/<code>toggle</code> bleiben gültig, schalten aber nicht aus.</p>
  <p class="note"><b>Device ID und Local Key</b> für LEDVANCE-Steckdosen ermitteln: Anleitung und Links in der <a href="https://github.com/Hofmanju/LoxBerry-Plugin-localtuya#local-key-und-device-id-ermitteln" target="_blank" rel="noopener">Beschreibung auf GitHub</a>. IP-Adresse, Device ID und Protokoll zeigt <code>python3 -m tinytuya scan</code> im LoxBerry-Terminal.</p>
  <div id="devs"><?php foreach ($rows as $d) lt_dev_form($d, $h); ?></div>
  <template id="tpl"><?php lt_dev_form($blank, $h); ?></template>
  <p>
    <button type="button" class="btn sec" data-role="none" onclick="document.getElementById('devs').appendChild(document.getElementById('tpl').content.cloneNode(true))">+ Steckdose hinzufügen</button>
    <button type="submit" class="btn" data-role="none">Speichern</button>
  </p>
</form>

<fieldset>
  <legend>Logging</legend>
  <?php $ll = lt_loglevel(); ?>
  <p class="note">Aktuelles Loglevel: <b><?=$ll >= 0 ? $ll . " – " . $h(LT_LOGLEVEL_NAMES[$ll] ?? "?") : "unbekannt (Standard: 6 – Info)"?></b>.
  Das Loglevel stellst du in der LoxBerry-<b>Plugin-Verwaltung</b> bei „Local Tuya“ ein (0 Notfall … 3 Fehler, 4 Warnung, 5 OK, 6 Info, 7 Debug). Der Dienst übernimmt eine Änderung innerhalb von 30 s ohne Neustart.</p>
</fieldset>

<fieldset>
  <legend>Konfiguration sichern / laden</legend>
  <p class="note">Die Sicherung enthält alle Steckdosen inklusive Local Keys und das MQTT-Passwort – bitte sicher aufbewahren. Energiezähler und Leistung Min/Max sind nicht enthalten.</p>
  <p><a class="btn" data-role="none" data-ajax="false" href="index.php?page=settings&amp;export=1" style="text-decoration:none">Konfiguration herunterladen</a></p>
  <form method="post" action="index.php?page=settings" enctype="multipart/form-data" data-ajax="false" onsubmit="return confirm('Aktuelle Konfiguration durch die Datei ersetzen?')">
    <input type="hidden" name="action" value="import">
    <div class="f" style="align-items:end">
      <label>Sicherung laden (.json)<input data-role="none" type="file" name="cfgfile" accept=".json,application/json" required></label>
      <div><button type="submit" class="btn sec" data-role="none">Laden</button></div>
    </div>
  </form>
</fieldset>

<fieldset>
  <legend>Verwendung</legend>
  <ul>
    <li>MQTT-Status: <code><?=$h($ltcfg['mqtt']['basetopic'])?>/&lt;Name&gt;/switch</code> (1/0), <code>state</code> (ON/OFF), <code>power</code> (W), <code>power_min</code> / <code>power_max</code> (W), <code>voltage</code> (V), <code>current</code> (A), <code>energy</code> (kWh), <code>online</code>, <code>energy_mode</code> (1 = Energiemessung)</li>
    <li>Verbrauchsstatistik: <code>avg_power_h|d|w|m</code> (Ø Leistung in W), <code>energy_h|d|w|m</code> (Energie im Zeitraum in kWh), <code>on_h|d|w|m</code> (Einschaltdauer in %) – h = letzte 60 min, d = 24 h, w = 7 Tage, m = 30 Tage, jeweils gleitend. Gezählt wird nur die Zeit, in der die Dose erreichbar war.</li>
    <li>MQTT-Befehl: <code><?=$h($ltcfg['mqtt']['basetopic'])?>/&lt;Name&gt;/cmd</code> mit <code>on</code>, <code>off</code>, <code>toggle</code> (auch 1/0), <code>reset_power</code>, <code>reset_energy</code>, <code>reset_stats</code></li>
    <li>HTTP (virtueller Ausgang): <code>/admin/plugins/<?=$h(LBPPLUGINDIR)?>/control.php?name=&lt;Name&gt;&amp;cmd=on|off|toggle|status|reset_energy|reset_power|reset_stats</code></li>
    <li>Energiemessung: <code>off</code> und <code>toggle</code> schalten nicht aus; die HTTP-Antwort enthält dann <code>"blocked": true</code>. Status und JSON enthalten das Flag <code>energy_mode</code>.</li>
    <li>MQTT Gateway v2 verarbeitet nur exakt gelistete Topics. Das Plugin trägt sie beim Start und nach jedem Speichern selbst in die Gateway-Subscriptions ein (kein Wildcard nötig).</li>
    <li>Energie wird vom Plugin aus der Leistung aufsummiert und bleibt über Neustarts erhalten.</li>
    <li>Leistung Min/Max: kleinster und größter gemessener Wert, solange die Dose eingeschaltet ist (ausgeschaltet zählt nicht). Bleibt über Neustarts und Updates erhalten, bis er zurückgesetzt wird.</li>
    <li><code>online</code> wird erst 0, wenn die Dose mindestens 3 Abfragen in Folge und so lange wie unter „Offline melden nach“ eingestellt (Standard 60 s) nicht geantwortet hat. Einzelne Aussetzer (Dose kurz durch App/Cloud belegt) ändern den Wert nicht.</li>
    <li>Alle Werte werden nur gesendet, wenn sie sich ändern (retained). Auch mit „Noncached“ im MQTT Gateway kommt <code>switch</code> oder <code>online</code> deshalb nur bei einer echten Änderung beim Miniserver an.</li>
    <li>Messwerte gehen erst ab einer Mindeständerung zum zuletzt gesendeten Wert raus: Leistung 1 W, Energie 0,5 Wh, Spannung 0,1 V, Strom 0,01 A (Wechsel auf/von 0 immer). Die Statusseite zeigt weiter die genauen Werte.</li>
    <li>Jede Steckdose hat einen eigenen Ablauf im Dienst: eine hängende oder nicht erreichbare Dose blockiert die anderen nicht. Befehle an eine Dose, die offline ist, werden sofort abgelehnt.</li>
    <li>Watchdog: hängt eine Abfrage oder ein Schaltbefehl länger als 90 s, startet sich der Dienst selbst neu (höchstens alle 10 min). Zusätzlich prüft LoxBerry alle 5 min, ob der Dienst läuft und reagiert, und startet ihn sonst neu.</li>
  </ul>
</fieldset>

<?php } elseif ($page === "help") {
    $host = preg_replace('/:\d+$/', '', $_SERVER["HTTP_HOST"] ?? "LOXBERRY-IP");
    $port = intval($_SERVER["SERVER_PORT"] ?? 80);
    $hostport = ($port && $port != 80) ? "$host:$port" : $host;
    $gen = @json_decode(@file_get_contents(LBHOMEDIR . "/config/system/general.json"), true);
    $udpport = intval($gen["Mqtt"]["Udpinport"] ?? 11884) ?: 11884;
    $base = $ltcfg["mqtt"]["basetopic"];
    $names = array();
    foreach ($ltcfg["devices"] as $d) $names[] = $d["name"];
    if (!count($names)) $names = array("Steckdose1");
    $ctl = "/admin/plugins/" . LBPPLUGINDIR . "/control.php";
    function lt_code($text, $h) {
        echo '<div style="position:relative"><pre>' . $h($text) . '</pre>'
           . '<button type="button" class="btn sec" data-role="none" style="position:absolute;top:6px;right:6px;padding:3px 10px;font-size:12px" onclick="ltCopy(this)">Kopieren</button></div>';
    }
?>
<script>
function ltCopy(b) {
  var t = b.parentNode.querySelector("pre").textContent;
  function done() { var o = b.textContent; b.textContent = "Kopiert"; setTimeout(function () { b.textContent = o; }, 1200); }
  if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(t).then(done); return; }
  var a = document.createElement("textarea"); a.value = t; document.body.appendChild(a); a.select();
  try { document.execCommand("copy"); done(); } catch (e) {} document.body.removeChild(a);
}
function ltTest(name, cmd, out) {
  out.textContent = "…";
  fetch("control.php?name=" + encodeURIComponent(name) + "&cmd=" + cmd, { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (j) { delete j.dps; out.textContent = JSON.stringify(j); })
    .catch(function (e) { out.textContent = "Fehler: " + e; });
}
</script>

<fieldset>
  <legend>Kurz erklärt</legend>
  <p class="note">Das Plugin steuert die Steckdosen lokal. Loxone kann sie auf zwei Wegen ein- und ausschalten. <b>Variante A (HTTP)</b> ist am einfachsten und braucht nur einen virtuellen Ausgang. <b>Variante B (UDP/MQTT)</b> geht über den MQTT Gateway. Die Rückmeldung (Ist-Zustand, Leistung usw.) kommt über den MQTT Gateway zurück.</p>
  <p class="note">Die folgenden Beispiele enthalten bereits deine Steckdosen und die Adresse dieses LoxBerry.</p>
</fieldset>

<fieldset>
  <legend>Variante A – virtueller Ausgang per HTTP</legend>
  <p class="note"><b>1.</b> In Loxone Config unter <i>Peripherie</i> einen <b>Virtuellen Ausgang</b> anlegen und als Adresse eintragen (Benutzer und Passwort sind die Zugangsdaten deines LoxBerry; Sonderzeichen im Passwort URL-kodieren):</p>
  <?php lt_code("http://BENUTZER:PASSWORT@" . $hostport, $h); ?>
  <p class="note"><b>2.</b> Am virtuellen Ausgang einen <b>Virtuellen Ausgang Befehl</b> hinzufügen, <i>„Verwende als Digitalausgang“</i> aktivieren und eintragen:</p>
  <?php foreach ($names as $n) { ?>
    <p class="note" style="margin-bottom:2px"><b><?=$h($n)?></b></p>
    <p class="note" style="margin:2px 0">Befehl bei EIN:</p><?php lt_code($ctl . "?name=" . $n . "&cmd=on", $h); ?>
    <p class="note" style="margin:2px 0">Befehl bei AUS:</p><?php lt_code($ctl . "?name=" . $n . "&cmd=off", $h); ?>
  <?php } ?>
  <p class="note"><b>3.</b> Den Befehl mit dem Ausgang eines Schalters, Tasters oder Zeitprogramms verbinden. Für einen Taster, der bei jedem Druck umschaltet, kannst du <code>&amp;cmd=toggle</code> als Befehl bei EIN verwenden (Befehl bei AUS leer lassen).</p>
  <p class="note">Weitere Befehle: <code>cmd=status</code> (Zustand abfragen), <code>cmd=reset_energy</code> (Energiezähler zurücksetzen), <code>cmd=reset_power</code> (Leistung Min/Max zurücksetzen) und <code>cmd=reset_stats</code> (Verbrauchsstatistik löschen).</p>
</fieldset>

<fieldset>
  <legend>Variante B – UDP über den MQTT Gateway</legend>
  <p class="note"><b>1.</b> Virtuellen Ausgang anlegen, Adresse:</p>
  <?php lt_code("/dev/udp/" . $host . "/" . $udpport, $h); ?>
  <p class="note"><b>2.</b> Befehle (wieder mit „Verwende als Digitalausgang“):</p>
  <?php foreach ($names as $n) { ?>
    <p class="note" style="margin-bottom:2px"><b><?=$h($n)?></b></p>
    <p class="note" style="margin:2px 0">Befehl bei EIN:</p><?php lt_code("publish " . $base . "/" . $n . "/cmd on", $h); ?>
    <p class="note" style="margin:2px 0">Befehl bei AUS:</p><?php lt_code("publish " . $base . "/" . $n . "/cmd off", $h); ?>
  <?php } ?>
  <p class="note">Alternativ mit einem Analogwert: <code>publish <?=$h($base)?>/&lt;Name&gt;/cmd &lt;v&gt;</code> – 1 schaltet ein, 0 aus, <code>toggle</code> schaltet um. <code>reset_power</code> setzt Leistung Min/Max zurück.</p>
</fieldset>

<fieldset>
  <legend>Modus Energiemessung (z. B. Kühlschrank)</legend>
  <p class="note">Unter <i>Einstellungen</i> bei der Steckdose „Modus: Energiemessung“ wählen. Danach gilt:</p>
  <ul>
    <li>Ausschalten per Loxone (HTTP oder MQTT) und über die Statusseite ist gesperrt. Die Befehle in Loxone musst du nicht ändern: <code>off</code> und <code>toggle</code> werden angenommen, schalten aber nicht aus (HTTP-Antwort mit <code>"blocked": true</code>).</li>
    <li>Die Dose lässt sich in der App weiterhin ausschalten (das kann das Plugin nicht verhindern). Ist sie aus und länger als 20 s online, schaltet das Plugin sie wieder ein – auch nach einem Stromausfall, falls die Dose ausgeschaltet startet.</li>
    <li>Der Wert <code>energy_mode</code> (1/0) steht im Status, im JSON-Topic und kann an den Miniserver gemeldet werden.</li>
  </ul>
</fieldset>

<fieldset>
  <legend>Rückmeldung nach Loxone (Ist-Zustand, Leistung, Energie)</legend>
  <p class="note"><b>1.</b> Unter <i>Einstellungen</i> die gewünschten Werte (z. B. Schalter, Leistung, Energie) bei „Werte an MQTT Gateway / Miniserver melden“ anhaken und speichern.</p>
  <p class="note"><b>2.</b> Im Miniserver passende <b>virtuelle Eingänge</b> anlegen. Der Gateway sendet je nach seiner Einstellung per HTTP (Name des virtuellen Eingangs) oder per UDP (Befehlserkennung):</p>
  <?php foreach ($names as $n) {
      $vi = str_replace("/", "_", $base . "/" . $n);
      lt_code("Wert            HTTP-Eingang (Name)            UDP-Befehlserkennung\n"
            . "Schalter        " . $vi . "_switch        " . $base . "/" . $n . "/switch=\\v\n"
            . "Leistung        " . $vi . "_power         " . $base . "/" . $n . "/power=\\v\n"
            . "Leistung Min    " . $vi . "_power_min     " . $base . "/" . $n . "/power_min=\\v\n"
            . "Leistung Max    " . $vi . "_power_max     " . $base . "/" . $n . "/power_max=\\v\n"
            . "Energie         " . $vi . "_energy        " . $base . "/" . $n . "/energy=\\v\n"
            . "Energiemessung  " . $vi . "_energy_mode   " . $base . "/" . $n . "/energy_mode=\\v\n"
            . "Ø Leistung Tag  " . $vi . "_avg_power_d   " . $base . "/" . $n . "/avg_power_d=\\v\n"
            . "Energie Woche   " . $vi . "_energy_w      " . $base . "/" . $n . "/energy_w=\\v\n"
            . "Ein-% Monat     " . $vi . "_on_m          " . $base . "/" . $n . "/on_m=\\v", $h);
  } ?>
  <p class="note">Für die Statistik gilt dasselbe Schema für alle Zeiträume: <code>avg_power_h</code>, <code>_d</code>, <code>_w</code>, <code>_m</code>, ebenso <code>energy_…</code> und <code>on_…</code>.</p>
  <p class="note">Schalter, Online und Energiemessung sind 1 oder 0, Leistung (auch Min/Max und Ø) in W, Spannung in V, Strom in A, Energie in kWh, Einschaltdauer in %. Den Eingang <i>Schalter</i> kannst du als Rückmeldung für die Anzeige im Loxone-Schalter nutzen.</p>
</fieldset>

<fieldset>
  <legend>Funktion testen</legend>
  <p class="note">Vor der Einrichtung in Loxone kannst du hier prüfen, ob das Schalten klappt:</p>
  <?php foreach ($names as $n) { ?>
  <p style="margin:6px 0">
    <b><?=$h($n)?></b>&nbsp;
    <button type="button" class="btn" data-role="none" onclick="ltTest(<?=$h(json_encode($n))?>, 'on', document.getElementById('res_<?=$h($n)?>'))">Ein</button>
    <button type="button" class="btn sec" data-role="none" onclick="ltTest(<?=$h(json_encode($n))?>, 'off', document.getElementById('res_<?=$h($n)?>'))">Aus</button>
    <code id="res_<?=$h($n)?>"></code>
  </p>
  <?php } ?>
  <p class="note">Ein Aufruf im Browser (nach Anmeldung am LoxBerry) funktioniert genauso: <code>http://<?=$h($hostport)?><?=$h($ctl)?>?name=<?=$h($names[0])?>&amp;cmd=on</code>. Die Antwort enthält <code>"ok": true</code>, wenn die Steckdose geschaltet hat.</p>
</fieldset>

<fieldset>
  <legend>Wenn es nicht klappt</legend>
  <ul>
    <li><b>„Dienst läuft nicht“:</b> Auf der Status-Seite „Dienst starten“ klicken, danach im Log nachsehen. LoxBerry startet den Dienst außerdem alle 5 min selbst, wenn er nicht läuft oder nicht mehr reagiert.</li>
    <li><b>Mehr Details im Log:</b> In der LoxBerry-Plugin-Verwaltung das Loglevel von „Local Tuya“ auf 7 (Debug) stellen. Danach stehen auch Rohdaten und Befehle im Log. Später wieder zurückstellen.</li>
    <li><b>„Network Error: Unable to Connect“ / „Steckdose offline“:</b> Die Dose ist nicht erreichbar oder hat bereits eine Verbindung. Smart-Life-/Ledvance-App schließen, feste IP prüfen. Antwortet die Dose trotz Ping nicht, hilft meist kurzes Aus- und Einstecken.</li>
    <li><b>„Watchdog-Neustart“ auf der Statusseite:</b> Eine Abfrage oder ein Schaltbefehl hing länger als 90 s, der Dienst hat sich deshalb neu gestartet. Im Log steht davor, welche Dose betroffen war, mit Stacktrace.</li>
    <li><b>Diagnose bei Hängern:</b> <code>kill -USR1 &lt;PID&gt;</code> (PID steht in <code>status.json</code>) schreibt alle Threads mit Stacktrace ins Log und nach <code>threads.log</code>. Stündlich steht außerdem ein „Lebenszeichen“ mit Laufzeit, Threads und Zählern im Log.</li>
    <li><b>Der MQTT Gateway bietet gelöschte Topics weiter an:</b> Er bekommt sie vom MQTT-Finder, der gesehene Topics bis zu 7 Tage behält. Das Plugin setzt den Finder nach dem Entfernen alter Topics automatisch zurück. Danach die Gateway-Seite neu laden.</li>
    <li><b>HTTP 401:</b> Benutzer oder Passwort in der Adresse des virtuellen Ausgangs stimmen nicht.</li>
    <li><b>Schalten klappt, Rückmeldung fehlt:</b> Wert unter Einstellungen anhaken und im MQTT Gateway prüfen, ob das Topic <code><?=$h($base)?>/&lt;Name&gt;/switch</code> ankommt.</li>
  </ul>
</fieldset>

<?php } else { // log
    $lines = array();
    foreach (array("localtuya.log", "daemon.log") as $f) {
        $p = LBPLOGDIR . "/" . $f;
        if (is_readable($p)) {
            $t = array_slice(file($p, FILE_IGNORE_NEW_LINES), -150);
            $lines[] = "=== $f ===";
            $lines = array_merge($lines, $t);
        }
    }
    $ll = lt_loglevel();
?>
<p class="note">Letzte Einträge. Loglevel: <b><?=$ll >= 0 ? $ll . " – " . $h(LT_LOGLEVEL_NAMES[$ll] ?? "?") : "unbekannt"?></b> (einstellbar in der LoxBerry-Plugin-Verwaltung). <a href="index.php?page=log" data-ajax="false">Aktualisieren</a></p>
<pre class="log"><?php
    if (!count($lines)) echo "Noch kein Log vorhanden.";
    foreach ($lines as $l) {
        // Zeilen nach LoxBerry-Kennung (<INFO>, <WARNING> ...) einfaerben
        $cls = "";
        if (strpos($l, "=== ") === 0) $cls = "l-head";
        elseif (preg_match('/<(DEBUG|INFO|OK|WARNING|ERROR|CRITICAL|ALERT|EMERGE)>/', $l, $m)) $cls = "l-" . $m[1];
        echo '<span class="' . $cls . '">' . $h($l) . "</span>\n";
    }
?></pre>
<?php } ?>
</div>
<?php LBWeb::lbfooter(); ?>
