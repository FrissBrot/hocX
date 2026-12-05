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

  it("Cloud-Importe: immer sichtbar, ohne Feld blockiert (1.10.2)", () => {
    const { unmount } = render(<ConfigSummaryList summary={{ areas: ["photos", "files"], photos: PHOTOS, files: FILES }} />);
    expect(screen.getAllByText("Cloud-Importe: blockiert")).toHaveLength(2);
    unmount();
    render(<ConfigSummaryList summary={{ areas: ["photos", "files"], photos: { ...PHOTOS, exclude_cloud_imports: false }, files: { ...FILES, exclude_cloud_imports: true } }} />);
    expect(screen.getByText("Cloud-Importe: Microsoft, Dropbox, WebDAV freigegeben (Google nie)")).toBeInTheDocument();
    expect(screen.getByText("Cloud-Importe: blockiert")).toBeInTheDocument();
  });

  it("ohne Quelle Abgabebox kein Hinweis", () => {
    render(<ConfigSummaryList summary={{ areas: ["photos"], photos: { ...PHOTOS, sources: ["gallery_upload"] } }} />);
    expect(screen.queryByText(/Abgabebox: /)).not.toBeInTheDocument();
  });
});

describe("ConfigSummaryList: Admin-Sicht ohne eigenes Leserecht (B-7)", () => {
  it("zeigt statt Namen nur die Anzahl und nicht «Nichts freigegeben»", () => {
    const summary: ClaudeConfigSummary = {
      areas: ["protocols", "photos", "submissions"],
      protocols: { templates: [], hidden_templates: 2, date_from: null, date_to: null, mask_names: true },
      photos: { ...PHOTOS, albums: ["Sommerlager"], hidden_albums: 1 },
      submissions: { assignments: [], hidden_assignments: 1, mask_names: true },
    };
    render(<ConfigSummaryList summary={summary} />);
    expect(screen.getByText("2 weitere Vorlagen ohne dein Leserecht")).toBeInTheDocument();
    expect(screen.getByText("Alben: Sommerlager")).toBeInTheDocument();
    expect(screen.getByText("1 weiteres Album ohne dein Leserecht")).toBeInTheDocument();
    expect(screen.getByText("1 weitere Abgabe ohne dein Leserecht")).toBeInTheDocument();
    expect(screen.getByText("Abgabebox: nur aus 1 gewählten Abgabe ohne dein Leserecht")).toBeInTheDocument();
    expect(screen.queryByText("Nichts freigegeben")).not.toBeInTheDocument();
    expect(screen.queryByText("Keine Abgabe gewählt")).not.toBeInTheDocument();
  });
});
