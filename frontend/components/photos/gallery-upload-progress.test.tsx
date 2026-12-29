import { render, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));
import { GalleryUploadProgress } from "./gallery-upload-progress";

it("reports duplicates even when the queued upload finished before the first poll", async () => {
  const detail = { id: "fast-job", errors: ["foto.jpg: Exaktes Duplikat"], imported_items: [] };
  fetchMock.mockImplementation(async (url: string) => url.endsWith("/fast-job") ? detail : []);
  const onJobDone = vi.fn();
  const view = render(<GalleryUploadProgress onJobDone={onJobDone} />);
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  view.rerender(<GalleryUploadProgress queuedJobId="fast-job" onJobDone={onJobDone} />);
  await waitFor(() => expect(onJobDone).toHaveBeenCalledWith(detail));
  expect(onJobDone).toHaveBeenCalledTimes(1);
  view.unmount();
});

it("keeps polling an active job after one failed poll (short network drop)", async () => {
  vi.useFakeTimers();
  try {
    fetchMock.mockReset();
    const job = { id: "slow-job" };
    const detail = { id: "slow-job", errors: [], imported_items: [] };
    let polls = 0;
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/slow-job")) return detail;
      polls += 1;
      if (polls === 1) return [job];
      if (polls === 2) throw new Error("Failed to fetch");
      return [];
    });
    const onJobDone = vi.fn();
    const view = render(<GalleryUploadProgress onJobDone={onJobDone} />);
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(3000); // zweiter Durchgang scheitert
    await vi.advanceTimersByTimeAsync(30_000); // danach muss es weitergehen
    expect(onJobDone).toHaveBeenCalledWith(detail);
    view.unmount();
  } finally {
    vi.useRealTimers();
  }
});
