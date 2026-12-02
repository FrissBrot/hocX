import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { OneTimeCodeInput, SigninRadioCards, sanitizeOneTimeCode } from "./signin";

function CodeHarness({ onSubmit }: { onSubmit: (code: string) => void }) {
  const [code, setCode] = useState("");
  return (
    <form onSubmit={(event) => { event.preventDefault(); onSubmit(code); }}>
      <OneTimeCodeInput label="Code" hint="Hinweis" value={code} onChange={setCode} autoFocus />
    </form>
  );
}

it("keeps only six digits from pasted or autofilled text", () => {
  expect(sanitizeOneTimeCode("Ihr Code: 482 913")).toBe("482913");
  expect(sanitizeOneTimeCode("12345678")).toBe("123456");
});

it("is one labelled, autofocused field for the whole code with one-time-code autofill", () => {
  const submitted = vi.fn();
  render(<CodeHarness onSubmit={submitted} />);
  const field = screen.getByLabelText("Code");
  expect(field).toHaveFocus();
  expect(field).toHaveAttribute("autocomplete", "one-time-code");
  expect(field).toHaveAttribute("inputmode", "numeric");
  expect(field).toHaveAccessibleDescription("Hinweis");
  fireEvent.change(field, { target: { value: "4829a13" } });
  expect(field).toHaveValue("482913");
  // Die Kästchen zeigen die Ziffern nur an (für Screenreader verborgen)
  expect(screen.getByText("4").closest("[aria-hidden]")).not.toBeNull();
  fireEvent.submit(field.closest("form")!);
  expect(submitted).toHaveBeenCalledWith("482913");
});

it("uses real radio buttons for the method cards", () => {
  const onChange = vi.fn();
  render(
    <SigninRadioCards
      name="m"
      label="Methode"
      value="a"
      onChange={onChange}
      choices={[
        { key: "a", icon: "passkey", title: "Passkey", description: "A", badge: "Empfohlen" },
        { key: "b", icon: "app", title: "App", description: "B" },
      ]}
    />,
  );
  expect(screen.getByRole("group", { name: "Methode" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: /Passkey/ })).toBeChecked();
  fireEvent.click(screen.getByRole("radio", { name: /App/ }));
  expect(onChange).toHaveBeenCalledWith("b");
});
