"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { KeywordInput } from "@/components/ui/keyword-input";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { EDITOR_BLOCK_TYPES } from "@/components/protocol/protocol-block-actions";
import type { ProtocolElement } from "@/types/api";

// Einstellungen eines Blocks im Protokoll-Editor (1.16). Wird erst beim Öffnen nachgeladen
// (import() im Editor, Budget der Protokollseite). Jede Änderung speichert sofort (API PATCH
// /protocol-element-blocks/{id}/settings) und gilt nur in diesem Protokoll.

type Block = ProtocolElement["blocks"][number];

export type BlockSettingsPatch = {
  block_title?: string;
  export_visible?: boolean;
  title_as_subtitle?: boolean;
  todo_due_tag_filter?: string;
  event_filter?: Record<string, unknown>;
  event_display?: Record<string, boolean>;
};

type Props = {
  block: Block;
  templateHref: string | null;
  onClose: () => void;
  onSave: (patch: BlockSettingsPatch) => Promise<boolean>;
  onReset: () => Promise<void>;
};

const EVENT_COLUMNS = [
  "event_show_date",
  "event_show_end_date",
  "event_show_title",
  "event_show_tag",
  "event_show_tag_colors",
  "event_show_description",
  "event_show_location",
  "event_show_organizers",
  "event_show_participant_count",
] as const;

/** Typbezeichnung wie im Blockkopf (protocols.blockType*). */
function blockTypeLabel(t: (key: string) => string, code: string): string {
  const labels: Record<string, string> = {
    text: t("blockTypeText"), static_text: t("blockTypeText"), todo: t("blockTypeTodo"), image: t("blockTypeImage"),
    event_list: t("eventsLabel"), form: t("blockTypeForm"), attendance: t("blockTypeAttendance"), matrix: t("blockTypeMatrix"),
    session_date: t("blockTypeSessionDate"), finance_balance: t("blockTypeFinanceBalance"),
    finance_transactions: t("blockTypeFinanceTransactions"), fine_list: t("blockTypeFineList"), chart: t("blockTypeChart"),
    entry_exit: t("blockTypeEntryExit"), bullet_list: t("blockTypeBulletList"), display: t("blockTypeDisplay"),
  };
  return labels[code] ?? code;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

export function ProtocolBlockSettings({ block, templateHref, onClose, onSave, onReset }: Props) {
  const t = useTranslations("protocols.editor.blocks");
  const tTypes = useTranslations("protocols");
  const code = block.element_type_code ?? "";
  const config = asRecord(block.configuration_snapshot_json);
  const editable = (EDITOR_BLOCK_TYPES as readonly string[]).includes(code);
  const fromTemplate = block.origin !== "protocol";
  const [title, setTitle] = useState(block.block_title_snapshot ?? block.title_snapshot ?? "");
  const [dueTag, setDueTag] = useState(String(config.todo_due_tag_filter ?? ""));
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const filter = asRecord(config.event_filter);
  const range = asRecord(filter.range);
  const typeLabel = blockTypeLabel(tTypes, code);

  async function save(patch: BlockSettingsPatch) {
    setState("saving");
    setState((await onSave(patch)) ? "saved" : "error");
  }

  function saveFilter(next: Record<string, unknown>) {
    void save({ event_filter: { ...filter, ...next } });
  }

  const pdfSection = (
    <fieldset className="protocol-block-settings-group">
      <legend className="field-label">{t("settings.output")}</legend>
      <label className="checkbox-row">
        <input type="checkbox" checked={block.export_visible_snapshot} onChange={(e) => void save({ export_visible: e.target.checked })} />
        <span>{t("settings.exportVisible")}</span>
      </label>
      <span className="field-help">{t("settings.exportVisibleHelp")}</span>
      {editable ? (
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={config.title_as_subtitle !== false}
            onChange={(e) => void save({ title_as_subtitle: e.target.checked })}
          />
          <span>{t("settings.titleAsSubtitle")}</span>
        </label>
      ) : null}
    </fieldset>
  );

  return (
    <Modal open onClose={onClose} title={t("settings.title", { type: typeLabel })} description={title || undefined}>
      <div className="grid">
        {fromTemplate && editable ? (
          <div>
            <p className="field-help">{t("settings.fromTemplate")}</p>
            {block.config_customized ? (
              <button type="button" className="button-secondary u-justify-self-start" onClick={() => void onReset().then(() => setState("saved"))}>
                {t("settings.reset")}
              </button>
            ) : null}
          </div>
        ) : null}
        {!fromTemplate ? <p className="field-help">{t("settings.onlyHere")}</p> : null}
        {!editable ? (
          <StatusBanner tone="info" message={t("settings.templateOnly")} />
        ) : null}
        {!editable && templateHref ? (
          <a className="button-secondary u-justify-self-start" href={templateHref}>{t("settings.changeInTemplate")}</a>
        ) : null}

        {editable ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.blockTitle")}</span>
            <input
              value={title}
              maxLength={200}
              onChange={(e) => setTitle(e.target.value)}
              onBlur={() => { if (title !== (block.block_title_snapshot ?? block.title_snapshot ?? "")) void save({ block_title: title }); }}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.target as HTMLInputElement).blur(); } }}
            />
            <span className="field-help">{t("settings.blockTitleHelp")}</span>
          </label>
        ) : null}

        {code === "image" ? <p className="field-help">{t("settings.imageHelp")}</p> : null}

        {code === "todo" ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.dueTag")}</span>
            <input
              value={dueTag}
              maxLength={200}
              onChange={(e) => setDueTag(e.target.value)}
              onBlur={() => { if (dueTag !== String(config.todo_due_tag_filter ?? "")) void save({ todo_due_tag_filter: dueTag }); }}
            />
            <span className="field-help">{t("settings.dueTagHelp")}</span>
          </label>
        ) : null}

        {code === "event_list" ? (
          <>
            <fieldset className="protocol-block-settings-group">
              <legend className="field-label">{t("settings.whichEvents")}</legend>
              <label className="field-stack">
                <span className="field-label">{t("settings.range")}</span>
                <Select value={String(range.mode ?? "all")} onChange={(e) => saveFilter({ range: { ...range, mode: e.target.value } })}>
                  <option value="future">{t("settings.rangeFuture")}</option>
                  <option value="past">{t("settings.rangePast")}</option>
                  <option value="all">{t("settings.rangeAll")}</option>
                  <option value="window">{t("settings.rangeWindow")}</option>
                </Select>
              </label>
              {range.mode === "window" ? (
                <div className="two-col">
                  <label className="field-stack">
                    <span className="field-label">{t("settings.windowStart")}</span>
                    <input
                      type="number"
                      inputMode="numeric"
                      defaultValue={Number(range.start_days ?? 0)}
                      onBlur={(e) => saveFilter({ range: { ...range, start_days: Number(e.target.value) || 0 } })}
                    />
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("settings.windowEnd")}</span>
                    <input
                      type="number"
                      inputMode="numeric"
                      defaultValue={Number(range.end_days ?? 14)}
                      onBlur={(e) => saveFilter({ range: { ...range, end_days: Number(e.target.value) || 0 } })}
                    />
                  </label>
                </div>
              ) : null}
              <div className="field-stack">
                <span className="field-label" aria-hidden="true">{t("settings.tags")}</span>
                <KeywordInput
                  label={t("settings.tags")}
                  value={Array.isArray(filter.tags) ? (filter.tags as string[]) : []}
                  onChange={(tags) => saveFilter({ tags })}
                />
              </div>
              <div className="two-col">
                <label className="field-stack">
                  <span className="field-label">{t("settings.limit")}</span>
                  <input
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={500}
                    defaultValue={filter.limit == null ? "" : Number(filter.limit)}
                    onBlur={(e) => saveFilter({ limit: e.target.value ? Math.min(500, Math.max(1, Number(e.target.value))) : null })}
                  />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("settings.sort")}</span>
                  <Select value={String(filter.sort ?? "asc")} onChange={(e) => saveFilter({ sort: e.target.value })}>
                    <option value="asc">{t("settings.sortAsc")}</option>
                    <option value="desc">{t("settings.sortDesc")}</option>
                  </Select>
                </label>
              </div>
              <label className="checkbox-row">
                <input type="checkbox" checked={filter.include_holidays === true} onChange={(e) => saveFilter({ include_holidays: e.target.checked })} />
                <span>{t("settings.holidays")}</span>
              </label>
            </fieldset>
            <fieldset className="protocol-block-settings-group">
              <legend className="field-label">{t("settings.columns")}</legend>
              {EVENT_COLUMNS.map((key) => (
                <label className="checkbox-row" key={key}>
                  <input
                    type="checkbox"
                    checked={config[key] === true || (config[key] === undefined && ["event_show_date", "event_show_title", "event_show_tag"].includes(key))}
                    onChange={(e) => void save({ event_display: { [key]: e.target.checked } })}
                  />
                  <span>{t(`settings.column.${key}`)}</span>
                </label>
              ))}
              <label className="checkbox-row">
                <input type="checkbox" checked={config.event_gray_past !== false} onChange={(e) => void save({ event_display: { event_gray_past: e.target.checked } })} />
                <span>{t("settings.grayPast")}</span>
              </label>
              <label className="checkbox-row">
                <input type="checkbox" checked={config.event_show_cancelled === true} onChange={(e) => void save({ event_display: { event_show_cancelled: e.target.checked } })} />
                <span>{t("settings.showCancelled")}</span>
              </label>
            </fieldset>
          </>
        ) : null}

        {pdfSection}
        <p className="field-help" aria-live="polite">
          {state === "saving" ? t("settings.saving") : state === "error" ? t("settings.failed") : state === "saved" ? t("settings.saved") : t("settings.autosave")}
        </p>
      </div>
    </Modal>
  );
}
