import { describe, expect, it } from "vitest";

import type { PublicPlan, PublicPlanComparison } from "@/types/api";

import { featureAvailability, languageSentence } from "./facts";

function plan(code: string, features: string[]): PublicPlan {
  return { code, name: code, description: null, price_monthly_rp: 100, price_yearly_rp: null, included_user_limit: null, included_storage_bytes: null, is_featured: false, nonprofit_only: false, features: features.map((f) => ({ code: f, name: f })) };
}

const comparison: PublicPlanComparison = {
  plans: [plan("Basis", ["finance"]), plan("Plus", ["finance", "abgabebox"])],
  features: [{ code: "custom_domain", name: "Domain", description: null, module: "administration", standalone_price_monthly_rp: 900 }],
};

describe("featureAvailability", () => {
  it("leitet «in jedem Abo», «ab Abo», «Zusatz» und «nicht buchbar» aus dem Katalog ab", () => {
    expect(featureAvailability("finance", comparison)).toEqual({ kind: "all" });
    expect(featureAvailability("abgabebox", comparison)).toEqual({ kind: "plan", plan: "Plus" });
    expect(featureAvailability("custom_domain", comparison)).toEqual({ kind: "addon" });
    expect(featureAvailability("claude_access", comparison)).toEqual({ kind: "unavailable" });
  });

  it("verspricht ohne Katalog nichts Falsches", () => {
    expect(featureAvailability("abgabebox", { plans: [], features: [] })).toEqual({ kind: "all" });
  });
});

describe("languageSentence", () => {
  it("nennt die Sprachen in der UI-Sprache", () => {
    expect(languageSentence(["de", "fr"], "de-CH")).toBe("Deutsch und Französisch");
    expect(languageSentence(["de", "en", "fr"], "en-GB")).toBe("German, English and French");
  });
});
