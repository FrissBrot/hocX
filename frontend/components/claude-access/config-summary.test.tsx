import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConfigSummaryList } from "@/components/claude-access/shared";
import type { ClaudeConfigSummary } from "@/lib/claude-access/types";

const PHOTOS = {
  albums: [], selected_photo_count: 0, sources: ["gallery_upload", "submission_upload"], tags_any: [], date_from: null, date_to: null,
  allow_originals: false,
};
const FILES = { sources: ["submission_upload"], tags_any: [], selected_file_count: 0, date_from: null, date_to: null, mask_names: true };

describe("ConfigSummaryList: Quelle Abgabebox (1.10.2)", () => {
  it("nennt die unter Abgaben gewählten Abgaben", () => {
    const summary: ClaudeConfigSummary = {
      areas: ["photos", "files", "submissions"], photos: PHOTOS, files: FILES, submissions: { assignments: ["Lagerfotos"], mask_names: true },
    };
    render(<ConfigSummaryList summary={summary} />);
    expect(screen.getAllByText("Abgabebox: nur aus den unter Abgaben gewählten Abgaben: Lagerfotos")).toHaveLength(2);
  });

  it("sagt, dass die Quelle ohne gewählte Abgabe nichts liefert", () => {
    render(<ConfigSummaryList summary={{ areas: ["photos"], photos: PHOTOS }} />);
    expect(screen.getByText(/keine Abgabe gewählt – die Quelle liefert nichts/)).toBeInTheDocument();
  });

  it("Fotos: Cloud-Importe nie dabei", () => {
    render(<ConfigSummaryList summary={{ areas: ["photos"], photos: PHOTOS }} />);
    expect(screen.getByText("Keine Fotos aus Cloud-Importen")).toBeInTheDocument();
  });

  it("ohne Quelle Abgabebox kein Hinweis", () => {
    render(<ConfigSummaryList summary={{ areas: ["photos"], photos: { ...PHOTOS, sources: ["gallery_upload"] } }} />);
    expect(screen.queryByText(/Abgabebox: /)).not.toBeInTheDocument();
  });
});
