"use client";

import "@/app/styles/protocol-finish.css";

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { CloseCheckDialogSection } from "@/components/protocol/close-check/close-check-section";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import type { CloseCheckFinding } from "@/lib/close-check/api";
import { renderDocument } from "@/lib/documents/api";
import type { ProtocolTodo } from "@/types/api";

// «Protokoll abschliessen» (Design 1.17 «Protokoll abschliessen»): Folgen als drei Punkte, Rückweg als
// Fussnote, Traktanden-Änderungen für die Vorlage eingeklappt und gruppiert (nichts vorausgewählt),
// danach Fortschritt im selben Dialog. Geladen per import() aus protocol-editor.tsx bzw.
// mobile-protocol-editor.tsx - zählt nicht zum Bundle und CSS der Protokollseite.
// Ablauf unverändert: gewählte Vorlagen-Änderungen übernehmen (POST template-changes/apply), dann
// onFinish (ausstehende Speicherungen + PATCH status). Das PDF erstellt der Server als Auftrag; der
// Fortschritt fragt es über den bestehenden PDF-Auftrag ab (POST /documents/render liefert das finale
// PDF, sobald es vorliegt) - kein Schreiben über GET, keine neue API.

export type TemplateChange =
  | { key: string; kind: "added"; element_id: string; title: string; after_title: string | null }
  | { key: string; kind: "renamed"; element_id: string; old_title: string; new_title: string }
  | { key: string; kind: "visibility"; element_id: string; title: string; old_visible: boolean; new_visible: boolean }
  | { key: string; kind: "order"; old_order: { element_id: string; title: string }[]; new_order: { element_id: string; title: string }[] }
  // Blöcke (1.16): im Protokoll angelegt bzw. Vorlagen-Block angepasst
  | { key: string; kind: "block_added" | "block_config"; element_id: string; title: string; block_id: string; block_type: string; block_title: string | null; changed_fields?: string[] | null };

export type TemplateChanges = {
  template_id: string;
  template_name: string;
  template_version: number;
  can_apply: boolean;
  changes: TemplateChange[];
};

/** Offene Pendenzen (wie app/notifications/todos.py OPEN_STATUS_CODES) und ihre Verantwortlichen. */
const OPEN_TODO_CODES = new Set(["open", "in_progress"]);
export function openTodoSummary(todos: readonly ProtocolTodo[]): { todos: number; people: number } {
  const open = todos.filter((todo) => !todo.pending_delete && OPEN_TODO_CODES.has(todo.todo_status_code ?? ""));
  const people = new Set<string>();
  for (const todo of open) {
    const ids = todo.assigned_participant_ids?.length ? todo.assigned_participant_ids : todo.assigned_participant_id ? [todo.assigned_participant_id] : [];
    ids.forEach((id) => people.add(id));
  }
  return { todos: open.length, people: people.size };
}

type StepState = "waiting" | "running" | "done" | "skipped" | "background";
type Steps = { freeze: StepState; mails: StepState; pdf: StepState };
type Phase = "confirm" | "running" | "done";

type Props = {
  open: boolean;
  protocolId: string;
  /** Titel des Protokolls (Untertitel im Dialog) */
  protocolTitle: string;
  /** Namen weiterer Personen, die das Protokoll gerade offen haben */
  otherEditors: string[];
  /** Pendenzen des Protokolls (Zahlen für «E-Mails») */
  todos: readonly ProtocolTodo[];
  /** Smartphone: Bottom-Sheet */
  sheet?: boolean;
  /** Ausstehende Speicherungen + Statuswechsel; false = nicht abgeschlossen (Meldung zeigt der Aufrufer). */
  onFinish: () => Promise<boolean>;
  /** Schliessen vor dem Abschliessen */
  onCancel: () => void;
  /** Schliessen nach dem Abschliessen */
  onDone: () => void;
  /** Angebot «Jetzt versenden» nach dem Abschliessen (1.19 D3, kein Auto-Versand R11; nur mit meetings.edit) */
  onSend?: () => void;
  /** Abschluss-Check (1.18): «Zur Stelle springen» - der Aufrufer schliesst den Dialog und hebt den Block hervor */
  onJumpToFinding?: (finding: CloseCheckFinding) => void;
  /** Abschluss-Check: etwas wurde angelegt (Pendenz, Termin, Stufe) - Editor lädt neu */
  onCheckChanged?: () => void;
};

function Icon({ name }: { name: "lock" | "doc" | "mail" | "template" | "undo" | "chevron" | "check" }) {
  const paths: Record<typeof name, ReactNode> = {
    lock: <><rect x="5" y="10.5" width="14" height="10" rx="2" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /></>,
    doc: <><path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-10z" /><path d="M14 3.5v5h5M8.5 13h7M8.5 16.5h5" /></>,
    mail: <><rect x="3.5" y="5.5" width="17" height="13" rx="2" /><path d="M4 7l8 6 8-6" /></>,
    template: <><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M4 9h16M9 9v11" /></>,
    undo: <><path d="M9 14L4.5 9.5 9 5" /><path d="M4.5 9.5H14a5.5 5.5 0 0 1 0 11h-3" /></>,
    chevron: <path d="M6 9l6 6 6-6" />,
    check: <path d="M5 12.5l4.2 4.2L19 7" />,
  };
  return (
    <svg className="protocol-finish-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {paths[name]}
    </svg>
  );
}

type Group = { id: string; label: string; changes: { key: string; label: string }[] };

export function FinishProtocolDialog({ open, protocolId, protocolTitle, otherEditors, todos, sheet = false, onFinish, onCancel, onDone, onSend, onJumpToFinding, onCheckChanged }: Props) {
  const t = useTranslations("protocols.editor.finish");
  const tDispatch = useTranslations("meetingDispatch");
  const tChanges = useTranslations("protocols.editor.templateChanges");
  const tBlocks = useTranslations("protocols.editor.blocks");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const listId = useId();

  const [phase, setPhase] = useState<Phase>("confirm");
  const [steps, setSteps] = useState<Steps>({ freeze: "waiting", mails: "waiting", pdf: "waiting" });
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [applied, setApplied] = useState(0);
  const [changes, setChanges] = useState<TemplateChanges | null>(null);
  // Nichts vorausgewählt (Design 1.17): einmalige Traktanden landen sonst leicht in der Vorlage
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState(false);
  const summary = useMemo(() => openTodoSummary(todos), [todos]);

  const expandRef = useRef<HTMLButtonElement>(null);
  const collapseRef = useRef<HTMLButtonElement>(null);
  const stepsRef = useRef<HTMLUListElement>(null);
  const doneRef = useRef<HTMLButtonElement>(null);
  const toggledRef = useRef(false);

  // Traktanden-Änderungen gegenüber der Vorlage (bestehende API). Ohne Liste lässt sich trotzdem
  // abschliessen; die Vorlage bleibt dann unverändert.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setPhase("confirm");
    setSteps({ freeze: "waiting", mails: "waiting", pdf: "waiting" });
    setPdfUrl(null);
    setApplied(0);
    setSelected(new Set());
    setExpanded(false);
    browserApiFetch<TemplateChanges>(`/api/protocols/${protocolId}/template-changes`)
      .then((data) => {
        if (!cancelled) setChanges(data ?? null);
      })
      .catch(() => {
        if (!cancelled) setChanges(null);
      });
    return () => {
      cancelled = true;
    };
  }, [open, protocolId]);

  // Auf-/Zuklappen tauscht den Knopf aus: Fokus auf den neuen Knopf, damit Tastatur und Screenreader folgen
  useEffect(() => {
    if (!toggledRef.current) return;
    toggledRef.current = false;
    (expanded ? collapseRef.current : expandRef.current)?.focus();
  }, [expanded]);
  useEffect(() => {
    if (phase === "running") stepsRef.current?.focus();
    if (phase === "done") doneRef.current?.focus();
  }, [phase]);

  function toggleExpanded(next: boolean) {
    toggledRef.current = true;
    setExpanded(next);
  }

  function blockName(type: string, title: string | null): string {
    const labels: Record<string, string> = {
      text: tBlocks("type.text"), todo: tBlocks("type.todo"), image: tBlocks("type.image"), event_list: tBlocks("type.event_list"),
    };
    const label = labels[type] ?? tBlocks("type.other");
    return title ? tBlocks("named", { type: label, title }) : label;
  }

  // Gruppiert statt wiederholt: «nach «Anwesenheit»» steht einmal als Gruppentitel
  const groups = useMemo<Group[]>(() => {
    const byId = new Map<string, Group>();
    const add = (id: string, label: string, key: string, item: string) => {
      const group = byId.get(id) ?? { id, label, changes: [] };
      group.changes.push({ key, label: item });
      byId.set(id, group);
    };
    for (const change of changes?.changes ?? []) {
      switch (change.kind) {
        case "added":
          add(`added:${change.after_title ?? ""}`, change.after_title ? t("template.groupAdded", { after: change.after_title }) : t("template.groupAddedFirst"), change.key, change.title);
          break;
        case "renamed":
          add("renamed", t("template.groupRenamed"), change.key, t("template.renamedItem", { from: change.old_title, to: change.new_title }));
          break;
        case "visibility":
          add("visibility", t("template.groupVisibility"), change.key, change.new_visible ? tChanges("shown", { title: change.title }) : tChanges("hidden", { title: change.title }));
          break;
        case "order":
          add("order", t("template.groupOrder"), change.key, change.new_order.map((entry) => entry.title).join(" → "));
          break;
        case "block_added":
          add("blocks", t("template.groupBlocks"), change.key, tChanges("blockAdded", { block: blockName(change.block_type, change.block_title), title: change.title }));
          break;
        case "block_config":
          add("blocks", t("template.groupBlocks"), change.key, tChanges("blockConfig", { block: blockName(change.block_type, change.block_title), title: change.title }));
          break;
      }
    }
    return [...byId.values()];
    // blockName liest nur Übersetzungen
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [changes, t, tChanges]);

  const changeCount = changes?.changes.length ?? 0;

  function setMany(keys: string[], on: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      keys.forEach((key) => (on ? next.add(key) : next.delete(key)));
      return next;
    });
  }

  /** Gewählte Änderungen in die Vorlage übernehmen; false = Dialog bleibt bei der Auswahl. */
  async function applyTemplateChanges(): Promise<boolean> {
    if (!changes?.can_apply || selected.size === 0) return true;
    try {
      await browserApiFetch(`/api/protocols/${protocolId}/template-changes/apply`, {
        method: "POST",
        body: JSON.stringify({ keys: [...selected], expected_template_version: changes.template_version }),
      });
      setApplied(selected.size);
      return true;
    } catch (err: unknown) {
      const detail = err instanceof ApiError ? (err.detail as { code?: string; changes?: TemplateChange[] } | undefined) : undefined;
      if (detail?.code === "changes_outdated" && Array.isArray(detail.changes)) {
        const fresh = detail.changes;
        setChanges({ ...changes, changes: fresh });
        // Auswahl behalten, soweit die Änderung noch besteht
        setSelected((current) => new Set(fresh.map((change) => change.key).filter((key) => current.has(key))));
        setExpanded(true);
        showToast(tChanges("outdated"), "info");
        return false;
      }
      showToast(err instanceof Error ? err.message : tChanges("failed"), "error");
      return false;
    }
  }

  async function finish() {
    setPhase("running");
    setSteps({ freeze: "running", mails: "waiting", pdf: "waiting" });
    if (!(await applyTemplateChanges()) || !(await onFinish())) {
      setPhase("confirm");
      setSteps({ freeze: "waiting", mails: "waiting", pdf: "waiting" });
      return;
    }
    // Die E-Mails stehen mit dem Abschluss in derselben Transaktion zum Versand bereit
    setSteps({ freeze: "done", mails: summary.people > 0 ? "done" : "skipped", pdf: "running" });
    try {
      // Bestehender PDF-Auftrag: liefert das finale PDF, sobald der Server es erstellt hat
      const result = await renderDocument({ protocol_id: protocolId, document_type: "protocol" });
      if (!result?.content_url) throw new Error("no pdf"); // i18n-ok: interner Abbruch, Text wird nie angezeigt
      setPdfUrl(`${browserApiBaseUrl}${result.content_url}`);
      setSteps((current) => ({ ...current, pdf: "done" }));
    } catch {
      // Ohne Exportrecht, Zeitüberschreitung o. ä.: der Auftrag des Servers läuft weiter
      setSteps((current) => ({ ...current, pdf: "background" }));
    }
    setPhase("done");
  }

  const frozen = steps.freeze === "done";
  function close() {
    if (phase === "confirm") onCancel();
    else if (frozen) onDone();
    // Während des Einfrierens bleibt der Dialog offen (sonst wäre unklar, ob es geklappt hat)
  }

  const title = phase === "confirm" ? t("title") : phase === "running" ? t("titleRunning") : t("titleDone");

  const stepLabel = {
    freeze: steps.freeze === "done" ? t("steps.freezeDone") : t("steps.freeze"),
    mails: steps.mails === "done" ? t("steps.mailsDone", { people: summary.people }) : steps.mails === "skipped" ? t("steps.mailsNone") : t("steps.mails"),
    pdf: steps.pdf === "done" ? t("steps.pdfDone") : steps.pdf === "background" ? t("steps.pdfBackground") : t("steps.pdf"),
  };

  const footer =
    phase === "confirm" ? (
      <>
        {changes?.can_apply && selected.size > 0 ? (
          <span className="protocol-finish-footnote">
            <Icon name="template" />
            {t("template.footer", { count: selected.size })}
          </span>
        ) : <span />}
        <div className="modal-footer-actions">
          <button type="button" className="button-ghost" onClick={onCancel}>
            {tCommon("cancel")}
          </button>
          <button type="button" className="button-primary" onClick={() => void finish()}>
            <Icon name="lock" />
            {t("confirm")}
          </button>
        </div>
      </>
    ) : phase === "running" ? (
      <div className="modal-footer-actions">
        <button type="button" className="button-primary" disabled>
          {t("busy")}
        </button>
      </div>
    ) : (
      <div className="modal-footer-actions">
        {pdfUrl ? (
          <button type="button" className="button-secondary" onClick={() => window.open(pdfUrl, "_blank", "noopener,noreferrer")}>
            {t("openPdf")}
          </button>
        ) : null}
        {onSend ? (
          <button type="button" className="button-secondary" data-help-id="protocols.dispatch_offer" onClick={onSend}>
            {tDispatch("offerAfterFinish")}
          </button>
        ) : null}
        <button type="button" className="button-primary" ref={doneRef} onClick={onDone}>
          {t("done")}
        </button>
      </div>
    );

  return (
    <Modal
      open={open}
      title={title}
      description={protocolTitle}
      onClose={close}
      onEscape={close}
      size={sheet ? "sheet" : "default"}
      hideCloseButton={phase === "running" && !frozen}
      className="protocol-finish"
      footer={footer}
    >
      {phase === "confirm" ? (
        <div className="protocol-finish-body">
          {otherEditors.length > 0 ? (
            <StatusBanner tone="warning" message={t("others", { names: otherEditors.join(", "), count: otherEditors.length })} />
          ) : null}
          <CloseCheckDialogSection protocolId={protocolId} active={open} host={{ onJump: onJumpToFinding, onChanged: onCheckChanged }} />
          <ul className="protocol-finish-what">
            <li>
              <span className="protocol-finish-what-icon"><Icon name="lock" /></span>
              <span><strong>{t("freezeTitle")}</strong><small>{t("freezeText")}</small></span>
            </li>
            <li>
              <span className="protocol-finish-what-icon"><Icon name="doc" /></span>
              <span><strong>{t("pdfTitle")}</strong><small>{t("pdfText")}</small></span>
            </li>
            <li>
              <span className="protocol-finish-what-icon"><Icon name="mail" /></span>
              {summary.people > 0 ? (
                <span><strong>{t("mailTitle", { people: summary.people })}</strong><small>{t("mailText", { todos: summary.todos })}</small></span>
              ) : (
                <span><strong>{t("mailNoneTitle")}</strong><small>{t("mailNoneText")}</small></span>
              )}
            </li>
          </ul>
          <p className="protocol-finish-note">
            <Icon name="undo" />
            <span>{t.rich("undo", { b: (chunks) => <b>{chunks}</b> })}</span>
          </p>

          {changes && changeCount > 0 && !changes.can_apply ? (
            <div className="protocol-finish-template">
              <div className="protocol-finish-template-head">
                <Icon name="template" />
                <strong>{t("template.noPermissionTitle", { template: changes.template_name })}</strong>
              </div>
              <p className="protocol-finish-note">
                <Icon name="lock" />
                <span>{t("template.noPermission", { count: changeCount })}</span>
              </p>
            </div>
          ) : null}

          {changes && changeCount > 0 && changes.can_apply && !expanded ? (
            <button type="button" ref={expandRef} className="protocol-finish-summary" aria-expanded="false" aria-controls={listId} onClick={() => toggleExpanded(true)}>
              <span className="protocol-finish-what-icon"><Icon name="template" /></span>
              <span>
                <strong>{t("template.summaryTitle", { template: changes.template_name })}</strong>
                <small>
                  {selected.size > 0
                    ? t("template.summarySelected", { selected: selected.size, count: changeCount })
                    : t("template.summaryNone", { count: changeCount })}
                </small>
              </span>
              <span className="protocol-finish-summary-go">
                {t("template.choose")}
                <Icon name="chevron" />
              </span>
            </button>
          ) : null}

          {changes && changeCount > 0 && changes.can_apply && expanded ? (
            <section className="protocol-finish-template" id={listId} aria-labelledby={`${listId}-title`}>
              <div className="protocol-finish-template-head">
                <Icon name="template" />
                <strong id={`${listId}-title`}>{t("template.title", { template: changes.template_name })}</strong>
                <button
                  type="button"
                  ref={collapseRef}
                  className="button-icon-soft protocol-finish-collapse"
                  aria-expanded="true"
                  aria-controls={listId}
                  aria-label={t("template.collapse")}
                  title={t("template.collapse")}
                  onClick={() => toggleExpanded(false)}
                >
                  <Icon name="chevron" />
                </button>
              </div>
              <p className="protocol-finish-intro">{t("template.intro")}</p>
              {groups.map((group, index) => {
                const keys = group.changes.map((change) => change.key);
                const chosen = keys.filter((key) => selected.has(key)).length;
                return (
                  <div className="protocol-finish-group" role="group" aria-labelledby={`${listId}-g${index}`} key={group.id}>
                    <div className="protocol-finish-group-head">
                      <span id={`${listId}-g${index}`}>{group.label}</span>
                      <span className="protocol-finish-group-count">{t("template.groupCount", { selected: chosen, count: keys.length })}</span>
                      {keys.length > 1 ? (
                        <span className="protocol-finish-bulk">
                          <button type="button" className="button-secondary button-ghost" aria-label={t("template.allLabel", { group: group.label })} onClick={() => setMany(keys, true)}>
                            {t("template.all")}
                          </button>
                          <button type="button" className="button-secondary button-ghost" aria-label={t("template.noneLabel", { group: group.label })} onClick={() => setMany(keys, false)}>
                            {t("template.none")}
                          </button>
                        </span>
                      ) : null}
                    </div>
                    <div className="protocol-finish-choices">
                      {group.changes.map((change) => (
                        <label className="protocol-finish-choice" key={change.key}>
                          <input type="checkbox" checked={selected.has(change.key)} onChange={(event) => setMany([change.key], event.target.checked)} />
                          <span>{change.label}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                );
              })}
            </section>
          ) : null}
        </div>
      ) : (
        <div className="protocol-finish-body">
          {phase === "done" ? (
            <StatusBanner tone="success" message={t("doneMessage", { applied })} />
          ) : null}
          <ul className="protocol-finish-steps" ref={stepsRef} tabIndex={-1} aria-label={t("steps.label")} aria-live="polite">
            {(["freeze", "mails", "pdf"] as const).map((step) => (
              <li key={step} className={`protocol-finish-step protocol-finish-step-${steps[step]}`}>
                <span className="protocol-finish-step-mark" aria-hidden="true">
                  {steps[step] === "done" ? <Icon name="check" /> : null}
                </span>
                <span>{stepLabel[step]}</span>
              </li>
            ))}
          </ul>
          {phase === "running" ? (
            <p className="protocol-finish-note">{t("steps.hint")}</p>
          ) : null}
        </div>
      )}
    </Modal>
  );
}
