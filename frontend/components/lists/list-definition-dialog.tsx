"use client";

// Dialog «Liste erstellen/bearbeiten» (Spalten, Datentypen, Einstellungen, Rollen). Seit 1.17 (L2)
// eigenes Modul, das die Listen-Seite erst beim Öffnen lädt: mit den Spalten-Einstellungen
// (Pflicht, Zahl, Auswahl-Optionen) bliebe sonst das Start-Bundle von /lists nicht im Budget.
import { FormEvent, useState } from "react";
import { useTranslations } from "next-intl";

import { ListCircleNotice, useBoundListErrorMessage } from "@/components/lists/list-circle-badge";
import { ListColumnConversion } from "@/components/lists/list-column-conversion";
import { ListColumnSettings } from "@/components/lists/list-column-settings";
import { ListColumnTypeMenu } from "@/components/lists/list-column-type-menu";
import { ListRoleChips } from "@/components/lists/list-role-chips";
import { ListValueTypeIcon } from "@/components/lists/list-value-type-icon";
import { ActionMenu } from "@/components/ui/action-menu";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { reorderKeyDown } from "@/lib/a11y/reorder";
import { canConvert, looksLike } from "@/lib/fields/field-values";
import { labelColumnOf, responsibleColumnOf } from "@/lib/lists/list-display";
import { listFieldErrorMessage } from "@/lib/lists/list-errors";
import { ColumnFormState, columnForForm, columnSettingsValid, convertsOnSave, createListDefinition, isPersonType, ListSaveRequest, MAX_COLUMNS, newLocalId, RetypeDetail, updateListDefinition } from "@/lib/lists/save-list";
import type { ListCircleBinding, StructuredListDefinition, StructuredListEntry } from "@/types/api";

type ListDefinitionFormState = {
  name: string;
  description: string;
  columns: ColumnFormState[];
  /** localId der Spalten mit Rolle «Bezeichnung» bzw. «Verantwortliche» */
  labelColumn: string;
  responsibleColumn: string;
  is_active: boolean;
  is_group_source: boolean;
};

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

function initialFormState(t: TFunc): ListDefinitionFormState {
  return {
    name: "",
    description: "",
    columns: [
      { localId: newLocalId(), title: t("defaultColumnOne"), value_type: "text" },
      { localId: newLocalId(), title: t("defaultColumnTwo"), value_type: "text" },
    ],
    labelColumn: "",
    responsibleColumn: "",
    is_active: true,
    is_group_source: false,
  };
}

function formFromDefinition(definition: StructuredListDefinition): ListDefinitionFormState {
  const columns = [...definition.columns].sort((left, right) => left.sort_index - right.sort_index).map(columnForForm);
  return {
    name: definition.name,
    description: definition.description ?? "",
    columns,
    // Rolle, die genau der automatischen Wahl entspricht, als «Automatisch» zeigen (neue Listen
    // bekommen die Rollen beim Anlegen explizit gesetzt)
    labelColumn: definition.label_column_id && definition.label_column_id !== labelColumnOf(definition.columns, null)?.id ? definition.label_column_id : "",
    responsibleColumn: definition.responsible_column_id && definition.responsible_column_id !== responsibleColumnOf(definition.columns, null)?.id ? definition.responsible_column_id : "",
    is_active: definition.is_active,
    is_group_source: definition.is_group_source ?? false,
  };
}

/** Abweichende Rollen gleich zeigen, sonst bleibt der Bereich «Erweitert» zu. */
function rolesDiffer(definition: StructuredListDefinition | null) {
  if (!definition) return false;
  return Boolean(definition.label_column_id && definition.label_column_id !== labelColumnOf(definition.columns, null)?.id)
    || Boolean(definition.responsible_column_id && definition.responsible_column_id !== responsibleColumnOf(definition.columns, null)?.id);
}

export function ListDefinitionDialog({
  definition,
  entries,
  binding,
  onClose,
  onSaved,
}: {
  /** null = neue Liste */
  definition: StructuredListDefinition | null;
  /** Einträge der Liste (Anzahl je Option, wenn eine benutzte Option wegfällt) */
  entries: StructuredListEntry[];
  binding: ListCircleBinding | null;
  onClose: () => void;
  onSaved: (saved: StructuredListDefinition, created: boolean) => Promise<void> | void;
}) {
  const t = useTranslations("lists");
  const showToast = useToast();
  const confirm = useConfirm();
  const boundListError = useBoundListErrorMessage();
  const [form, setForm] = useState(() => (definition ? formFromDefinition(definition) : initialFormState(t)));
  const [advancedOpen, setAdvancedOpen] = useState(() => rolesDiffer(definition));

  /** Einträge, in denen eine gespeicherte Option gewählt ist. */
  function optionUsage(columnId: string, optionId: string) {
    return entries.filter((entry) => entry.values?.[columnId]?.option_id === optionId).length;
  }

  async function saveDefinition(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const saved = definition ? await saveExistingDefinition(definition) : await createListDefinition(saveRequest());
      if (!saved) return;
      await onSaved(saved, !definition);
    } catch (error) {
      showToast(boundListError(error) ?? listFieldErrorMessage(error, definition?.columns ?? [], t) ?? (error instanceof Error ? error.message : t("toasts.listSaveFailed")), "error");
    }
  }

  function saveRequest(): ListSaveRequest {
    return {
      name: form.name,
      description: form.description,
      is_active: form.is_active,
      is_group_source: form.is_group_source,
      columns: form.columns,
      labelColumn: form.labelColumn,
      responsibleColumn: form.responsibleColumn,
    };
  }

  function saveExistingDefinition(original: StructuredListDefinition) {
    return updateListDefinition(original, saveRequest(), {
      confirmRemove: (column, usages) => confirm({
        message: usages.length
          ? t("columns.deleteConfirmUsed", { title: column.title, places: usages.map((usage) => usage.label).join(", ") })
          : t("columns.deleteConfirm", { title: column.title }),
        tone: "danger",
        confirmLabel: t("columns.deleteLabel"),
      }),
      confirmRetype: (_titles, details) => confirm(retypeConfirmation(details)),
    });
  }

  /** Rückfrage vor dem Speichern (Entscheid F7): umgewandelte Spalten mit Anzahl Unpassender,
   * geleerte Spalten wie bisher. Abbrechen lässt alles unverändert. */
  function retypeConfirmation(details: RetypeDetail[]) {
    const cleared = details.filter((detail) => !detail.convert).map((detail) => detail.title);
    const converted = details.filter((detail) => detail.convert);
    const parts = converted.map((detail) => detail.failing
      ? t("conversion.confirmFailing", { title: detail.title, failing: detail.failing, filled: detail.filled })
      : t("conversion.confirmAll", { title: detail.title, filled: detail.filled }));
    if (cleared.length) parts.push(t("columns.typeChangeConfirm", { titles: cleared.join(", ") }));
    const failing = converted.some((detail) => detail.failing > 0);
    return {
      title: t("conversion.confirmTitle"),
      message: parts.join(" "),
      tone: (failing || cleared.length ? "danger" : "default") as "danger" | "default",
      confirmLabel: failing ? t("conversion.confirmClearLabel") : cleared.length ? t("columns.typeChangeLabel") : t("conversion.confirmLabel"),
    };
  }

  /** Hinweis «sieht nach Zahl/Datum aus – umwandeln?» für gespeicherte Textspalten (Entscheid F9). */
  function conversionHint(column: ColumnFormState): "number" | "date" | null {
    if (!column.id || column.savedType !== "text" || column.value_type !== "text") return null;
    const texts = entries.map((entry) => String(entry.values?.[column.id!]?.text_value ?? ""));
    return looksLike(texts, column.title);
  }

  const boundColumns = new Set(binding?.columns ?? []);

  function updateColumn(localId: string, patch: Partial<ColumnFormState>) {
    setForm((current) => {
      const columns = current.columns.map((column) => (column.localId === localId ? { ...column, ...patch } : column));
      const typeOf = (id: string) => columns.find((column) => column.localId === id)?.value_type;
      const label = current.labelColumn && typeOf(current.labelColumn) && !isPersonType(typeOf(current.labelColumn)!) ? current.labelColumn : "";
      const responsible = current.responsibleColumn && typeOf(current.responsibleColumn) && isPersonType(typeOf(current.responsibleColumn)!) ? current.responsibleColumn : "";
      return { ...current, columns, labelColumn: label, responsibleColumn: responsible };
    });
  }

  function removeColumn(localId: string) {
    setForm((current) => ({
      ...current,
      columns: current.columns.filter((column) => column.localId !== localId),
      labelColumn: current.labelColumn === localId ? "" : current.labelColumn,
      responsibleColumn: current.responsibleColumn === localId ? "" : current.responsibleColumn,
    }));
  }

  function addColumn() {
    setForm((current) => ({
      ...current,
      columns: [...current.columns, { localId: newLocalId(), title: t("columns.newTitle", { number: current.columns.length + 1 }), value_type: "text" }],
    }));
  }

  function moveColumnTo(from: number, to: number) {
    setForm((current) => {
      if (to < 0 || to >= current.columns.length || from === to) return current;
      const columns = [...current.columns];
      const [moved] = columns.splice(from, 1);
      columns.splice(to, 0, moved);
      return { ...current, columns };
    });
  }

  // «Erweitert: Rollen der Spalten» (1.13): leer = «Automatisch · <erste passende Spalte>»
  const roleColumns = form.columns.map((column, index) => ({ id: column.localId, value_type: column.value_type, sort_index: index, title: column.title }));
  const labelOptions = form.columns.filter((column) => !isPersonType(column.value_type)).map(({ localId, title }) => ({ localId, title }));
  const responsibleOptions = form.columns.filter((column) => isPersonType(column.value_type)).map(({ localId, title }) => ({ localId, title }));
  const autoLabel = labelColumnOf(roleColumns, null);
  const autoResponsible = responsibleColumnOf(roleColumns, null);
  const titleOfLocal = (localId: string) => form.columns.find((column) => column.localId === localId)?.title || t("columns.untitled");
  const roleText = (localId: string, auto: { title: string } | null) =>
    localId ? titleOfLocal(localId) : auto ? t("columns.roleAutoWith", { title: auto.title || t("columns.untitled") }) : t("columns.roleNoneAvailable");
  const roleSummary = t("formModal.advancedSummary", {
    label: roleText(form.labelColumn, autoLabel && !isPersonType(autoLabel.value_type) ? autoLabel : null),
    responsible: roleText(form.responsibleColumn, autoResponsible),
  });
  const retypedCount = form.columns.filter((column) => column.savedType && column.savedType !== column.value_type).length;
  // Umwandelbarer Typwechsel: speichern erst mit gültiger Vorschau (nicht gesperrt, nicht zu viele Optionen)
  const conversionPending = form.columns.some((column) => column.id && column.savedType && canConvert(column.savedType, column.value_type) && !convertsOnSave(column));

  return (
    <Modal
      open
      onClose={onClose}
      title={definition ? t("formModal.editTitle") : t("formModal.createTitle")}
      description={t("formModal.description")}
      size="wide"
      className="list-definition-modal"
      footer={<div className="list-definition-footer">
        <span className={`list-definition-foot-note${retypedCount ? " list-definition-foot-note-warning" : ""}`}>
          {retypedCount ? t("formModal.retypedNote", { count: retypedCount }) : definition ? t("formModal.appliesNow") : null}
        </span>
        <div className="modal-actions"><button type="button" className="button-ghost" onClick={onClose}>{t("formModal.cancel")}</button>
          <button data-modal-save form="list-definition-form" type="submit" className="button-primary" disabled={conversionPending || !form.name.trim() || !form.columns.length || form.columns.some((column) => !column.title.trim() || !columnSettingsValid(column, (optionId) => (column.id ? optionUsage(column.id, optionId) : 0)))}>{definition ? t("formModal.save") : t("formModal.create")}</button></div>
      </div>}
    >
      <ModalSaveForm id="list-definition-form" className="list-definition-form" onSubmit={saveDefinition}>
        <div className="list-definition-layout">
          <div className="list-definition-main grid">
            {definition ? <ListCircleNotice binding={binding} /> : null}
            <div className="two-col">
              <label className="field-stack"><span className="field-label">{t("formModal.name")}</span>
                <input value={form.name} placeholder={t("formModal.namePlaceholder")} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} required />
              </label>
              <label className="field-stack"><span className="field-label">{t("formModal.description2")} · <span className="muted">{t("formModal.optional")}</span></span>
                <input value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} placeholder={t("formModal.descriptionPlaceholder")} />
              </label>
            </div>
            <section className="list-definition-columns-section" aria-labelledby="list-definition-columns-title">
              <div className="list-definition-section">
                <h3 id="list-definition-columns-title" className="list-definition-section-title">{t("formModal.columns")}</h3>
                <span className="list-definition-count">{t("columns.count", { count: form.columns.length })}</span>
                <HelpPopover topic={t("formModal.dataType")} docs={{ page: "listen", anchor: "datentypen" }}>
                  {t("help.dataType")}
                </HelpPopover>
              </div>
              <ol className="list-definition-columns">
                {form.columns.map((column, index) => {
                  const retyped = Boolean(column.savedType && column.savedType !== column.value_type);
                  const converts = Boolean(definition && column.id && column.savedType && canConvert(column.savedType, column.value_type));
                  const hint = conversionHint(column);
                  return (
                    <li className="list-definition-column-item" key={column.localId}>
                      <div className="list-definition-column-row">
                        <span className="list-definition-number" aria-hidden="true">{index + 1}</span>
                        <input
                          aria-label={t("columns.titleLabel", { number: index + 1 })}
                          aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                          data-reorder-key={`list-column-${column.localId}`}
                          value={column.title}
                          placeholder={t("columns.titlePlaceholder")}
                          onChange={(event) => updateColumn(column.localId, { title: event.target.value })}
                          onKeyDown={(event) => reorderKeyDown(event, {
                            index,
                            count: form.columns.length,
                            move: moveColumnTo,
                            focusKey: `list-column-${column.localId}`,
                          })}
                          required
                        />
                        <ListColumnTypeMenu
                          value={column.value_type}
                          label={t("columns.typeLabel", { number: index + 1 })}
                          saved={Boolean(column.savedType)}
                          onChange={(type) => updateColumn(column.localId, { value_type: type })}
                        />
                        <ActionMenu
                          ariaLabel={t("columns.moreActions", { title: column.title || t("columns.untitled") })}
                          icon="⋯"
                          triggerClassName="button-icon-soft"
                          items={[
                            { label: t("columns.moveUpShort"), disabled: index === 0, onClick: () => moveColumnTo(index, index - 1) },
                            { label: t("columns.moveDownShort"), disabled: index === form.columns.length - 1, onClick: () => moveColumnTo(index, index + 1) },
                            { label: t("columns.removeShort"), danger: true, separatorBefore: true, disabled: form.columns.length <= 1, onClick: () => removeColumn(column.localId) },
                          ]}
                        />
                      </div>
                      {retyped ? (
                        <div className="list-definition-column-warning" role="status">
                          <span>{converts ? t("conversion.hint") : t("columns.typeChangeHint")}</span>
                          <button type="button" className="button-ghost" onClick={() => updateColumn(column.localId, { value_type: column.savedType!, conversion: null })}>{t("columns.undo")}</button>
                        </div>
                      ) : null}
                      {retyped && converts && definition ? (
                        <ListColumnConversion listId={definition.id} column={column} onChange={(conversion) => updateColumn(column.localId, { conversion })} />
                      ) : null}
                      {hint && !boundColumns.has(column.id!) ? (
                        <div className="list-definition-column-hint" role="note">
                          <span>{t(`conversion.looksLike.${hint}`)}</span>
                          <button type="button" className="button-ghost" onClick={() => updateColumn(column.localId, { value_type: hint })}>
                            {t("conversion.convertTo", { type: t(`valueTypes.${hint}`) })}
                          </button>
                        </div>
                      ) : null}
                      <ListColumnSettings column={column} index={index} optionUsage={optionUsage} onChange={(patch) => updateColumn(column.localId, patch)} />
                    </li>
                  );
                })}
              </ol>
              <div className="list-definition-add">
                <button type="button" className="button-secondary" disabled={form.columns.length >= MAX_COLUMNS} onClick={addColumn}>{t("columns.add")}</button>
                {form.columns.length >= MAX_COLUMNS ? <span className="field-help">{t("columns.limit", { max: MAX_COLUMNS })}</span> : null}{/* i18n-ok: Vergleich, kein Text */}
                <span className="field-help">{t("columns.reorderHint")}</span>
              </div>
            </section>
            <section className="list-definition-advanced">
              <button
                type="button"
                className="list-definition-advanced-toggle"
                aria-expanded={advancedOpen}
                aria-controls="list-definition-advanced-body"
                onClick={() => setAdvancedOpen((current) => !current)}
              >
                <span className="list-definition-advanced-chevron" aria-hidden="true">›</span>
                <span className="list-definition-advanced-text">
                  <span className="list-definition-section-title">{t("formModal.advanced")}</span>
                  <span className="list-definition-advanced-summary">{roleSummary}</span>
                </span>
              </button>
              {advancedOpen ? (
                <div id="list-definition-advanced-body" className="list-definition-advanced-body">
                  <p className="field-help">{t("formModal.advancedIntro")}</p>
                  <div className="list-definition-roles">
                    <div className="list-definition-role-card">
                      <strong>{t("columns.roleLabel")}</strong>
                      <span className="field-help">{t("columns.roleLabelHelp")}</span>
                      <ListRoleChips
                        label={t("columns.roleLabel")}
                        options={labelOptions}
                        value={form.labelColumn}
                        autoTitle={autoLabel?.title ?? null}
                        emptyMessage={t("columns.noLabelColumn")}
                        onChange={(localId) => setForm((current) => ({ ...current, labelColumn: localId }))}
                      />
                    </div>
                    <div className="list-definition-role-card">
                      <strong>{t("columns.roleResponsible")}</strong>
                      <span className="field-help">{t("columns.roleResponsibleHelp")}</span>
                      <ListRoleChips
                        label={t("columns.roleResponsible")}
                        options={responsibleOptions}
                        value={form.responsibleColumn}
                        autoTitle={autoResponsible?.title ?? null}
                        emptyMessage={t("columns.noPersonColumn")}
                        onChange={(localId) => setForm((current) => ({ ...current, responsibleColumn: localId }))}
                      />
                    </div>
                  </div>
                </div>
              ) : null}
            </section>
          </div>
          <aside className="list-definition-side" aria-label={t("formModal.sideLabel")}>
            <section className="list-definition-side-section" aria-labelledby="list-definition-preview-title">
              <h3 id="list-definition-preview-title" className="list-definition-side-title">{t("formModal.preview")}</h3>
              <div className="list-definition-preview"><table className="data-table"><thead><tr>{form.columns.map((column) => <th key={column.localId}><span className="list-definition-preview-head"><ListValueTypeIcon type={column.value_type} />{column.title}</span></th>)}</tr></thead>
                <tbody>{[0, 1].map((row) => <tr key={row}>{form.columns.map((column) => <td key={column.localId}><span className={column.value_type === "text" ? "" : "list-definition-example"}>{t(`previewValues.${column.value_type}.${row}`)}</span></td>)}</tr>)}</tbody>
              </table></div>
              <span className="field-help">{t("formModal.previewHint")}</span>
            </section>
            <section className="list-definition-side-section" aria-labelledby="list-definition-settings-title">
              <h3 id="list-definition-settings-title" className="list-definition-side-title">{t("formModal.settings")}</h3>
              <Switch
                checked={form.is_active}
                onChange={(checked) => setForm((current) => ({ ...current, is_active: checked }))}
                label={t("formModal.active")}
                help={t("formModal.activeHelp")}
              />
              <Switch
                checked={form.is_group_source}
                onChange={(checked) => setForm((current) => ({ ...current, is_group_source: checked }))}
                label={t("formModal.groupSource")}
                help={t("help.groupSource")}
              />
            </section>
          </aside>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
