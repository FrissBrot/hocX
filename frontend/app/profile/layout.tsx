import "@/app/styles/profile.css";
import "@/app/styles/password-pair.css";

// «Mein Profil» (Design «hocX Benutzerprofil»): Texte stehen in den globalen Namespaces
// settings/security/nav, daher kein eigener AreaIntlProvider.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
