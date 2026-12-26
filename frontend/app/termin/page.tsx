import { EventRsvpPage } from "@/components/event-rsvp/event-rsvp-page";
import { ToastProvider } from "@/contexts/toast-context";

// Persönlicher Termin-Link aus Erinnerung bzw. Einladung (#token=…&answer=yes|no): ohne Login, ohne App-Navigation.
export default function EventRsvpRoute() {
  return (
    <ToastProvider>
      <EventRsvpPage />
    </ToastProvider>
  );
}
