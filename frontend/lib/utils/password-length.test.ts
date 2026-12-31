import { expect, it } from "vitest";

import { passwordChangeBlocker } from "@/components/security/password-change-panel";
import { isUserFormValid, type UserFormState } from "@/components/users/user-form-shared";
import { passwordLength } from "./password-length";

// Das Backend (pydantic min_length) zählt Unicode-Zeichen, JavaScript-.length UTF-16-Einheiten:
// sechs Emoji sind 12 Einheiten, aber nur 6 Zeichen - das Backend lehnt sie mit 422 ab.
const EMOJI_6 = "😀".repeat(6);

it("zählt Zeichen wie das Backend", () => {
  expect(passwordLength(EMOJI_6)).toBe(6);
  expect(passwordLength("abcdefghijkl")).toBe(12);
});

it("Passwort ändern: sechs Emoji sind zu kurz", () => {
  expect(passwordChangeBlocker("alt", EMOJI_6, EMOJI_6)).toBe("tooShort");
  expect(passwordChangeBlocker("alt", "😀".repeat(12), "😀".repeat(12))).toBeNull();
});

it("Benutzerformular: sechs Emoji sind kein gültiges Passwort", () => {
  const form = { id: "", display_name: "A", email: "a@example.org", login_enabled: true, password: EMOJI_6, tenant_id: "" } as unknown as UserFormState;
  expect(isUserFormValid(form)).toBe(false);
});
