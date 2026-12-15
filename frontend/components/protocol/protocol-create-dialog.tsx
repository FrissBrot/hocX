"use client";

import "@/app/styles/protocol-create.css";

import { FormEvent, KeyboardEvent, ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { NavIcon } from "@/components/ui/nav-icons";
import { SearchInput } from "@/components/ui/search-input";
import { useToast } from "@/contexts/toast-context";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { localIsoDate } from "@/lib/documents/todo-export-filter";
import { useProtocolCreation } from "@/lib/hooks/use-protocol-creation";
import { formatDate, formatShortWeekdayDate } from "@/lib/utils/format";
import type { TemplateSummary } from "@/types/api";

/** Bis zu so vielen Vorlagen erscheinen sie als Karten, darüber als Liste mit Suche (Design 1.17). */
export const TEMPLATE_CARD_LIMIT = 4;

type Suggestion = { templateId: string; next_session_date: string | null; source_protocol_date: string | null };

function addDays(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const next = new Date(Date.UTC(year, month - 1, day + days));
  return next.toISOString().slice(0, 10);
}

/** Treffer der Vorlagensuche hervorheben (ohne Gross-/Kleinschreibung). */
function highlight(name: string, query: string): ReactNode {
  const needle = query.trim().toLowerCase();
  if (!needle) return name;
  const index = name.toLowerCase().indexOf(needle);
  if (index < 0) return name;
  return (
    <>
      {name.slice(0, index)}
      <mark>{name.slice(index, index + needle.length)}</mark>
      {name.slice(index + needle.length)}
    </>
  );
}

type ProtocolCreateDialogProps = {
  templates: TemplateSummary[];
  preferredTemplateId?: string | null;
  onClose: () => void;
  /** Nach dem Anlegen: Liste nachführen, Hinweis, ins Protokoll wechseln. */
  onCreated: (protocolId: string) => void | Promise<void>;
  /** Smartphone: Bottom-Sheet, Vorlagen immer als Liste, ohne Word-Import (nur am Computer). */
  sheet?: boolean;
  /** Vorlagenliste beim Öffnen neu laden (Desktop: Seite kann lange offen sein). */
  reloadTemplates?: boolean;
};

/**
 * Dialog «Neues Protokoll» (1.17, Design «Protokoll erstellen»): Vorlage als Karten (bis 4) oder als
 * Liste mit Suche, Datum mit Schnellwahl und Vorschlag «Nächste Sitzung» aus der Vorlage, Hinweis bei
 * einem Protokoll derselben Vorlage am selben Datum, Vorschau von Nummer und Titel. Lädt per import()
 * erst beim Öffnen (eigenes CSS, das Budget der Protokollseite bleibt).
 */
export function ProtocolCreateDialog({ templates, preferredTemplateId, onClose, onCreated, sheet = false, reloadTemplates = false }: ProtocolCreateDialogProps) {
  const t = useTranslations("protocols.createDialog");
  const tb = useTranslations("protocols.builder");
  const tMobile = useTranslations("mobile");
  const locale = useLocale();
  const showToast = useToast();
  const formId = useId();
  const templateLabelId = useId();
  const numberErrorId = useId();
  const numberRef = useRef<HTMLInputElement | null>(null);
  const today = useMemo(() => localIsoDate(), []);
  const [list, setList] = useState(templates);
  const [templateId, setTemplateId] = useState(
    () => templates.find((template) => template.id === preferredTemplateId)?.id ?? templates[0]?.id ?? ""
  );
  const [date, setDate] = useState(today);
  const [dateTouched, setDateTouched] = useState(false);
  const [number, setNumber] = useState("");
  const [title, setTitle] = useState("");
  const [numberError, setNumberError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);

  const template = list.find((item) => item.id === templateId) ?? null;
  const autoNumber = !!template?.protocol_number_pattern?.trim();
  const autoTitle = !!template?.title_pattern?.trim();
  const suggestionReady = !!templateId && suggestion?.templateId === templateId;
  const nextSession = suggestionReady ? suggestion?.next_session_date ?? null : null;
  const { preview, previewState, rememberTemplate } = useProtocolCreation(suggestionReady, templateId, date);
  const existingId = preview?.existing_protocol_id ?? null;

  useEffect(() => {
    if (!reloadTemplates) return;
    let cancelled = false;
    void browserApiFetch<TemplateSummary[]>("/api/templates")
      .then((latest) => {
        if (cancelled || !Array.isArray(latest)) return;
        setList(latest);
        setTemplateId((current) => (latest.some((item) => item.id === current) ? current : latest[0]?.id ?? ""));
      })
      .catch(() => undefined); // Die bekannte Liste bleibt stehen
    return () => {
      cancelled = true;
    };
  }, [reloadTemplates]);

  // Vorschlag «Nächste Sitzung» der Vorlage; ein Wechsel der Vorlage setzt ihn neu, solange das
  // Datum nicht von Hand gewählt wurde.
  useEffect(() => {
    if (!templateId) return;
    const controller = new AbortController();
    const apply = (next: Suggestion) => {
      if (controller.signal.aborted) return;
      setSuggestion(next);
      if (!dateTouched) setDate(next.next_session_date ?? today);
    };
    void browserApiFetch<Omit<Suggestion, "templateId">>(
      `/api/protocols/create-suggestion?${new URLSearchParams({ template_id: templateId })}`,
      { signal: controller.signal }
    )
      .then((result) => apply({ templateId, next_session_date: result.next_session_date, source_protocol_date: result.source_protocol_date }))
      .catch(() => apply({ templateId, next_session_date: null, source_protocol_date: null }));
    return () => controller.abort();
    // dateTouched nur beim Wechsel der Vorlage auswerten
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templateId, today]);

  function chooseTemplate(id: string) {
    if (id === templateId) return;
    setTemplateId(id);
    rememberTemplate(id);
  }

  const quick = nextSession
    ? [
        { key: "next", value: nextSession, label: t("nextSession", { date: formatShortWeekdayDate(nextSession, locale) }) },
        { key: "today", value: today, label: t("today") },
      ]
    : [
        { key: "today", value: today, label: t("today") },
        { key: "tomorrow", value: addDays(today, 1), label: t("tomorrow") },
      ];

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!templateId || !date || busy || existingId) return;
    setBusy(true);
    rememberTemplate(templateId);
    try {
      const created = await browserApiFetch<{ id: string }>("/api/protocols/from-template", {
        method: "POST",
        body: JSON.stringify({
          template_id: templateId,
          protocol_number: autoNumber ? null : number.trim() || null,
          protocol_date: date,
          title: autoTitle ? null : title.trim() || null,
          created_by: null,
          event_id: null,
        }),
      });
      await onCreated(created.id);
    } catch (error) {
      if (error instanceof ApiError && error.status === 400 && error.message === "Protocol number already exists") {
        // Vergebene Nummer (PR 399): am Feld zeigen statt als englische Meldung
        setNumberError(t("numberTaken"));
        numberRef.current?.focus();
      } else {
        showToast(error instanceof Error ? error.message : tb("createFailed"), "error");
      }
    } finally {
      setBusy(false);
    }
  }

  // ----- Vorlage -----
  const useCards = !sheet && list.length <= TEMPLATE_CARD_LIMIT;
  const recent = list.find((item) => item.id === preferredTemplateId) ?? null;
  const needle = query.trim().toLowerCase();
  const filtered = needle ? list.filter((item) => item.name.toLowerCase().includes(needle)) : list;
  const others = needle || !recent ? filtered : filtered.filter((item) => item.id !== recent.id);
  const visibleIds = [...(!needle && recent ? [recent.id] : []), ...others.map((item) => item.id)];
  const focusId = visibleIds.includes(templateId) ? templateId : visibleIds[0];

  function radioKeyDown(event: KeyboardEvent<HTMLElement>) {
    rovingKeyDown(event, {
      itemSelector: '[role="radio"]',
      orientation: "vertical",
      onMove: (element) => {
        if (element.dataset.id) chooseTemplate(element.dataset.id);
      },
    });
  }

  function listRow(item: TemplateSummary, showRecent: boolean) {
    const selected = item.id === templateId;
    return (
      <button
        key={item.id}
        type="button"
        role="radio"
        data-id={item.id}
        aria-checked={selected}
        tabIndex={item.id === focusId ? 0 : -1}
        className={selected ? "protocol-create-row protocol-create-row-active" : "protocol-create-row"}
        onClick={() => chooseTemplate(item.id)}
      >
        <span className="protocol-create-radio" aria-hidden="true" />
        <span className="protocol-create-row-name">{highlight(item.name, query)}</span>
        {showRecent ? <span className="protocol-create-recent">{t("lastUsed")}</span> : null}
      </button>
    );
  }

  let templatePicker: ReactNode;
  if (list.length === 0) {
    templatePicker = (
      <p className="protocol-create-note">
        {t("noTemplates")} <Link href="/templates">{t("noTemplatesLink")}</Link>
      </p>
    );
  } else if (useCards) {
    templatePicker = (
      <div className="protocol-create-cards" role="radiogroup" aria-labelledby={templateLabelId} onKeyDown={radioKeyDown}>
        {list.map((item) => {
          const selected = item.id === templateId;
          return (
            <button
              key={item.id}
              type="button"
              role="radio"
              data-id={item.id}
              aria-checked={selected}
              tabIndex={item.id === focusId ? 0 : -1}
              className={selected ? "protocol-create-card protocol-create-card-active" : "protocol-create-card"}
              onClick={() => chooseTemplate(item.id)}
            >
              <span className="protocol-create-radio" aria-hidden="true" />
              <span className="protocol-create-card-icon" aria-hidden="true">
                <NavIcon name="templates" />
              </span>
              <span className="protocol-create-card-text">
                <strong>
                  {item.name}
                  {item.id === recent?.id ? <span className="protocol-create-recent">{t("lastUsed")}</span> : null}
                </strong>
                {item.description ? <small>{item.description}</small> : null}
              </span>
            </button>
          );
        })}
      </div>
    );
  } else {
    templatePicker = (
      <div className="protocol-create-list">
        <SearchInput
          className="protocol-create-search"
          value={query}
          onChange={setQuery}
          placeholder={t("searchPlaceholder")}
          clearLabel={t("searchClear")}
        />
        <div className="protocol-create-list-scroll" role="radiogroup" aria-labelledby={templateLabelId} onKeyDown={radioKeyDown}>
          {needle ? (
            <p className="protocol-create-group">{t("searchHits", { count: filtered.length })}</p>
          ) : recent ? (
            <>
              <p className="protocol-create-group">{t("groupRecent")}</p>
              {listRow(recent, false)}
            </>
          ) : null}
          {!needle ? <p className="protocol-create-group">{t("groupAll", { count: list.length })}</p> : null}
          {others.map((item) => listRow(item, false))}
          {needle && filtered.length === 0 ? <p className="protocol-create-note">{t("noHits")}</p> : null}
        </div>
      </div>
    );
  }

  // ----- Vorschau -----
  const manualHint = !autoNumber && !autoTitle ? t("manualBoth") : !autoNumber ? t("manualNumber") : !autoTitle ? t("manualTitle") : null;
  let previewBody: ReactNode;
  if (!template) {
    previewBody = null;
  } else if (!autoNumber && !autoTitle) {
    previewBody = <p className="protocol-create-note">{manualHint}</p>;
  } else if (previewState === "error") {
    previewBody = <p className="protocol-create-note">{t("previewUnavailable")}</p>;
  } else if (previewState === "loading") {
    previewBody = (
      <div className="protocol-create-preview" aria-busy="true">
        <span className="protocol-create-doc" aria-hidden="true">
          <NavIcon name="protocols" />
        </span>
        <span className="protocol-create-preview-text">
          <span className="protocol-create-skeleton protocol-create-skeleton-short" />
          <span className="protocol-create-skeleton protocol-create-skeleton-long" />
          <span className="visually-hidden">{tb("previewLoading")}</span>
        </span>
      </div>
    );
  } else {
    const shownNumber = autoNumber ? preview?.protocol_number ?? "" : number.trim();
    const shownTitle = autoTitle ? preview?.title ?? "" : title.trim();
    previewBody = (
      <>
        <div className="protocol-create-preview">
          <span className="protocol-create-doc" aria-hidden="true">
            <NavIcon name="protocols" />
          </span>
          <span className="protocol-create-preview-text">
            <span className="protocol-create-preview-number num">
              {shownNumber ? t("previewNumber", { number: shownNumber }) : t("previewNumberOpen")}
            </span>
            <span className={shownTitle ? "protocol-create-preview-title" : "protocol-create-preview-title protocol-create-muted"}>
              {shownTitle || t("previewTitleOpen")}
            </span>
            <span className="protocol-create-preview-meta">
              <NavIcon name="events" />
              <span className="num">{formatDate(date)}</span>
              <span aria-hidden="true">·</span>
              {t("previewTemplate", { name: template.name })}
            </span>
          </span>
        </div>
        {manualHint ? <p className="protocol-create-note">{manualHint}</p> : null}
      </>
    );
  }

  const sourceHint =
    nextSession && date === nextSession
      ? suggestion?.source_protocol_date
        ? t("nextSessionSource", { date: formatDate(suggestion.source_protocol_date) })
        : t("nextSessionTemplate")
      : null;

  const footer = (
    <>
      {sheet ? (
        <span className="protocol-create-word">{tMobile("protocols.wordImportHint")}</span>
      ) : (
        <Link href="/tools/word-import" className="protocol-create-word">
          <NavIcon name="import" />
          {tb("importWord")}
        </Link>
      )}
      <div className="modal-footer-actions">
        <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>
          {tb("cancel")}
        </button>
        {/* Kein data-modal-save: Escape bricht das Anlegen ab, es legt nie ein Protokoll an */}
        <button type="submit" form={formId} className="button-primary" disabled={!templateId || !date || busy || !!existingId}>
          {busy ? t("submitting") : t("submit")}
        </button>
      </div>
    </>
  );

  return (
    <Modal
      open
      size={sheet ? "sheet" : "default"}
      title={t("title")}
      description={t("description")}
      onClose={onClose}
      footer={footer}
      className={sheet ? "mobile-sheet protocol-create protocol-create-sheet" : "protocol-create"}
    >
      <ModalSaveForm id={formId} className={sheet ? "protocol-create-body mobile-sheet-body" : "protocol-create-body"} onSubmit={submit}>
        <div className="protocol-create-section">
          <span className="field-label" id={templateLabelId}>
            {tb("template")}{" "}
            <HelpPopover topic={tb("template")} docs={{ page: "protokolle", anchor: "erstellen" }}>
              {tb("templateHelp")}
            </HelpPopover>
          </span>
          {templatePicker}
        </div>

        <div className="field-stack">
          <span className="field-label">{t("date")}</span>
          <div className="protocol-create-date-row">
            <DateInput className="protocol-create-date" value={date} aria-label={t("date")} onChange={(value) => { setDate(value); setDateTouched(true); }} required />
            <div className="protocol-create-quick" role="group" aria-label={t("quickLabel")}>
              {quick.map((option) => (
                <button
                  key={option.key}
                  type="button"
                  className="protocol-create-chip"
                  aria-pressed={date === option.value}
                  onClick={() => { setDate(option.value); setDateTouched(option.key !== "next"); }}
                >
                  {option.key === "next" ? <NavIcon name="events" /> : null}
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          {sourceHint ? <span className="protocol-create-hint">{sourceHint}</span> : null}
          {existingId ? (
            <p className="protocol-create-duplicate" role="alert">
              {t.rich("duplicate", {
                date: formatDate(date),
                link: (chunks) => <Link href={`/protocols/${existingId}`}>{chunks}</Link>,
              })}
            </p>
          ) : null}
        </div>

        {template ? (
          <div className="protocol-create-section" aria-live="polite">
            <span className="field-label">
              {t("previewLabel")}{" "}
              <HelpPopover topic={t("previewLabel")} docs={{ page: "protokolle", anchor: "erstellen" }}>
                {tb("previewHelp")}
              </HelpPopover>
            </span>
            {previewBody}
          </div>
        ) : null}

        {template && (!autoNumber || !autoTitle) ? (
          <div className={!autoNumber && !autoTitle ? "two-col protocol-create-manual" : "protocol-create-manual"}>
            {!autoNumber ? (
              <label className="field-stack">
                <span className="field-label">{tb("number")}</span>
                <input
                  ref={numberRef}
                  value={number}
                  maxLength={200}
                  aria-invalid={numberError ? true : undefined}
                  aria-describedby={numberError ? numberErrorId : undefined}
                  onChange={(event) => { setNumber(event.target.value); setNumberError(null); }}
                  placeholder={tb("numberPlaceholder")}
                />
                {numberError ? <span className="field-error" id={numberErrorId}>{numberError}</span> : null}
              </label>
            ) : null}
            {!autoTitle ? (
              <label className="field-stack">
                <span className="field-label">{tb("protocolTitle")}</span>
                <input
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder={t("titlePlaceholder", { date: formatDate(date) })}
                />
              </label>
            ) : null}
          </div>
        ) : null}
      </ModalSaveForm>
    </Modal>
  );
}
