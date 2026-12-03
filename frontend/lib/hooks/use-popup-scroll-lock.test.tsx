import { render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { usePopupScrollLock } from "./use-popup-escape";

function Lock({ open }: { open: boolean }) {
  usePopupScrollLock(open);
  return null;
}

describe("usePopupScrollLock", () => {
  afterEach(() => {
    document.body.removeAttribute("style");
    Object.defineProperty(window, "innerWidth", { value: 1024, configurable: true });
  });

  it("ersetzt die Scrollleiste durch Innenabstand, damit das Layout nicht breiter wird, und stellt alles wieder her", () => {
    Object.defineProperty(window, "innerWidth", { value: document.documentElement.clientWidth + 15, configurable: true });
    document.body.style.paddingRight = "4px";
    const { rerender, unmount } = render(<Lock open />);
    expect(document.body.style.overflow).toBe("hidden");
    expect(document.body.style.paddingRight).toBe("19px");
    rerender(<Lock open={false} />);
    expect(document.body.style.overflow).toBe("");
    expect(document.body.style.paddingRight).toBe("4px");
    unmount();
  });

  it("ändert ohne Scrollleiste (Overlay-Scrollbars, Mobil) keinen Abstand", () => {
    Object.defineProperty(window, "innerWidth", { value: document.documentElement.clientWidth, configurable: true });
    const { unmount } = render(<Lock open />);
    expect(document.body.style.paddingRight).toBe("");
    unmount();
    expect(document.body.style.overflow).toBe("");
  });
});
