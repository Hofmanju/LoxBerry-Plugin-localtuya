<?php
// Liefert den aktuellen Zustand aller Steckdosen als JSON (liest die Status-Datei des Dienstes).
require_once __DIR__ . "/lt_common.php";
header("Content-Type: application/json");
header("Cache-Control: no-store");

$st = lt_status();
if ($st === null) {
    $st = array("running" => false, "installed_version" => lt_installed_version(),
                "switch_ok" => false, "switch_msg" => "Dienst läuft nicht");
}
$st["now"] = time();
if (isset($st["updated"])) $st["age"] = time() - intval($st["updated"]);
echo json_encode($st);
