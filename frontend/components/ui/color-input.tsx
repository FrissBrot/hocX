"use client";

// Farbfeld im hocX-Look statt <input type="color"> (dessen Dialog kommt vom Betriebssystem).
// Ein Farbfeld-Button öffnet ein Popover mit Sättigungs-/Helligkeitsfläche, Farbton-Regler (beide
// per Maus und Tastatur), Hex-Eingabe und Farbfeldern (eigene `swatches`, sonst eine Palette).
// Wert immer «#RRGGBB» in Grossbuchstaben; onChange läuft wie beim nativen Feld schon beim Ziehen.
// 1.13: Pipette (EyeDropper-API, nur Chromium/Edge), Farbe per Klick aus dem Logo (alle Browser)
// und Vorschläge «Aus eurem Logo» (dominante Farben, rein im Browser berechnet, lib/color).

import { KeyboardEvent, MouseEvent, PointerEvent, ReactNode, RefObject, useEffect, useId, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { createPortal } from "react-dom";

import { contrastOnWhite, darkenForContrast, isLowContrastPrimary, rgbToHex } from "@/lib/color/image-palette";
import { isPaletteSourceAllowed, loadImagePixels, useImagePalette, useLogoPaletteSource, type ImagePixels } from "@/lib/color/use-image-palette";
import { usePopupEscape } from "@/lib/hooks/use-popup-escape";

import { ActionIcon } from "./action-icons";
import { usePopoverDismiss, usePopoverFocus, usePopoverPosition } from "./popover";

const HEX = /^#([0-9a-f]{6})$/i;

// Vorschläge ohne eigene Farbfelder: Farbwerte sind Daten der Dokumente, keine UI-Farben
const PALETTE = [
  "#1F2937", "#4B5563", "#9CA3AF", "#FFFFFF", // design-ok: Farbvorschläge (Daten)
  "#B91C1C", "#C2410C", "#B45309", "#4D7C0F", // design-ok: Farbvorschläge (Daten)
  "#047857", "#0E7490", "#1D4ED8", "#4338CA", // design-ok: Farbvorschläge (Daten)
  "#6D28D9", "#A21CAF", "#BE185D", "#7A1F2B", // design-ok: Farbvorschläge (Daten)
];

type Hsv = { h: number; s: number; v: number };

export function normalizeHex(value: string | null | undefined): string | null {
  const text = (value ?? "").trim();
  const withHash = text.startsWith("#") ? text : `#${text}`;
  if (/^#[0-9a-f]{3}$/i.test(withHash)) {
    return `#${withHash.slice(1).split("").map((char) => char + char).join("")}`.toUpperCase();
  }
  return HEX.test(withHash) ? withHash.toUpperCase() : null;
}

function hexToHsv(hex: string): Hsv {
  const value = Number.parseInt(hex.slice(1), 16);
  const r = ((value >> 16) & 255) / 255;
  const g = ((value >> 8) & 255) / 255;
  const b = (value & 255) / 255;
  const max = Math.max(r, g, b);
  const delta = max - Math.min(r, g, b);
  let h = 0;
  if (delta) {
    if (max === r) h = ((g - b) / delta) % 6;
    else if (max === g) h = (b - r) / delta + 2;
    else h = (r - g) / delta + 4;
  }
  return { h: (h * 60 + 360) % 360, s: max ? delta / max : 0, v: max };
}

function hsvToHex({ h, s, v }: Hsv): string {
  const channel = (n: number) => {
    const k = (n + h / 60) % 6;
    return Math.round((v - v * s * Math.max(0, Math.min(k, 4 - k, 1))) * 255);
  };
  return `#${[channel(5), channel(3), channel(1)].map((part) => part.toString(16).padStart(2, "0")).join("")}`.toUpperCase();
}

const clamp = (value: number) => Math.min(1, Math.max(0, value));

type EyeDropperResult = { sRGBHex: string };
type EyeDropperConstructor = new () => { open: (options?: { signal?: AbortSignal }) => Promise<EyeDropperResult> };

/** EyeDropper-API (Chromium/Edge); Firefox und Safari haben sie nicht. */
export function eyeDropperConstructor(): EyeDropperConstructor | null {
  if (typeof window === "undefined") return null;
  const candidate = (window as unknown as { EyeDropper?: EyeDropperConstructor }).EyeDropper;
  return typeof candidate === "function" ? candidate : null;
}

/** Ergebnis der Pipette («#rrggbb» oder, bei älteren Versionen, «rgb(a)(…)») als «#RRGGBB». */
export function eyeDropperHex(value: string): string | null {
  const hex = normalizeHex(value);
  if (hex) return hex;
  const match = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec(value.trim());
  return match ? rgbToHex([Number(match[1]), Number(match[2]), Number(match[3])]) : null;
}

type Props = {
  value: string | null | undefined;
  onChange: (value: string) => void;
  "aria-label"?: string;
  id?: string;
  disabled?: boolean;
  /** Farbfelder, z. B. die Farben des Brand-Profils */
  swatches?: { value: string; label: string }[];
  className?: string;
  /**
   * Bild (URL derselben Herkunft), aus dem Farbvorschläge und die Farbaufnahme kommen. Ohne Angabe
   * das Logo der Organisation aus der App-Shell; `null` schaltet beides ab.
   */
  suggestionsFromImage?: string | null;
  /** Farbe dient als Hauptfarbe (Text/Titel auf Weiss): zu wenig Kontrast kennzeichnen */
  contrastHint?: boolean;
  /** Statt der Farbfläche im Knopf, z. B. «+» für «eigene Farbe» neben Farbkreisen */
  icon?: ReactNode;
};

export function ColorInput({
  value,
  onChange,
  "aria-label": ariaLabel,
  id,
  disabled,
  swatches,
  className,
  suggestionsFromImage,
  contrastHint,
  icon,
}: Props) {
  const t = useTranslations("common");
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const shellLogo = useLogoPaletteSource();
  const image = suggestionsFromImage === undefined ? shellLogo : suggestionsFromImage;
  const hex = normalizeHex(value) ?? "#000000"; // design-ok: Ersatzwert eines leeren Farbfelds (Daten)
  return (
    <>
      <button
        ref={buttonRef}
        id={id}
        type="button"
        className={`color-input${className ? ` ${className}` : ""}`}
        aria-label={ariaLabel}
        title={hex}
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
      >
        {icon ?? <span className="color-input-swatch" style={{ background: hex }} aria-hidden="true" />}
      </button>
      {open && (
        <ColorPopover
          anchorRef={buttonRef}
          value={hex}
          label={ariaLabel ?? t("colorField.choose")}
          swatches={swatches ?? PALETTE.map((item) => ({ value: item, label: item }))}
          image={isPaletteSourceAllowed(image) ? image : null}
          contrastHint={Boolean(contrastHint)}
          onChange={onChange}
          onClose={(keyboard) => {
            setOpen(false);
            if (keyboard) buttonRef.current?.focus();
          }}
        />
      )}
    </>
  );
}

function ColorPopover({
  anchorRef,
  value,
  label,
  swatches,
  image,
  contrastHint,
  onChange,
  onClose,
}: {
  anchorRef: RefObject<HTMLButtonElement | null>;
  value: string;
  label: string;
  swatches: { value: string; label: string }[];
  image: string | null;
  contrastHint: boolean;
  onChange: (value: string) => void;
  onClose: (keyboard: boolean) => void;
}) {
  const t = useTranslations("common");
  const logoColors = useImagePalette(image);
  const EyeDropper = eyeDropperConstructor();
  const [picking, setPicking] = useState(false);
  const pickButtonRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const areaRef = useRef<HTMLDivElement | null>(null);
  const hueRef = useRef<HTMLDivElement | null>(null);
  const style = usePopoverPosition(true, anchorRef, "start", 6, { minWidth: 248, estimatedHeight: 420 });
  const close = () => onClose(panelRef.current?.contains(document.activeElement) ?? false);
  usePopoverDismiss(true, close, [anchorRef, panelRef]);
  // Tab verlässt das Panel hinter dem Farbfeld-Button statt am Ende von <body>
  const focus = usePopoverFocus({ open: true, panelRef, anchorRef, onClose: close, mode: "dialog", initialFocus: "none" });
  // Farbton bleibt bei Grau/Schwarz erhalten (aus dem Hex-Wert nicht ableitbar)
  const [hsv, setHsv] = useState<Hsv>(() => hexToHsv(value));
  const [text, setText] = useState(value);

  // Beim Ziehen liest der Zeiger-Handler den jeweils aktuellen Stand, nicht den beim Drücken
  const hsvRef = useRef(hsv);
  hsvRef.current = hsv;

  // Neuer Wert von aussen (z. B. Zurücksetzen): übernehmen, Farbton bei Grau behalten
  useEffect(() => {
    setText(value);
    if (hsvToHex(hsvRef.current) === value) return;
    const next = hexToHsv(value);
    setHsv(next.s ? next : { ...next, h: hsvRef.current.h });
  }, [value]);

  function choose(hexValue: string) {
    const normalized = normalizeHex(hexValue);
    if (!normalized) return;
    setHsv(hexToHsv(normalized));
    onChange(normalized);
  }

  async function pickFromScreen() {
    if (!EyeDropper) return;
    try {
      const result = await new EyeDropper().open();
      const picked = eyeDropperHex(result.sRGBHex);
      if (picked) choose(picked);
    } catch {
      // Abgebrochen (Esc) oder nicht erlaubt: Farbe bleibt unverändert
    }
  }

  function apply(next: Hsv) {
    hsvRef.current = next;
    setHsv(next);
    onChange(hsvToHex(next));
  }

  function drag(onMove: (x: number, y: number) => void) {
    return (event: PointerEvent<HTMLDivElement>) => {
      const element = event.currentTarget;
      event.preventDefault();
      element.focus();
      const update = (clientX: number, clientY: number) => {
        const rect = element.getBoundingClientRect();
        onMove(clamp((clientX - rect.left) / (rect.width || 1)), clamp((clientY - rect.top) / (rect.height || 1)));
      };
      update(event.clientX, event.clientY);
      element.setPointerCapture?.(event.pointerId);
      const move = (moveEvent: globalThis.PointerEvent) => update(moveEvent.clientX, moveEvent.clientY);
      const stop = () => {
        element.removeEventListener("pointermove", move);
        element.removeEventListener("pointerup", stop);
      };
      element.addEventListener("pointermove", move);
      element.addEventListener("pointerup", stop);
    };
  }

  function onAreaKey(event: KeyboardEvent<HTMLDivElement>) {
    const stepSize = event.shiftKey ? 0.1 : 0.01;
    const moves: Record<string, Partial<Hsv>> = {
      ArrowLeft: { s: clamp(hsv.s - stepSize) },
      ArrowRight: { s: clamp(hsv.s + stepSize) },
      ArrowUp: { v: clamp(hsv.v + stepSize) },
      ArrowDown: { v: clamp(hsv.v - stepSize) },
    };
    if (moves[event.key]) {
      event.preventDefault();
      apply({ ...hsv, ...moves[event.key] });
    }
  }

  function onHueKey(event: KeyboardEvent<HTMLDivElement>) {
    const stepSize = event.shiftKey ? 15 : 1;
    const moves: Record<string, number> = { ArrowLeft: -stepSize, ArrowDown: -stepSize, ArrowRight: stepSize, ArrowUp: stepSize };
    if (event.key in moves) {
      event.preventDefault();
      apply({ ...hsv, h: Math.min(359, Math.max(0, hsv.h + moves[event.key])) });
    }
  }

  if (typeof document === "undefined") return null;
  return createPortal(
    <div ref={panelRef} className="popover-panel color-picker" style={style} role="dialog" aria-label={label} onKeyDown={focus.onKeyDown}>
      <div
        ref={areaRef}
        className="color-picker-area"
        // Laufzeitfarbe: Grundfarbton der Fläche
        style={{ backgroundColor: `hsl(${hsv.h} 100% 50%)` }}
        role="slider"
        tabIndex={0}
        aria-label={t("colorField.saturationBrightness")}
        aria-valuetext={t("colorField.saturationBrightnessValue", { saturation: Math.round(hsv.s * 100), brightness: Math.round(hsv.v * 100) })}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(hsv.s * 100)}
        onPointerDown={drag((x, y) => apply({ ...hsvRef.current, s: x, v: 1 - y }))}
        onKeyDown={onAreaKey}
      >
        <span className="color-picker-thumb" style={{ left: `${hsv.s * 100}%`, top: `${(1 - hsv.v) * 100}%`, background: hsvToHex(hsv) }} aria-hidden="true" />
      </div>
      <div
        ref={hueRef}
        className="color-picker-hue"
        role="slider"
        tabIndex={0}
        aria-label={t("colorField.hue")}
        aria-valuemin={0}
        aria-valuemax={359}
        aria-valuenow={Math.round(hsv.h)}
        onPointerDown={drag((x) => apply({ ...hsvRef.current, h: Math.min(359, x * 360) }))}
        onKeyDown={onHueKey}
      >
        <span className="color-picker-hue-thumb" style={{ left: `${(hsv.h / 360) * 100}%` }} aria-hidden="true" />
      </div>
      <label className="color-picker-hex">
        <span className="field-label">{t("colorField.hex")}</span>
        <input
          className="color-picker-hex-input"
          value={text}
          maxLength={7}
          spellCheck={false}
          onChange={(event) => {
            setText(event.target.value);
            const normalized = normalizeHex(event.target.value);
            if (normalized && normalized.length === 7 && event.target.value.replace("#", "").length === 6) {
              setHsv(hexToHsv(normalized));
              onChange(normalized);
            }
          }}
          onBlur={() => {
            const normalized = normalizeHex(text);
            if (normalized) {
              setHsv(hexToHsv(normalized));
              setText(normalized);
              onChange(normalized);
            } else {
              setText(value);
            }
          }}
        />
      </label>
      {EyeDropper || image ? (
        <div className="color-picker-tools">
          {EyeDropper ? (
            <button
              type="button"
              className="button-secondary button-icon color-picker-tool"
              aria-label={t("colorField.eyedropper")}
              title={t("colorField.eyedropper")}
              onClick={() => void pickFromScreen()}
            >
              <ActionIcon name="eyedropper" />
            </button>
          ) : null}
          {image ? (
            <button
              ref={pickButtonRef}
              type="button"
              className={`button-secondary button-icon color-picker-tool${picking ? " color-picker-tool-active" : ""}`}
              aria-label={t("colorField.pickFromLogo")}
              title={t("colorField.pickFromLogo")}
              aria-pressed={picking}
              onClick={() => setPicking((current) => !current)}
            >
              <ActionIcon name="image" />
            </button>
          ) : null}
        </div>
      ) : null}
      {image && picking ? (
        <ImagePixelPicker
          url={image}
          onPick={(picked) => {
            choose(picked);
            setPicking(false);
            pickButtonRef.current?.focus();
          }}
          onCancel={() => {
            setPicking(false);
            pickButtonRef.current?.focus();
          }}
        />
      ) : null}
      <div className="color-picker-swatches" role="group" aria-label={t("colorField.swatches")}>
        {swatches.filter((swatch) => normalizeHex(swatch.value)).map((swatch) => (
          <button
            key={`${swatch.label}-${swatch.value}`}
            type="button"
            className={normalizeHex(swatch.value) === value ? "color-picker-swatch color-picker-swatch-active" : "color-picker-swatch"}
            style={{ background: swatch.value }}
            aria-label={swatch.label}
            title={swatch.label}
            aria-pressed={normalizeHex(swatch.value) === value}
            onClick={() => choose(swatch.value)}
          />
        ))}
      </div>
      {logoColors.length ? (
        <div className="color-picker-logo" role="group" aria-label={t("colorField.logoColors")}>
          <span className="field-label" aria-hidden="true">{t("colorField.logoColors")}</span>
          <div className="color-picker-swatches">
            {logoColors.map((color) => {
              const low = contrastHint && isLowContrastPrimary(color);
              const swatchLabel = low ? t("colorField.logoColorLow", { hex: color }) : t("colorField.logoColor", { hex: color });
              return (
                <button
                  key={color}
                  type="button"
                  className={`color-picker-swatch${color === value ? " color-picker-swatch-active" : ""}${low ? " color-picker-swatch-low" : ""}`}
                  style={{ background: color }}
                  aria-label={swatchLabel}
                  title={swatchLabel}
                  aria-pressed={color === value}
                  onClick={() => choose(color)}
                />
              );
            })}
          </div>
        </div>
      ) : null}
      {contrastHint ? <ContrastHint value={value} onApply={choose} /> : null}
    </div>,
    document.body
  );
}

/**
 * Hinweis, wenn eine Hauptfarbe auf Weiss zu wenig Kontrast hat (WCAG < 3:1), mit Knopf für die
 * abgedunkelte Variante desselben Farbtons. Nichts, solange der Kontrast reicht.
 */
export function ContrastHint({ value, onApply }: { value: string | null | undefined; onApply: (value: string) => void }) {
  const t = useTranslations("common");
  const hex = normalizeHex(value);
  if (!hex || !isLowContrastPrimary(hex)) return null;
  const darker = darkenForContrast(hex);
  return (
    <div className="color-contrast-hint" role="status">
      <span>{t("colorField.lowContrast", { ratio: Math.round(contrastOnWhite(hex) * 10) / 10 })}</span>
      <button type="button" className="button-ghost color-contrast-apply" onClick={() => onApply(darker)}>
        <span className="color-contrast-sample" style={{ background: darker }} aria-hidden="true" />
        {t("colorField.useDarker", { hex: darker })}
      </button>
    </div>
  );
}

// Grösse der Logo-Vorschau im Farbwähler (Panel 248 px abzüglich Innenabstand)
const PICK_WIDTH = 224;
const PICK_HEIGHT = 112;

/**
 * Farbe per Klick aus einem Bild (Fallback ohne Pipette, z. B. Firefox/Safari). Pfeiltasten
 * bewegen das Fadenkreuz (Umschalt: 10 px), Enter/Leertaste übernimmt, Escape bricht ohne
 * Änderung ab. Transparente Stellen werden nicht übernommen.
 */
function ImagePixelPicker({ url, onPick, onCancel }: { url: string; onPick: (hex: string) => void; onCancel: () => void }) {
  const t = useTranslations("common");
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [pixels, setPixels] = useState<ImagePixels | null>(null);
  const [failed, setFailed] = useState(false);
  const [cursor, setCursor] = useState({ x: 0, y: 0 });
  const helpId = useId();
  usePopupEscape(true, onCancel, wrapperRef);

  useEffect(() => {
    let active = true;
    void loadImagePixels(url, PICK_WIDTH, PICK_HEIGHT).then((result) => {
      if (!active) return;
      if (!result) {
        setFailed(true);
        return;
      }
      setPixels(result);
      setCursor({ x: Math.floor(result.width / 2), y: Math.floor(result.height / 2) });
      wrapperRef.current?.focus();
    });
    return () => {
      active = false;
    };
  }, [url]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context || !pixels || typeof ImageData === "undefined") return;
    context.putImageData(new ImageData(new Uint8ClampedArray(pixels.data), pixels.width, pixels.height), 0, 0);
  }, [pixels]);

  const colorAt = (x: number, y: number): string | null => {
    if (!pixels) return null;
    const index = (Math.min(pixels.height - 1, Math.max(0, y)) * pixels.width + Math.min(pixels.width - 1, Math.max(0, x))) * 4;
    if (pixels.data[index + 3] < 128) return null;
    return rgbToHex([pixels.data[index], pixels.data[index + 1], pixels.data[index + 2]]);
  };

  const pointFromEvent = (event: MouseEvent<HTMLElement> | PointerEvent<HTMLElement>) => { // i18n-ok: TypeScript-Typ, kein Text
    const rect = event.currentTarget.getBoundingClientRect();
    const width = pixels?.width ?? 1;
    const height = pixels?.height ?? 1;
    return {
      x: Math.floor(clamp((event.clientX - rect.left) / (rect.width || 1)) * (width - 1)),
      y: Math.floor(clamp((event.clientY - rect.top) / (rect.height || 1)) * (height - 1)),
    };
  };

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (!pixels) return;
    const step = event.shiftKey ? 10 : 1;
    const moves: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (moves[event.key]) {
      event.preventDefault();
      const [dx, dy] = moves[event.key];
      setCursor((current) => ({
        x: Math.min(pixels.width - 1, Math.max(0, current.x + dx)),
        y: Math.min(pixels.height - 1, Math.max(0, current.y + dy)),
      }));
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      const color = colorAt(cursor.x, cursor.y);
      if (color) onPick(color);
    }
  }

  if (failed) {
    return <p className="muted color-picker-pick-empty">{t("colorField.pickUnavailable")}</p>;
  }
  const current = colorAt(cursor.x, cursor.y);
  return (
    <div className="color-picker-pick">
      <div
        ref={wrapperRef}
        className="color-picker-pick-area"
        role="group"
        tabIndex={0}
        aria-label={t("colorField.pickFromLogo")}
        aria-describedby={helpId}
        onKeyDown={onKey}
        onPointerMove={(event) => setCursor(pointFromEvent(event))}
        onClick={(event) => {
          const point = pointFromEvent(event);
          setCursor(point);
          const color = colorAt(point.x, point.y);
          if (color) onPick(color);
        }}
      >
        <canvas
          ref={canvasRef}
          className="color-picker-pick-canvas"
          width={pixels?.width ?? 1}
          height={pixels?.height ?? 1}
          role="img"
          aria-label={t("colorField.logoImage")}
        />
        {pixels ? (
          <span
            className="color-picker-pick-cursor"
            // Laufzeitposition des Fadenkreuzes
            style={{ left: `${((cursor.x + 0.5) / pixels.width) * 100}%`, top: `${((cursor.y + 0.5) / pixels.height) * 100}%` }}
            aria-hidden="true"
          />
        ) : null}
      </div>
      <p id={helpId} className="field-help">{t("colorField.pickHelp")}</p>
      <p className="color-picker-pick-value" aria-live="polite">
        <span className="color-contrast-sample" style={current ? { background: current } : undefined} aria-hidden="true" />
        {current ? t("colorField.pickPreview", { hex: current }) : t("colorField.pickTransparent")}
      </p>
    </div>
  );
}
