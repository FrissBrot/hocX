import { AreaIntlProvider } from "@/components/i18n/area-intl-provider";
import { ConfirmProvider } from "@/contexts/confirm-context";
import { StepUpProvider } from "@/contexts/step-up-context";
import { ToastProvider } from "@/contexts/toast-context";
// Vorschau-CSS vor setup.css: dessen Regeln für schmale Fenster überschreiben die Grundregeln
import "@/app/styles/org-preview.css";
import "@/app/styles/setup.css";
import "@/app/styles/studio.css";
import "@/app/styles/events.css";
import "@/app/styles/tabular-import.css";
import "@/app/styles/tenant-settings.css";
import "@/app/styles/external-sources.css";
import "@/app/styles/privacy-settings.css";
import "@/app/styles/task-packages.css";

// Einrichtungs-Assistent (1.11): Vollbild ohne App-Rahmen, daher eigene Provider (Toast,
// Rückfrage, Step-up für die AVV-Annahme). Bereichs-CSS: Assistent sowie die eingebetteten
// Bausteine aus den Organisations- und Datenschutz-Einstellungen sowie den Aufgabenpaket-Vorlagen.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <AreaIntlProvider area="setup">
      <ToastProvider>
        <ConfirmProvider>
          <StepUpProvider>{children}</StepUpProvider>
        </ConfirmProvider>
      </ToastProvider>
    </AreaIntlProvider>
  );
}
