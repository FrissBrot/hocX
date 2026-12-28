import { ExpenseLinkPage } from "@/components/expense-link/expense-link-page";
import { ToastProvider } from "@/contexts/toast-context";

// Persönlicher Auslagen-Link (#token=…): ohne Login, ohne App-Navigation.
export default function ExpenseLinkRoute() {
  return (
    <ToastProvider>
      <ExpenseLinkPage />
    </ToastProvider>
  );
}
