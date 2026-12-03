<?php
// Steuer-Schnittstelle (HTTP, z. B. fuer Loxone virtuelle Ausgaenge):
//   control.php?name=<Name>&cmd=on|off|toggle|status|reset_energy|reset_power|reset_stats
//   control.php?cmd=daemon_start
// Befehle laufen ueber den Dienst, damit nie zwei Verbindungen zur Dose offen sind.
// Energiemessung: off/toggle bleiben gueltige Befehle, die Dose wird aber nicht ausgeschaltet
// (Antwort mit "blocked": true).
require_once __DIR__ . "/lt_common.php";
header("Content-Type: application/json");
header("Cache-Control: no-store");

function lt_out($a, $code = 200) { http_response_code($code); echo json_encode($a); exit; }

$cmd = $_REQUEST["cmd"] ?? "status";
$name = $_REQUEST["name"] ?? "";
$py = LBPBINDIR . "/localtuya.py";

if ($cmd === "daemon_start") {
    $st = lt_status();
    if ($st && $st["running"]) lt_out(array("ok" => true, "info" => "laeuft bereits"));
    @mkdir(LBPLOGDIR, 0775, true);
    @mkdir(LBPDATADIR, 0775, true);
    exec("setsid nohup python3 " . escapeshellarg($py) . " daemon >> " . escapeshellarg(LBPLOGDIR . "/daemon.log") . " 2>&1 &");
    lt_out(array("ok" => true, "info" => "gestartet"));
}

if ($cmd === "finder_reset") {
    // MQTT-Finder vergisst alte Topics (Gateway-Oberflaeche bietet sie sonst bis zu 7 Tage lang an)
    $o = @json_decode(shell_exec("python3 " . escapeshellarg($py) . " finder-reset 2>/dev/null"), true);
    if (!is_array($o)) lt_out(array("ok" => false, "error" => "Zuruecksetzen fehlgeschlagen"), 500);
    lt_out($o);
}

if ($cmd === "gateway_sync") {
    // Gateway-Anmeldung sofort abgleichen (meldet an, entfernt veraltete Eintraege)
    $o = @json_decode(shell_exec("python3 " . escapeshellarg($py) . " register 2>/dev/null"), true);
    if (!is_array($o)) lt_out(array("ok" => false, "error" => "Abgleich fehlgeschlagen"), 500);
    lt_out(array("ok" => $o["error"] === "") + $o);
}

// Befehle, die nicht schalten (auch waehrend der Startsperre erlaubt)
const LT_RESET_CMDS = array("reset_energy", "reset_power", "reset_stats");

if (!preg_match('/^[A-Za-z0-9_-]+$/', $name) ||
    !in_array($cmd, array_merge(array("on", "off", "toggle", "status"), LT_RESET_CMDS))) {
    lt_out(array("ok" => false, "error" => "ungueltige Parameter"), 400);
}

$st = lt_status();
if (!$st || !$st["running"]) lt_out(array("ok" => false, "error" => "Dienst laeuft nicht"), 503);

function lt_device($st, $name) {
    foreach ($st["devices"] as $d) if ($d["name"] === $name) return $d;
    return null;
}
function lt_clean($dev) { unset($dev["blocked_id"], $dev["cmd_ack"]); return $dev; }
$dev = lt_device($st, $name);
if (!$dev) lt_out(array("ok" => false, "error" => "unbekanntes Geraet"), 404);
if ($cmd === "status") lt_out(array("ok" => (bool)($dev["online"] ?? false)) + lt_clean($dev));
// Schalten ist gesperrt, solange der Dienst nicht stabil laeuft (z. B. nach Start/Update)
if (in_array($cmd, array("on", "off", "toggle")) && !$st["switch_ok"]) {
    lt_out(array("ok" => false, "locked" => true, "error" => $st["switch_msg"]), 503);
}
// Nicht erreichbare Dose: sofort antworten (der Dienst lehnt den Befehl ohnehin ab)
if (in_array($cmd, array("on", "off", "toggle")) && empty($dev["online"])) {
    lt_out(array("ok" => false, "error" => "Steckdose offline - Befehl nicht ausgefuehrt") + lt_clean($dev), 503);
}

$dir = LBPDATADIR . "/cmd";
@mkdir($dir, 0775, true);
$tmp = "$dir/" . uniqid("c", true) . ".tmp";
$cid = uniqid("", true);
file_put_contents($tmp, json_encode(array("name" => $name, "cmd" => $cmd, "id" => $cid)));
rename($tmp, substr($tmp, 0, -4) . ".cmd");

// Auf die Quittung des Dienstes warten (max. 15 s)
for ($i = 0; $i < 300; $i++) {
    usleep(50000);
    $st = lt_status();
    $dev = $st ? lt_device($st, $name) : null;
    if (!$dev) continue;
    // erst antworten, wenn der Dienst DIESEN Befehl quittiert hat (nicht bei irgendeiner anderen Aktualisierung)
    $ack = $dev["cmd_ack"][$cid] ?? null;
    if ($ack === null && ($dev["cmd_id"] ?? "") === $cid) {   // Dienst bis 0.3.9 (ohne Quittungsliste)
        $ack = array("error" => "", "blocked" => ($dev["blocked_id"] ?? "") === $cid);
    }
    if ($ack === null) continue;
    $dev = lt_clean($dev);
    if (!empty($ack["blocked"])) {
        // Energiemessung: Ausschalten verhindert, Dose ist (wieder) eingeschaltet
        lt_out(array("ok" => false, "blocked" => true) + $dev + array("info" => "Ausschalten gesperrt (Energiemessung)"));
    }
    if (!empty($ack["error"])) lt_out(array("ok" => false, "error" => $ack["error"]) + $dev);
    $ok = in_array($cmd, LT_RESET_CMDS) ? true : ((bool)$dev["online"] && empty($dev["error"]));
    lt_out(array("ok" => $ok) + $dev);
}
lt_out(array("ok" => false, "error" => "Zeitueberschreitung"), 504);
