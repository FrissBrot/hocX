import { websiteHref } from "@/lib/website/paths";

// Zeichen und Name der Website (Kopf- und Fusszeile). Das Bild ist dasselbe wie das App-Icon
// (public/icons, vom Proxy ohne Umschreiben ausgeliefert); der Name steht daneben, darum alt="".
export function WebsiteBrand({ base, label, small = false }: Readonly<{ base: string; label?: string; small?: boolean }>) {
  const size = small ? 28 : 32;
  const content = (
    <>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img className="ws-brand-icon" src="/icons/icon-192.png" alt="" width={size} height={size} />
      <span className="ws-brand-name">hocX</span>
    </>
  );
  if (label === undefined) {
    return <span className="ws-brand">{content}</span>;
  }
  return (
    <a href={websiteHref(base, "home")} className="ws-brand" aria-label={label}>
      {content}
    </a>
  );
}
