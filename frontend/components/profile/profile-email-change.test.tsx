// Eigene Login-E-Mail ändern: Nach der Bestätigung per Link läuft eine Haltefrist (1.13). Die Anzeige
// muss dann «bestätigt, gilt ab …» sagen (Desktop wie Smartphone), nicht erneut zur Bestätigung auffordern.
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import type { UserSummary } from "@/types/api";

import { ProfileEmailChange } from "./profile-email-change";

const held = {
  id: "u1", email: "alt@example.org", login_enabled: true, external_identity_json: {},
  pending_email: "neu@example.org",
  pending_email_expires_at: "2099-01-02T08:00:00Z",
  pending_email_effective_at: "2099-01-03T08:00:00Z",
} as unknown as UserSummary;

describe("ProfileEmailChange in der Haltefrist", () => {
  it.each(["card", "mobile"] as const)("%s: zeigt «bestätigt, gilt ab» statt Bestätigungsaufforderung", (variant) => {
    render(<ProfileEmailChange me={held} mailOff={false} variant={variant} />);
    expect(screen.getByText(/ist bestätigt und gilt ab/)).toBeInTheDocument();
    expect(screen.queryByText(/bestätige den Link/)).toBeNull();
  });
});
