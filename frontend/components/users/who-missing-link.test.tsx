// «Wer fehlt?» (1.16): Link von der Sicherheitsseite zum Filter unter Zugriff › Wer hat Zugriff
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { WhoMissingLink } from "./who-missing-link";

it("links each tier to its filter and hides itself when nobody is missing", () => {
  const { rerender } = render(<WhoMissingLink kind="mfa" count={2} />);
  expect(screen.getByRole("link", { name: "Wer fehlt? (2)" })).toHaveAttribute("href", "/users?missing=mfa");
  rerender(<WhoMissingLink kind="passkey" count={1} />);
  expect(screen.getByRole("link", { name: "Wer fehlt? (1)" })).toHaveAttribute("href", "/users?missing=passkey");
  rerender(<WhoMissingLink kind="passkey" count={0} />);
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
});
