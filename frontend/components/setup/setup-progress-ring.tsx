// Fortschrittsring der Einrichtung (Karte und Einstellungen › Einrichtung); CSS in globals.css.

const RING_RADIUS = 15.5;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

/** Fortschrittsring «x/n» (Design «hocX Einrichtung abschliessen»); Text für Screenreader im aria-label. */
export function SetupProgressRing({ done, total, label }: { done: number; total: number; label: string }) {
  const filled = total > 0 ? (done / total) * RING_CIRCUMFERENCE : 0;
  return (
    <div className="setup-ring" role="img" aria-label={label}>
      <svg viewBox="0 0 36 36" aria-hidden="true">
        <circle className="setup-ring-track" cx="18" cy="18" r={RING_RADIUS} />
        <circle
          className="setup-ring-value"
          cx="18"
          cy="18"
          r={RING_RADIUS}
          strokeDasharray={`${filled.toFixed(1)} ${RING_CIRCUMFERENCE.toFixed(1)}`}
        />
      </svg>
      <span className="setup-ring-text" aria-hidden="true">
        {done}/{total}
      </span>
    </div>
  );
}
