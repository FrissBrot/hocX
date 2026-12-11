import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentAsset } from "@/lib/documents/api";
import type { BrandTokens } from "@/lib/documents/layout";
import studio from "@/lib/documents/test/studio-catalog.generated.json";

import { BrandIdentity, footerFields, toggleFooterField, withIdentityDefaults } from "./brand-identity";

const api = vi.hoisted(() => ({ studioApi: { uploadAsset: vi.fn() } }));
const details = vi.hoisted(() => ({ value: null as Record<string, string> | null }));
vi.mock("@/lib/organization-details", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/organization-details")>()),
  useOrganizationDetailsValue: () => details.value,
}));
const { toast } = vi.hoisted(() => ({ toast: vi.fn() }));
vi.mock("@/lib/documents/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/documents/api")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

function asset(id: string, overrides: Partial<DocumentAsset> = {}): DocumentAsset {
  return { id, kind: "image", category: "logo", name: id, original_name: null, mime_type: "image/png", file_size_bytes: 1, width_px: 10, height_px: 10, font_family: null, content_url: `/api/document-assets/${id}/content`, created_at: "", ...overrides };
}

let latest: BrandTokens | null = null;

function Harness({ initial, initialAssets = [] }: { initial?: BrandTokens; initialAssets?: DocumentAsset[] }) {
  const [tokens, setTokens] = useState<BrandTokens>(() => withIdentityDefaults((initial ?? studio.brand_tokens) as BrandTokens));
  const [assets, setAssets] = useState<DocumentAsset[]>(initialAssets);
  latest = tokens;
  return (
    <BrandIdentity
      tokens={tokens}
      onChange={(mutator) => setTokens((current) => { const next = structuredClone(current); mutator(next); return next; })}
      assets={assets}
      onAssetsChange={setAssets}
      renderSection={(section, title, body) => (
        <section aria-label={title} data-section={section}>
          {body}
        </section>
      )}
    />
  );
}

function choose(input: HTMLInputElement, file: File) {
  fireEvent.change(input, { target: { files: [file] } });
}

describe("BrandIdentity", () => {
  beforeEach(() => {
    api.studioApi.uploadAsset.mockReset();
    toast.mockReset();
    latest = null;
    details.value = null;
  });

  it("toggles footer fields in the fixed order and keeps unknown tokens usable", () => {
    const tokens = withIdentityDefaults({ ...(studio.brand_tokens as BrandTokens) });
    expect(footerFields(tokens)).toEqual(["address", "phone", "email", "website", "iban", "uid", "text"]);
    toggleFooterField(tokens, "iban", false);
    toggleFooterField(tokens, "iban", true);
    expect(footerFields(tokens)).toEqual(["address", "phone", "email", "website", "iban", "uid", "text"]);
    toggleFooterField(tokens, "phone", false);
    expect(footerFields(tokens)).not.toContain("phone");
  });

  it("uploads a dark-background logo into its own slot (keyboard: button opens the file dialog)", async () => {
    api.studioApi.uploadAsset.mockResolvedValue(asset("dark"));
    render(<Harness />);
    const button = screen.getAllByRole("button", { name: "Hochladen" })[1];
    button.focus();
    expect(document.activeElement).toBe(button);
    const input = button.parentElement!.querySelector('input[type="file"]') as HTMLInputElement;
    choose(input, new File(["x"], "hell.png", { type: "image/png" }));
    await waitFor(() => expect(latest?.assets.logo_alt).toBe("dark"));
    expect(api.studioApi.uploadAsset).toHaveBeenCalledWith(expect.any(File), "image", "logo");
    expect(latest?.assets.logo).toBe(null);
  });

  it("takes both pages of a letterhead PDF and switches stationery on", async () => {
    api.studioApi.uploadAsset.mockImplementation((_file: File, _kind: string, _category: string, _name: null, options: { pdfPage?: number }) =>
      Promise.resolve(asset(`page-${options?.pdfPage}`, { category: "letterhead" })),
    );
    render(<Harness />);
    const section = screen.getByRole("region", { name: "Briefpapier" });
    const input = section.querySelector('input[type="file"]') as HTMLInputElement;
    choose(input, new File(["%PDF-1.7"], "briefpapier.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(latest?.assets.letterhead).toBe("page-1"));
    expect(latest?.assets.letterhead_follow).toBe("page-2");
    expect(latest?.layout.stationery?.enabled).toBe(true);
  });

  it("only uploads a font after the licence is confirmed", async () => {
    api.studioApi.uploadAsset.mockResolvedValue(asset("font-1", { kind: "font", category: "font", font_family: "Hausschrift" }));
    render(<Harness />);
    const upload = screen.getByRole("button", { name: "Schriftdatei wählen" });
    expect(upload).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Lizenz/ }));
    expect(upload).not.toBeDisabled();
    const input = upload.parentElement!.querySelector('input[type="file"]') as HTMLInputElement;
    choose(input, new File(["wOF2"], "Hausschrift.woff2"));
    await waitFor(() => expect(latest?.typography.heading.asset_ids).toEqual(["font-1"]));
    expect(latest?.typography.body.asset_ids).toEqual(["font-1"]);
    expect(api.studioApi.uploadAsset).toHaveBeenCalledWith(expect.any(File), "font", "font", null, { licenseConfirmed: true });
  });

  it("zeigt die Fusszeile aus den Organisationsangaben und übersteuert nur bewusst (1.15)", async () => {
    details.value = {
      street: "Sagengässli", house_number: "4A", address_extra: "", postal_code: "6072", city: "Sachseln", country: "CH",
      phone: "041 000 00 00", email: "info@verein.example", website: "", bank_name: "", iban: "", uid: "", footer_note: "",
    };
    render(<Harness />);
    const section = screen.getByRole("region", { name: "Fusszeile A4" });
    expect(section.textContent).toContain("Sagengässli 4A, 6072 Sachseln");
    expect(section.textContent).toContain("041 000 00 00");
    // Keine Checkboxen mehr: Schalter für die ganze Fusszeile und je Angabe
    expect(section.querySelectorAll('input[type="checkbox"]:not([role="switch"])')).toHaveLength(0);
    fireEvent.click(screen.getByRole("switch", { name: "Telefon anzeigen" }));
    expect(latest?.layout.header_footer.footer_fields).not.toContain("phone");

    // E-Mail übersteuern: mit dem Organisationswert vorbelegt, eigener Wert bleibt im Profil
    fireEvent.click(screen.getByRole("button", { name: "E-Mail nur hier übersteuern" }));
    const email = await screen.findByRole("textbox", { name: "E-Mail" });
    expect((email as HTMLInputElement).value).toBe("info@verein.example");
    fireEvent.change(email, { target: { value: "kasse@verein.example" } });
    expect(latest?.organization.email).toBe("kasse@verein.example");
    fireEvent.click(screen.getByRole("button", { name: "E-Mail: wieder aus den Organisationsangaben" }));
    expect(latest?.organization.email).toBe("");

    // Adresse in Teilen übersteuern, Freitext vor 1.15 wird geleert
    fireEvent.click(screen.getByRole("button", { name: "Adresse nur hier übersteuern" }));
    const city = await screen.findByRole("textbox", { name: "Ort" });
    fireEvent.change(city, { target: { value: "Sarnen" } });
    expect(latest?.organization).toMatchObject({ street: "Sagengässli", house_number: "4A", postal_code: "6072", city: "Sarnen", address: "" });

    fireEvent.click(screen.getByRole("radio", { name: "Mehrzeilig" }));
    expect(latest?.layout.header_footer.footer_address_format).toBe("multi");
  });

  it("Signet und Hauptlogo folgen dem Logo der Organisation, bis ein eigenes gewählt ist", () => {
    const tenantLogo = asset("org-logo", { tenant_logo: true });
    const own = asset("own-mark");
    const tokens = withIdentityDefaults(studio.brand_tokens as BrandTokens);
    tokens.assets.logo_mark = "own-mark";
    tokens.assets.logo = null;
    render(<Harness initial={tokens} initialAssets={[tenantLogo, own]} />);
    const section = screen.getByRole("region", { name: "Logos" });
    expect(section.querySelectorAll('img[src="/api/document-assets/org-logo/content"]').length).toBe(1);
    expect(screen.getAllByText("Folgt dem Logo der Organisation.")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Signet (quadratisch): wieder das Logo der Organisation verwenden" }));
    expect(latest?.assets.logo_mark).toBe(null);
    expect(screen.getAllByText("Folgt dem Logo der Organisation.")).toHaveLength(2);
  });
});
