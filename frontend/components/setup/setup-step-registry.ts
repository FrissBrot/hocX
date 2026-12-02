import type { ComponentType } from "react";

import type { SetupStepKey } from "@/types/api";

import type { SetupStepProps } from "./setup-step-form";
import { AvvStep, BrandStep, ProfilStep } from "./steps/org-steps";
import { CycleStep, EventsStep, PackagesStep, TemplateStep } from "./steps/meet-steps";
import { InviteStep, MembersStep, RolesStep } from "./steps/people-steps";
import {
  AbgabeboxStep,
  ClaudeStep,
  DomainStep,
  FilesStep,
  FinanceStep,
  KasseStep,
  MobileStep,
  MprofileStep,
  NotifyStep,
  PhotosStep,
  SecurityStep,
  WorkStep,
} from "./steps/info-steps";

/**
 * Schritt-Schlüssel (Katalog im Backend, services/setup/catalog.py) → Komponente. Ein neuer
 * Schritt im Katalog ohne Eintrag hier erscheint im Assistenten nicht (siehe setup-wizard.tsx).
 */
export const SETUP_STEP_COMPONENTS: Record<SetupStepKey, ComponentType<SetupStepProps>> = {
  profil: ProfilStep,
  brand: BrandStep,
  avv: AvvStep,
  members: MembersStep,
  roles: RolesStep,
  invite: InviteStep,
  cycle: CycleStep,
  template: TemplateStep,
  events: EventsStep,
  packages: PackagesStep,
  files: FilesStep,
  photos: PhotosStep,
  finance: FinanceStep,
  abgabebox: AbgabeboxStep,
  domain: DomainStep,
  claude: ClaudeStep,
  security: SecurityStep,
  mobile: MobileStep,
  mprofile: MprofileStep,
  work: WorkStep,
  kasse: KasseStep,
  notify: NotifyStep,
};
