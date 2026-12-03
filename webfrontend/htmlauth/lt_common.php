<?php
// Gemeinsame Hilfsfunktionen (Status lesen, Version, Loglevel, Schalt-Freigabe)
require_once "loxberry_system.php";

function lt_installed_version() {
    $p = @LBSystem::plugindata();
    return is_array($p) ? strval($p["PLUGINDB_VERSION"] ?? "") : "";
}

// Loglevel des Plugins aus der LoxBerry-Pluginverwaltung (0 Notfall ... 7 Debug), -1 = unbekannt
function lt_loglevel() {
    $p = @LBSystem::plugindata();
    $l = is_array($p) ? ($p["PLUGINDB_LOGLEVEL"] ?? "") : "";
    return ($l === "" || $l === null) ? -1 : intval($l);
}

const LT_LOGLEVEL_NAMES = array(0 => "Notfall", 1 => "Alarm", 2 => "Kritisch", 3 => "Fehler",
                                4 => "Warnung", 5 => "OK", 6 => "Info", 7 => "Debug");

// Liefert den Dienststatus inkl. Freigabe zum Schalten (switch_ok) oder null, wenn es noch keinen gibt.
function lt_status() {
    $st = @json_decode(@file_get_contents(LBPDATADIR . "/status.json"), true);
    if (!is_array($st)) return null;
    $pid = intval($st["pid"] ?? 0);
    $st["running"] = (time() - intval($st["updated"] ?? 0) < 15 && $pid > 0 && file_exists("/proc/$pid"));
    $inst = lt_installed_version();
    $st["installed_version"] = $inst;
    $st["version_ok"] = ($inst === "" || strval($st["version"] ?? "") === $inst);
    $st["switch_ok"] = $st["running"] && !empty($st["ready"]) && $st["version_ok"];
    $st["switch_msg"] = "";
    if (!$st["running"]) {
        $st["switch_msg"] = "Dienst läuft nicht";
    } elseif (!$st["version_ok"]) {
        $st["switch_msg"] = "Dienst läuft noch mit Version " . ($st["version"] ?? "?") . ", installiert ist " . $inst . " – bitte Dienst neu starten";
    } elseif (empty($st["ready"])) {
        $st["switch_msg"] = "Dienst startet noch – Schalten ist vorübergehend gesperrt";
    }
    return $st;
}
