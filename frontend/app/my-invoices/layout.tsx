import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/invoices.css";

// «Meine Rechnungen» nutzt den Finanz-Namespace (Rechnungs-Texte) und eigene Styles.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="myInvoices">{children}</AreaIntlProvider>;
}
