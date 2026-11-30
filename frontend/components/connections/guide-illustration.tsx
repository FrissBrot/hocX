/**
 * Eigene, schematische Illustrationen für die Einrichtungs-Anleitungen (keine Screenshots oder
 * Marken-Assets von Apple/Google/Microsoft). Nur Formen, kein Text - die Beschreibung steht im
 * Schritt daneben; Farben kommen über Klassen aus den Tokens (hell und dunkel).
 */

export type GuideArt =
  | "phone-download"
  | "phone-allow"
  | "phone-settings"
  | "phone-install"
  | "phone-list"
  | "laptop-qr"
  | "laptop-settings"
  | "laptop-list"
  | "phone-account"
  | "phone-calendar"
  | "laptop-calendar";

function Phone({ children }: { children: React.ReactNode }) {
  return (
    <>
      <rect className="guide-art-frame" x="34" y="4" width="92" height="152" rx="14" />
      <rect className="guide-art-screen" x="40" y="14" width="80" height="132" rx="6" />
      {children}
    </>
  );
}

function Laptop({ children }: { children: React.ReactNode }) {
  return (
    <>
      <rect className="guide-art-frame" x="12" y="14" width="136" height="96" rx="8" />
      <rect className="guide-art-screen" x="18" y="20" width="124" height="84" rx="3" />
      <path className="guide-art-frame" d="M2 116h156l-8 10H10z" />
      {children}
    </>
  );
}

function Rows({ x, y, width, count, highlight }: { x: number; y: number; width: number; count: number; highlight?: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, index) => (
        <rect
          key={index}
          className={index === highlight ? "guide-art-accent-soft" : "guide-art-muted"}
          x={x}
          y={y + index * 16}
          width={width}
          height={11}
          rx={3}
        />
      ))}
    </>
  );
}

function Check({ cx, cy, done = false }: { cx: number; cy: number; done?: boolean }) {
  return (
    <>
      <circle className={done ? "guide-art-accent" : "guide-art-ring"} cx={cx} cy={cy} r={5} />
      {done ? <path className="guide-art-on-accent" d={`M${cx - 2.5} ${cy}l2 2 3.5-4`} /> : null}
    </>
  );
}

export function GuideIllustration({ art }: { art: GuideArt }) {
  return (
    <svg className="guide-art" viewBox="0 0 160 160" width={128} height={128} aria-hidden="true" focusable="false">
      {art === "phone-download" ? (
        <Phone>
          <Rows x={48} y={26} width={64} count={3} />
          <rect className="guide-art-accent" x={50} y={96} width={60} height={20} rx={10} />
          <path className="guide-art-on-accent-stroke" d="M80 100v10m-4-4 4 4 4-4" />
        </Phone>
      ) : null}
      {art === "phone-allow" ? (
        <Phone>
          <rect className="guide-art-card" x={46} y={52} width={68} height={50} rx={8} />
          <rect className="guide-art-muted" x={54} y={60} width={52} height={8} rx={3} />
          <rect className="guide-art-muted" x={54} y={72} width={40} height={6} rx={3} />
          <rect className="guide-art-muted" x={52} y={86} width={26} height={10} rx={4} />
          <rect className="guide-art-accent" x={82} y={86} width={26} height={10} rx={4} />
        </Phone>
      ) : null}
      {art === "phone-settings" ? (
        <Phone>
          <circle className="guide-art-muted" cx={56} cy={32} r={8} />
          <rect className="guide-art-muted" x={68} y={28} width={44} height={8} rx={3} />
          <Rows x={48} y={52} width={64} count={5} highlight={0} />
        </Phone>
      ) : null}
      {art === "phone-install" ? (
        <Phone>
          <rect className="guide-art-accent" x={92} y={20} width={22} height={10} rx={5} />
          <rect className="guide-art-muted" x={46} y={20} width={26} height={10} rx={5} />
          <rect className="guide-art-card" x={50} y={44} width={60} height={46} rx={8} />
          <circle className="guide-art-accent-soft" cx={80} cy={62} r={10} />
          <rect className="guide-art-muted" x={58} y={78} width={44} height={6} rx={3} />
          <Rows x={48} y={100} width={64} count={2} />
        </Phone>
      ) : null}
      {art === "phone-list" ? (
        <Phone>
          <rect className="guide-art-accent-soft" x={48} y={24} width={50} height={10} rx={3} />
          {[46, 64, 82, 100].map((y, index) => (
            <g key={y}>
              <Check cx={54} cy={y + 4} done={index === 1} />
              <rect className="guide-art-muted" x={64} y={y} width={index % 2 ? 36 : 46} height={8} rx={3} />
            </g>
          ))}
        </Phone>
      ) : null}
      {art === "phone-account" ? (
        <Phone>
          <rect className="guide-art-muted" x={48} y={24} width={40} height={8} rx={3} />
          <rect className="guide-art-card" x={46} y={40} width={68} height={20} rx={5} />
          <rect className="guide-art-card" x={46} y={64} width={68} height={20} rx={5} />
          <rect className="guide-art-card" x={46} y={88} width={68} height={20} rx={5} />
          <rect className="guide-art-accent" x={52} y={116} width={56} height={16} rx={8} />
        </Phone>
      ) : null}
      {art === "phone-calendar" ? (
        <Phone>
          <rect className="guide-art-accent-soft" x={46} y={24} width={68} height={12} rx={3} />
          {[0, 1, 2, 3].map((row) =>
            [0, 1, 2, 3].map((col) => (
              <rect key={`${row}-${col}`} className={row === 1 && col === 2 ? "guide-art-accent" : "guide-art-muted"} x={48 + col * 16} y={44 + row * 18} width={12} height={12} rx={2} />
            )),
          )}
          <circle className="guide-art-accent" cx={108} cy={132} r={8} />
          <path className="guide-art-on-accent-stroke" d="M108 128v8m-4-4h8" />
        </Phone>
      ) : null}
      {art === "laptop-qr" ? (
        <Laptop>
          <rect className="guide-art-card" x={30} y={30} width={44} height={44} rx={3} />
          {[0, 1, 2, 3, 4].map((row) =>
            [0, 1, 2, 3, 4].map((col) =>
              (row * 3 + col * 7) % 3 === 0 ? <rect key={`${row}-${col}`} className="guide-art-ink" x={34 + col * 8} y={34 + row * 8} width={6} height={6} /> : null,
            ),
          )}
          <rect className="guide-art-frame" x={96} y={36} width={30} height={52} rx={6} />
          <rect className="guide-art-accent-soft" x={100} y={42} width={22} height={40} rx={3} />
          <path className="guide-art-accent-stroke" d="M78 52h14m-4-4 4 4-4 4" />
        </Laptop>
      ) : null}
      {art === "laptop-settings" ? (
        <Laptop>
          <rect className="guide-art-card" x={22} y={24} width={36} height={76} rx={2} />
          <Rows x={26} y={30} width={28} count={4} highlight={2} />
          <rect className="guide-art-muted" x={66} y={30} width={60} height={10} rx={3} />
          <rect className="guide-art-card" x={66} y={48} width={68} height={28} rx={4} />
          <rect className="guide-art-accent" x={104} y={84} width={30} height={12} rx={6} />
        </Laptop>
      ) : null}
      {art === "laptop-list" ? (
        <Laptop>
          <rect className="guide-art-card" x={22} y={24} width={36} height={76} rx={2} />
          <Rows x={26} y={30} width={28} count={3} highlight={1} />
          {[32, 50, 68, 86].map((y, index) => (
            <g key={y}>
              <Check cx={72} cy={y + 4} done={index === 2} />
              <rect className="guide-art-muted" x={82} y={y} width={index % 2 ? 34 : 48} height={8} rx={3} />
            </g>
          ))}
        </Laptop>
      ) : null}
      {art === "laptop-calendar" ? (
        <Laptop>
          <rect className="guide-art-accent-soft" x={24} y={26} width={112} height={10} rx={3} />
          {[0, 1, 2].map((row) =>
            [0, 1, 2, 3, 4, 5].map((col) => (
              <rect key={`${row}-${col}`} className={row === 1 && col === 3 ? "guide-art-accent" : "guide-art-muted"} x={26 + col * 18} y={42 + row * 18} width={14} height={14} rx={2} />
            )),
          )}
        </Laptop>
      ) : null}
    </svg>
  );
}
