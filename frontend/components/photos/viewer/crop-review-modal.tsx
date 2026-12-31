"use client";

import "@/app/styles/crop-review.css";

// «Zuschnitt prüfen» (1.19, Design Nr. 86): Original und zugeschnittene Fassung nebeneinander,
// «Verwerfen», «Nachjustieren» und «Annehmen». Beim Nachjustieren liegen vier Griffe auf den Ecken
// (ziehen oder per Pfeiltasten schieben, Umschalt = grosse Schritte). Nicht-destruktiv: das Original
// bleibt immer, hocX liest den Text danach neu. Ecken relativ zur Bildgrösse 0..1, im Uhrzeigersinn
// ab oben links (DocumentCropRead).
import { type KeyboardEvent, type PointerEvent, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import type { DocumentCrop } from "@/types/api";

type Corner = [number, number];
const FULL: Corner[] = [[0, 0], [1, 0], [1, 1], [0, 1]];
const CORNER_KEYS = ["topLeft", "topRight", "bottomRight", "bottomLeft"] as const;
// Unter dieser Sicherheit sagt der Dialog, dass die Ränder schwer zu erkennen waren
const UNSURE_BELOW = 0.6;
const STEP = 0.01;
const BIG_STEP = 0.05;

function clamp(value: number): number {
  return Math.min(1, Math.max(0, value));
}

function toCorners(value: number[][] | null): Corner[] {
  if (!value || value.length !== 4) return FULL.map((corner) => [...corner] as Corner);
  return value.map((point) => [clamp(point[0] ?? 0), clamp(point[1] ?? 0)] as Corner);
}

export function CropReviewModal({
  crop,
  imageUrl,
  previewUrl,
  name,
  busy,
  onDecide,
  onClose,
}: {
  crop: DocumentCrop;
  /** Bild in Anzeigegrösse (ausgerichtet), Grundlage für die Griffe. */
  imageUrl: string | null;
  previewUrl: string | null;
  name: string;
  busy: boolean;
  onDecide: (action: "accept" | "reject" | "adjust", corners?: number[][]) => void;
  onClose: () => void;
}) {
  const t = useTranslations("photos.viewer.crop");
  const [mode, setMode] = useState<"review" | "adjust">("review");
  const [corners, setCorners] = useState<Corner[]>(() => toCorners(crop.corners));
  const stageRef = useRef<HTMLDivElement>(null);
  const dragging = useRef<number | null>(null);
  const unsure = crop.confidence !== null && crop.confidence < UNSURE_BELOW;

  function move(index: number, next: Corner) {
    setCorners((current) => current.map((corner, position) => (position === index ? [clamp(next[0]), clamp(next[1])] : corner)));
  }

  function onHandleKey(index: number, event: KeyboardEvent<HTMLButtonElement>) {
    const step = event.shiftKey ? BIG_STEP : STEP;
    const [x, y] = corners[index];
    const delta: Record<string, Corner> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const change = delta[event.key];
    if (!change) return;
    event.preventDefault();
    move(index, [x + change[0], y + change[1]]);
  }

  function pointerToCorner(event: PointerEvent<HTMLElement>): Corner | null {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return null;
    return [(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height];
  }

  const polygon = corners.map(([x, y]) => `${x * 100},${y * 100}`).join(" ");
  const computing = crop.processing || (!crop.preview_url && crop.status === "proposed");

  const footer =
    mode === "adjust" ? (
      <div className="modal-footer-actions">
          <button type="button" className="button-ghost" onClick={() => { setCorners(toCorners(crop.corners)); setMode("review"); }} disabled={busy}>{t("cancel")}</button>
          <button type="button" className="button-primary" onClick={() => onDecide("adjust", corners)} disabled={busy}>{t("apply")}</button>
      </div>
    ) : (
      <div className="modal-footer-actions">
          <button type="button" className="button-ghost" onClick={() => onDecide("reject")} disabled={busy || computing}>{computing ? t("skip") : t("reject")}</button>
          {imageUrl && !computing ? (
            <button type="button" className="button-secondary" onClick={() => setMode("adjust")} disabled={busy}>{t("adjust")}</button>
          ) : null}
          <button type="button" className="button-primary" onClick={() => onDecide("accept")} disabled={busy || computing}>{t("accept")}</button>
      </div>
    );

  return (
    <Modal open title={mode === "adjust" ? t("adjustTitle") : t("reviewTitle")} description={name} onClose={onClose} size="wide" className="crop-review-modal"
      footerStart={<span className="muted">{t("originalStays")}</span>} footer={footer}>
      {computing ? (
        <div className="crop-review-computing" role="status">
          <span className="crop-review-spinner" aria-hidden="true" />
          <strong>{t("computingTitle")}</strong>
          <span className="muted">{t("computingText")}</span>
        </div>
      ) : mode === "review" ? (
        <>
          {unsure ? <p className="crop-review-unsure" role="status">{t("unsure")}</p> : null}
          <div className="crop-review-compare">
            <figure className="crop-review-figure">
              <figcaption>{t("original")}</figcaption>
              <div className="crop-review-shot">
                {imageUrl ? (
                  <div className="crop-review-stage">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={imageUrl} alt={t("originalAlt", { name })} />
                    <svg className="crop-review-outline" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                      <polygon points={polygon} />
                    </svg>
                  </div>
                ) : null}
              </div>
            </figure>
            <figure className="crop-review-figure">
              <figcaption>{t("cropped")}</figcaption>
              <div className="crop-review-shot">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                {previewUrl ? <img src={previewUrl} alt={t("previewAlt")} /> : null}
              </div>
            </figure>
          </div>
        </>
      ) : (
        <>
          <div className="crop-review-shot crop-review-edit">
            <div
              className="crop-review-stage"
              ref={stageRef}
              onPointerMove={(event) => {
                if (dragging.current === null) return;
                const next = pointerToCorner(event);
                if (next) move(dragging.current, next);
              }}
              onPointerUp={() => { dragging.current = null; }}
              onPointerCancel={() => { dragging.current = null; }}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              {imageUrl ? <img src={imageUrl} alt={t("originalAlt", { name })} draggable={false} /> : null}
              <svg className="crop-review-outline" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                <polygon points={polygon} />
              </svg>
              {corners.map(([x, y], index) => (
                <button
                  key={CORNER_KEYS[index]}
                  type="button"
                  className="crop-review-handle"
                  style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
                  aria-label={t(`corner.${CORNER_KEYS[index]}`)}
                  aria-describedby="crop-review-keys"
                  onKeyDown={(event) => onHandleKey(index, event)}
                  onPointerDown={(event) => {
                    event.currentTarget.setPointerCapture?.(event.pointerId);
                    dragging.current = index;
                  }}
                  onPointerMove={(event) => {
                    if (dragging.current !== index) return;
                    const next = pointerToCorner(event);
                    if (next) move(index, next);
                  }}
                  onPointerUp={() => { dragging.current = null; }}
                />
              ))}
            </div>
          </div>
          <div className="u-flex u-wrap u-gap-2 u-mt-2">
            <button type="button" className="button-ghost" onClick={() => setCorners(toCorners(crop.corners))}>{t("reset")}</button>
          </div>
          <p className="muted crop-review-note" id="crop-review-keys">{t("keysHint")}</p>
        </>
      )}
    </Modal>
  );
}
