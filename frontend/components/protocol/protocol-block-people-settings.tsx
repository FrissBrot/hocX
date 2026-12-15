"use client";

import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { PEOPLE_CONTACT_COLUMNS, peopleListColumn } from "@/lib/protocol/people-block";

// Einstellungen des Blocks «Personen anzeigen» (1.17, P4) im Seitenbereich. Teil des nachgeladenen
// Einstellungs-Chunks (protocol-block-settings.tsx). Backend: people_block_service.clean_settings
// (prüft Listen, Kreise und das Recht für Kontaktspalten erneut), Auswahl aus /people-block-options.

type Options = {
  lists: { id: string; name: string; label: string; entries: { id: string; label: string }[] }[];
  circles: { id: string; name: string }[];
  can_contact_details: boolean;
};

type Readers = { total: number; ready: number; circle: string | null } | null;

type Props = {
  /** Block (public_id): für die Zahl der möglichen Leser («vertraulich», 1.18) */
  blockId?: string;
  config: Record<string, unknown>;
  onSave: (patch: { people: Record<string, unknown> }) => Promise<void>;
};

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function PeopleSettings({ blockId, config, onSave }: Props) {
  const t = useTranslations("protocols.editor.blocks.people");
  const ids = useId();
  const [options, setOptions] = useState<Options | null>(null);
  const [failed, setFailed] = useState(false);
  const [readers, setReaders] = useState<Readers>(null);

  useEffect(() => {
    let active = true;
    browserApiFetch<Options>("/api/people-block-options")
      .then((result) => { if (active) setOptions(result); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, []);

  const hasContacts = Array.isArray(config.people_columns) && (config.people_columns as string[]).some((key) => (PEOPLE_CONTACT_COLUMNS as readonly string[]).includes(key));
  // Wer das Protokoll dann lesen könnte: nur Zahlen, erst wenn Kontaktspalten gewählt sind
  useEffect(() => {
    if (!blockId || !hasContacts) return;
    let active = true;
    browserApiFetch<{ readers: Readers }>(`/api/protocol-element-blocks/${encodeURIComponent(blockId)}/people-readers`)
      .then((result) => { if (active) setReaders(result.readers); })
      .catch(() => { if (active) setReaders(null); });
    return () => { active = false; };
  }, [blockId, hasContacts]);

  const source = text(config.people_source) || "members";
  const columns = Array.isArray(config.people_columns) ? (config.people_columns as string[]) : [];
  const display = text(config.people_display) || "table";
  const sort = text(config.people_sort) || "last_name";
  const save = (people: Record<string, unknown>) => void onSave({ people });
  const lists = options?.lists ?? [];
  const sourceList = lists.find((list) => list.id === text(config.people_list_id));
  const canContacts = options?.can_contact_details === true;
  const chosenContacts = columns.filter((key) => (PEOPLE_CONTACT_COLUMNS as readonly string[]).includes(key));

  // Spalten in fester Reihenfolge: Übername, Profil-Listen, Kontaktdaten
  const columnChoices: { key: string; label: string }[] = [
    { key: "nickname", label: t("column.nickname") },
    ...lists.map((list) => ({ key: peopleListColumn(list.id), label: list.label })),
    ...PEOPLE_CONTACT_COLUMNS.map((key) => ({ key, label: t(`column.${key}`) })),
  ];
  const isContact = (key: string) => (PEOPLE_CONTACT_COLUMNS as readonly string[]).includes(key);

  function toggle(key: string, checked: boolean) {
    const next = columnChoices.map((choice) => choice.key).filter((choiceKey) => (choiceKey === key ? checked : columns.includes(choiceKey)));
    save({ columns: next, ...(checked || sort !== key ? {} : { sort: "last_name" }) });
  }

  if (failed) return <StatusBanner tone="error" message={t("optionsFailed")} />;

  return (
    <>
      <section className="popup-section" aria-labelledby={`${ids}-who`}>
        <h3 className="popup-section-title" id={`${ids}-who`}>{t("who")}</h3>
        <label className="field-stack">
          <span className="field-label">{t("source")}</span>
          <Select value={source} onChange={(event) => save({ source: event.target.value })}>
            <option value="members">{t("sourceMembers")}</option>
            <option value="participants">{t("sourceParticipants")}</option>
            {options?.circles.length || source === "circle" ? <option value="circle">{t("sourceCircle")}</option> : null}
            <option value="profile_list">{t("sourceProfileList")}</option>
          </Select>
        </label>
        {source === "circle" ? (
          <label className="field-stack">
            <span className="field-label">{t("circle")}</span>
            <Select value={text(config.people_circle_id)} onChange={(event) => save({ circle_id: event.target.value || null })}>
              <option value="">{t("choose")}</option>
              {(options?.circles ?? []).map((circle) => <option key={circle.id} value={circle.id}>{circle.name}</option>)}
            </Select>
          </label>
        ) : null}
        {source === "profile_list" ? (
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("list")}</span>
              <Select value={text(config.people_list_id)} onChange={(event) => save({ list_id: event.target.value || null })}>
                <option value="">{t("choose")}</option>
                {lists.map((list) => <option key={list.id} value={list.id}>{list.name}</option>)}
              </Select>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("entry")}</span>
              <Select value={text(config.people_entry_id)} disabled={!sourceList} onChange={(event) => save({ entry_id: event.target.value || null })}>
                <option value="">{t("allEntries")}</option>
                {(sourceList?.entries ?? []).map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
              </Select>
            </label>
          </div>
        ) : null}
      </section>

      <section className="popup-section" aria-labelledby={`${ids}-columns`}>
        <h3 className="popup-section-title" id={`${ids}-columns`}>{t("columns")}</h3>
        <ul className="protocol-link-field-list">
          <li className="protocol-link-field-row">
            <label className="checkbox-row">
              <input type="checkbox" checked disabled />
              <span>{t("column.name")}</span>
            </label>
          </li>
          {columnChoices.map((choice) => (
            <li key={choice.key} className="protocol-link-field-row">
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={columns.includes(choice.key)}
                  disabled={isContact(choice.key) && !canContacts && !columns.includes(choice.key)}
                  onChange={(event) => toggle(choice.key, event.target.checked)}
                />
                <span>{choice.label}</span>
                {isContact(choice.key) ? <Badge variant="warning">{t("confidentialChip")}</Badge> : null}
              </label>
              {isContact(choice.key) && !canContacts && !columns.includes(choice.key) ? <span className="field-help">{t("contactNeedsRight")}</span> : null}
            </li>
          ))}
        </ul>
        {chosenContacts.length > 0 ? (
          <StatusBanner
            tone="warning"
            message={readers
              ? t("contactsConfidentialReaders", { columns: chosenContacts.map((key) => t(`column.${key}`)).join(", "), ready: readers.ready, total: readers.total, circle: readers.circle ?? "" })
              : t("contactsConfidential", { columns: chosenContacts.map((key) => t(`column.${key}`)).join(", ") })}
          />
        ) : canContacts ? <span className="field-help">{t("contactsBefore")}</span> : null}
        {canContacts ? <span className="field-help">{t("contactsFrozen")}</span> : null}
      </section>

      <section className="popup-section" aria-labelledby={`${ids}-display`}>
        <h3 className="popup-section-title" id={`${ids}-display`}>{t("display")}</h3>
        <SegmentedControl
          className="popup-segment-full"
          aria-labelledby={`${ids}-display`}
          value={display}
          onChange={(value) => save({ display: value })}
          options={[
            { value: "table", label: t("displayTable") },
            { value: "groups", label: t("displayGroups") },
            { value: "names", label: t("displayNames") },
          ]}
        />
        {display !== "table" ? (
          <>
            <label className="field-stack">
              <span className="field-label">{t("groupBy")}</span>
              <Select value={text(config.people_group_list_id)} onChange={(event) => save({ group_list_id: event.target.value || null })}>
                <option value="">{t("noGroups")}</option>
                {lists.map((list) => <option key={list.id} value={list.id}>{list.label}</option>)}
              </Select>
              <span className="field-help">{t("groupHelp")}</span>
            </label>
            {config.people_group_list_id ? (
              <Switch checked={config.people_show_vacant === true} onChange={(checked) => save({ show_vacant: checked })} label={t("showVacant")} />
            ) : null}
          </>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("sort")}</span>
          <Select value={sort} onChange={(event) => save({ sort: event.target.value })}>
            <option value="last_name">{t("sortLastName")}</option>
            <option value="first_name">{t("sortFirstName")}</option>
            {columnChoices
              .filter((choice) => columns.includes(choice.key) && choice.key !== "address" && choice.key !== "phone")
              .map((choice) => <option key={choice.key} value={choice.key}>{choice.label}</option>)}
          </Select>
        </label>
        <StatusBanner tone="info" message={t("asOfHelp")} />
      </section>
    </>
  );
}
