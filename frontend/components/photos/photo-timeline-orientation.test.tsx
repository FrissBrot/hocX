import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TimelinePill, TimelineScrubber } from "./photo-timeline";

const days = [
  { date: "2026-10-09", count: 6 },
  { date: "2026-07-13", count: 12 },
  { date: "2025-12-06", count: 7 },
  { date: "2024-09-21", count: 10 },
];
const offsets = [0, 400, 800, 1200];

function renderScrubber(scrollTop: number, onJump = vi.fn()) {
  // total 2000, Fenster 500 -> 1500 px scrollbar
  render(
    <TimelineScrubber
      days={days}
      offsets={offsets}
      total={2000}
      scrollTop={scrollTop}
      viewportHeight={500}
      locale="de"
      label="Zeitstrahl"
      hint="Pfeiltasten: Monat"
      onJump={onJump}
    />,
  );
  return { slider: screen.getByRole("slider", { name: "Zeitstrahl" }), onJump };
}

describe("Zeitstrahl (Tastaturvertrag)", () => {
  it("ist ein fokussierbarer Slider mit Datum als Wert und Tastenhinweis", () => {
    const { slider } = renderScrubber(820);
    expect(slider).toHaveAttribute("tabindex", "0");
    expect(slider).toHaveAttribute("aria-orientation", "vertical");
    expect(slider).toHaveAttribute("aria-valuetext", "Dezember 2025");
    expect(slider).toHaveAccessibleDescription("Pfeiltasten: Monat");
    slider.focus();
    expect(slider).toHaveFocus();
  });

  it("Pfeile springen zwischen Monaten, Bild auf/ab zwischen Jahren, Pos1/Ende an die Ränder", () => {
    const { slider, onJump } = renderScrubber(400);
    fireEvent.keyDown(slider, { key: "ArrowDown" });
    expect(onJump).toHaveBeenLastCalledWith(800);
    // Die Scrollposition bleibt im Test stehen: jede Taste geht vom vorigen Sprungziel aus
    fireEvent.keyDown(slider, { key: "ArrowUp" });
    expect(onJump).toHaveBeenLastCalledWith(400);
    fireEvent.keyDown(slider, { key: "PageDown" });
    expect(onJump).toHaveBeenLastCalledWith(800);
    fireEvent.keyDown(slider, { key: "PageUp" });
    expect(onJump).toHaveBeenLastCalledWith(0);
    fireEvent.keyDown(slider, { key: "End" });
    expect(onJump).toHaveBeenLastCalledWith(1500);
    fireEvent.keyDown(slider, { key: "Home" });
    expect(onJump).toHaveBeenLastCalledWith(0);
    const calls = onJump.mock.calls.length;
    // Tab gehört dem Browser (keine Falle)
    expect(fireEvent.keyDown(slider, { key: "Tab" })).toBe(true);
    expect(onJump).toHaveBeenCalledTimes(calls);
  });

  it("schnell wiederholte Tasten gehen vom letzten Sprungziel aus, nicht vom alten Stand", () => {
    // Scrollposition kommt erst im nächsten Frame an: zweimal Bild ab = zwei Jahre weiter
    const { slider, onJump } = renderScrubber(0);
    fireEvent.keyDown(slider, { key: "PageDown" });
    fireEvent.keyDown(slider, { key: "PageDown" });
    expect(onJump.mock.calls.map(([offset]) => offset)).toEqual([800, 1200]);
  });

  it("zeigt Jahreszahlen nur als Anzeige, nicht als eigene Tab-Ziele", () => {
    renderScrubber(0);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });
});

describe("Ortsangabe oben", () => {
  it("zeigt Jahr, Anlass, Tag im Anlass und Datum mit Fortschritt", () => {
    const { container } = render(
      <TimelinePill date="2026-07-13" event={{ name: "Sommerlager 2026", day: 2, days: 14 }} locale="de" dayOfLabel="Tag 2 von 14" />,
    );
    expect(container).toHaveTextContent("2026");
    expect(container).toHaveTextContent("Sommerlager 2026");
    expect(container).toHaveTextContent("Tag 2 von 14");
    expect(container).toHaveTextContent("13. Juli");
    expect(container.querySelector(".photo-timeline-pill-progress > span")).toHaveStyle({ width: "14%" });
    expect(container.querySelectorAll("button, a, [tabindex]")).toHaveLength(0);
  });

  it("kommt ohne Anlass mit Jahr und Datum aus", () => {
    const { container } = render(<TimelinePill date="2025-12-06" locale="de" />);
    expect(container).toHaveTextContent("2025");
    expect(container.querySelector(".photo-timeline-pill-event")).toBeNull();
    expect(container.querySelector(".photo-timeline-pill-progress")).toBeNull();
  });
});
