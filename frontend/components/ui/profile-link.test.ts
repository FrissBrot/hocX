import { describe, expect, it } from "vitest";
import { profileHrefFromLink, profileSectionFromPath } from "@/lib/profile/sections";

describe("Direktlink ins Profil (Link im Fuss der Benachrichtigungs-Mails)", () => {
  it("öffnet den Bereich Benachrichtigungen, sonst das Profil", () => {
    expect(profileHrefFromLink("notifications")).toBe("/profile/notifications");
    expect(profileHrefFromLink("profile")).toBe("/profile");
    expect(profileHrefFromLink("<script>")).toBe("/profile");
    expect(profileHrefFromLink("//evil.example")).toBe("/profile");
  });

  it("öffnet aus den Sicherheitsmails den Bereich Sicherheit", () => {
    expect(profileHrefFromLink("security")).toBe("/profile/security");
  });

  it("öffnet den Bereich Verbindungen", () => {
    expect(profileHrefFromLink("connections")).toBe("/profile/connections");
  });
});

describe("Bereich der Profilseite aus dem Pfad", () => {
  it("erkennt die Bereiche und nur Profilpfade", () => {
    expect(profileSectionFromPath("/profile")).toBe("profile");
    expect(profileSectionFromPath("/profile/security")).toBe("security");
    expect(profileSectionFromPath("/profile/data")).toBe("data");
    expect(profileSectionFromPath("/profile/connections")).toBe("connections");
    expect(profileSectionFromPath("/profile/connections/x")).toBe("connections");
    expect(profileSectionFromPath("/profile/connectionsx")).toBe("profile");
    expect(profileSectionFromPath("/profiles")).toBeNull();
    expect(profileSectionFromPath("/connections")).toBeNull();
  });
});
