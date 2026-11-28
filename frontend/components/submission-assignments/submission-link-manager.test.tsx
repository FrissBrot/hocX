import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

vi.mock("@/contexts/confirm-context", () => ({
  useConfirm: () => confirmMock,
}));

import { SubmissionLinkManager } from "./submission-link-manager";
import { defaultLinkExpiryDate } from "@/lib/public-links/default-expiry";
import { SubmissionLink } from "@/types/api";

const link = (overrides: Partial<SubmissionLink> = {}): SubmissionLink => ({
  id: "link-1",
  name: "Standard",
  is_default: true,
  token: "tok-standard",
  url: "https://upload.example.com/tok-standard",
  assignment_count: 2,
  created_at: "2026-09-19T10:00:00Z",
  expires_at: null,
  expired: false,
  ...overrides,
});

describe("SubmissionLinkManager", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
    confirmMock.mockReset();
  });

  it("shows each link by its clear name, marks the default and shows the full random URL", () => {
    render(
      <SubmissionLinkManager
        links={[link(), link({ id: "link-2", name: "Eltern", is_default: false, url: "https://upload.example.com/tok-eltern" })]}
        onLinksChange={() => {}}
        onLinkRemoved={() => {}}
      />
    );

    expect(screen.getByText("Eltern")).toBeTruthy();
    expect(screen.getAllByText("Standard").length).toBe(2); // name + default badge
    expect(screen.getByText("https://upload.example.com/tok-eltern")).toBeTruthy();
    expect(screen.getAllByText("2 Abgaben").length).toBe(2);
  });

  it("creates a link from just a name - the token is generated server-side", async () => {
    const created = link({ id: "link-3", name: "Leiterteam", is_default: false, url: "https://upload.example.com/tok-3" });
    browserApiFetchMock.mockResolvedValue(created);
    const onLinksChange = vi.fn();

    render(<SubmissionLinkManager links={[link()]} onLinksChange={onLinksChange} onLinkRemoved={() => {}} />);

    fireEvent.change(screen.getByPlaceholderText(/Name, z\. B\./), { target: { value: "Leiterteam" } });
    fireEvent.click(screen.getByRole("button", { name: "Link erstellen" }));

    await waitFor(() => expect(onLinksChange).toHaveBeenCalledWith([link(), created]));
    const [url, init] = browserApiFetchMock.mock.calls[0];
    expect(url).toBe("/api/submission-links");
    // Standardfrist als Vorschlag mitgeschickt, nicht unbefristet (ABG-002)
    expect(JSON.parse(init.body)).toEqual({ name: "Leiterteam", is_default: false, expires_at: defaultLinkExpiryDate(), unlimited: false });
  });

  it("creates an unlimited link only after the switch was turned on (keyboard reachable)", async () => {
    browserApiFetchMock.mockResolvedValue(link({ id: "link-4", name: "Dauerlink", is_default: false }));

    render(<SubmissionLinkManager links={[]} onLinksChange={() => {}} onLinkRemoved={() => {}} />);

    const unlimited = screen.getByRole("switch", { name: /Unbefristet/ });
    expect(unlimited).not.toBeChecked();
    unlimited.focus();
    expect(document.activeElement).toBe(unlimited);
    fireEvent.click(unlimited);
    fireEvent.change(screen.getByPlaceholderText(/Name, z\. B\./), { target: { value: "Dauerlink" } });
    fireEvent.click(screen.getByRole("button", { name: "Link erstellen" }));

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledTimes(1));
    expect(JSON.parse(browserApiFetchMock.mock.calls[0][1].body)).toEqual({ name: "Dauerlink", is_default: false, expires_at: null, unlimited: true });
  });

  it("marks expired, limited and unlimited links", () => {
    render(
      <SubmissionLinkManager
        links={[
          link({ id: "a", name: "Alt", is_default: false, expires_at: "2026-01-31T22:59:59Z", expired: true }),
          link({ id: "b", name: "Lager", is_default: false, expires_at: "2030-06-30T21:59:59Z" }),
          link({ id: "c", name: "Dauer", is_default: false }),
        ]}
        onLinksChange={() => {}}
        onLinkRemoved={() => {}}
      />
    );

    expect(screen.getByText("Abgelaufen")).toBeTruthy();
    expect(screen.getByText("Gültig bis 30.06.2030")).toBeTruthy();
    // Badge des unbefristeten Links + Schalter im Formular
    expect(screen.getAllByText("Unbefristet").length).toBe(2);
  });

  it("saves a changed expiry and clears it with an empty date", async () => {
    const limited = link({ id: "b", name: "Lager", is_default: false, expires_at: "2030-06-30T21:59:59Z" });
    browserApiFetchMock.mockResolvedValue({ ...limited, expires_at: null });
    const onLinksChange = vi.fn();

    render(<SubmissionLinkManager links={[limited]} onLinksChange={onLinksChange} onLinkRemoved={() => {}} />);

    const save = screen.getByRole("button", { name: "Frist speichern" });
    expect(save).toBeDisabled();
    const field = screen.getByLabelText("Gültig bis für Link «Lager»");
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.blur(field);
    await waitFor(() => expect(save).not.toBeDisabled());
    fireEvent.click(save);

    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = browserApiFetchMock.mock.calls[0];
    expect(url).toBe("/api/submission-links/b");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toEqual({ expires_at: null });
    await waitFor(() => expect(onLinksChange).toHaveBeenCalled());
  });

  it("does not delete without confirmation", async () => {
    confirmMock.mockResolvedValue(false);
    const onLinkRemoved = vi.fn();

    render(<SubmissionLinkManager links={[link()]} onLinksChange={() => {}} onLinkRemoved={onLinkRemoved} />);
    fireEvent.click(screen.getByRole("button", { name: "Löschen" }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    expect(browserApiFetchMock).not.toHaveBeenCalled();
    expect(onLinkRemoved).not.toHaveBeenCalled();
  });

  it("warns about affected Abgaben, then deletes and tells the parent", async () => {
    confirmMock.mockResolvedValue(true);
    browserApiFetchMock.mockResolvedValue({ message: "Link gelöscht" });
    const onLinksChange = vi.fn();
    const onLinkRemoved = vi.fn();

    render(<SubmissionLinkManager links={[link()]} onLinksChange={onLinksChange} onLinkRemoved={onLinkRemoved} />);
    fireEvent.click(screen.getByRole("button", { name: "Löschen" }));

    await waitFor(() => expect(onLinkRemoved).toHaveBeenCalledWith("link-1"));
    expect(confirmMock.mock.calls[0][0].message).toContain("2 Abgaben sind darüber erreichbar");
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/submission-links/link-1", { method: "DELETE" });
    expect(onLinksChange).toHaveBeenCalledWith([]);
  });

  it("keeps a single default link after making another one the default", async () => {
    const other = link({ id: "link-2", name: "Eltern", is_default: false });
    browserApiFetchMock.mockResolvedValue({ ...other, is_default: true });
    const onLinksChange = vi.fn();

    render(<SubmissionLinkManager links={[link(), other]} onLinksChange={onLinksChange} onLinkRemoved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Als Standard festlegen" }));

    await waitFor(() => expect(onLinksChange).toHaveBeenCalled());
    const next = onLinksChange.mock.calls[0][0] as SubmissionLink[];
    expect(next.filter((item) => item.is_default).map((item) => item.id)).toEqual(["link-2"]);
  });
});
