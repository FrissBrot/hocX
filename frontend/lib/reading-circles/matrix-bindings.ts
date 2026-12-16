"use client";

import { useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import type { MatrixCircleBinding } from "@/types/api";

/**
 * Lesekreise aus Matrizen (1.17, L4): gebundene Matrix-Zeilen eines Protokolls (nur Kreisnamen) für das
 * Kennzeichen im Editor. Ein Abruf je Protokoll; ohne Matrix-Blöcke oder nur lesend kein Abruf.
 * Liefert Block-ID → Zeilen-ID → Bindungen.
 */
export type MatrixBindingMap = Record<string, Record<string, MatrixCircleBinding[]>>;

export function groupMatrixBindings(bindings: MatrixCircleBinding[]): MatrixBindingMap {
  const map: MatrixBindingMap = {};
  for (const binding of bindings) {
    if (!binding.block_id) continue;
    const rows = (map[binding.block_id] ??= {});
    (rows[binding.row_id] ??= []).push(binding);
  }
  return map;
}

export function useMatrixCircleBindings(protocolId: string, enabled: boolean): MatrixBindingMap {
  const [map, setMap] = useState<MatrixBindingMap>({});
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    browserApiFetch<MatrixCircleBinding[]>(`/api/protocols/${protocolId}/matrix-circle-bindings`)
      .then((rows) => { if (alive) setMap(groupMatrixBindings(rows)); })
      .catch(() => { /* Kennzeichen ist Komfort; der Server schützt die Zeile ohnehin */ });
    return () => { alive = false; };
  }, [protocolId, enabled]);
  return map;
}

/** Fehlercodes des Zeilenschutzes, die der Editor übersetzt anzeigt. */
export const MATRIX_ROW_ERROR_CODES = ["matrix_bound_mfa_required", "circle_self_enrollment"] as const;
