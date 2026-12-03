#!/bin/bash
# Laeuft als root nach der Installation: Python-Bibliothek tinytuya bereitstellen.
# paho-mqtt kommt per apt (dpkg/apt) und wird hier bewusst nicht angefasst.
if python3 -c "import tinytuya" 2>/dev/null; then
    echo "<OK> tinytuya ist bereits installiert"
    exit 0
fi
PIPOPT=""
pip3 install --help 2>/dev/null | grep -q break-system-packages && PIPOPT="--break-system-packages"
pip3 install $PIPOPT tinytuya || echo "<WARNING> tinytuya konnte nicht installiert werden"
exit 0
