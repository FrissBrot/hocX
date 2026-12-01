import "@/app/styles/inbox.css";

// Benachrichtigungen (1.11): Texte im globalen Namespace «inbox» (Glocke in der Kopfzeile), daher
// kein eigener AreaIntlProvider.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
