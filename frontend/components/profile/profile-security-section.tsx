"use client";

import { useState } from "react";

import { MfaProfilePanel } from "@/components/security/mfa-profile-panel";
import { PasswordChangePanel } from "@/components/security/password-change-panel";
import { SecurityActivityPanel } from "@/components/security/security-activity-panel";
import { SessionsPanel } from "@/components/security/sessions-panel";

/** Bereich «Sicherheit»: zweiter Faktor (mit Statusstreifen), Passwort, Geräte, Sicherheitsaktivität. */
export function ProfileSecuritySection() {
  const [sessionCount, setSessionCount] = useState<number | null>(null);
  return (
    <>
      <MfaProfilePanel open sessionCount={sessionCount} />
      <PasswordChangePanel />
      <SessionsPanel open onCount={setSessionCount} />
      <SecurityActivityPanel open />
    </>
  );
}
