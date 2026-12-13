import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import "@/app/styles/event-dialog.css";

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AreaIntlProvider area="myEvents">{children}</AreaIntlProvider>;
}
