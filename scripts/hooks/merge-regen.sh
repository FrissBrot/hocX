#!/usr/bin/env bash
# Git-Merge-Treiber «regen» fuer generierte Dateien (siehe .gitattributes): behaelt «ours» (die Datei
# im Arbeitsbaum bleibt unveraendert) und meldet sich nie als Konflikt. Aufruf durch git:
#   merge-regen.sh %A %P      (%A = unsere Version, wird als Ergebnis uebernommen; %P = Pfad)
echo "generierte Datei ${2:-?}: 'ours' uebernommen - nach dem Merge ./scripts/regen-all.sh ausfuehren und das Ergebnis committen" >&2
exit 0
