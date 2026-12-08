"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { SearchInput } from "@/components/ui/search-input";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode, type CloudNode } from "@/lib/files/file-import";
import { formatFileSize } from "@/lib/utils/format";

import { ImportIcon } from "./import-source-mark";

// Eigener Ordnerbaum (Entscheid E-4, kein Anbieter-Picker): live beim Anbieter gelesen, Ebene für
// Ebene nachgeladen. Ein gewählter Ordner umfasst alles darunter - Kinder erscheinen dann als
// mitgewählt (gesperrt). Bedienung: Tab über Aufklappknöpfe und Checkboxen, Leertaste/Enter.
// Das Filterfeld durchsucht nur, was schon geladen ist (geöffnete Ordner) - es fragt den Anbieter
// nicht ab. Treffer bleiben mit ihren übergeordneten Ordnern sichtbar, unter einem Treffer alles.

type Branch = { nodes: CloudNode[]; cursor: string | null; loading: boolean; error: string | null };

type Props = {
  jobId: string;
  selected: ReadonlyMap<string, unknown>;
  /** trail: Anzeigenamen der übergeordneten Ordner (für die Auswahl in der Seitenleiste). */
  onToggle: (node: CloudNode, checked: boolean, trail: string[]) => void;
  onRequestTier: (tier: string) => void;
};

export function ImportCloudTree({ jobId, selected, onToggle, onRequestTier }: Props) {
  const t = useTranslations("fileImport");
  const [branches, setBranches] = useState<Record<string, Branch>>({});
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const needle = filter.trim().toLowerCase();

  const load = useCallback(
    async (key: string, ref: string | null, cursor: string | null) => {
      setBranches((current) => ({
        ...current,
        [key]: { nodes: cursor ? current[key]?.nodes ?? [] : [], cursor: null, loading: true, error: null },
      }));
      try {
        // POST: das Lesen erneuert Tokens beim Anbieter (zustandsändernd, nie per GET)
        const page = await browserApiFetch<{ nodes: CloudNode[]; cursor: string | null }>(`/api/cloud-import/jobs/${jobId}/browse`, {
          method: "POST",
          body: JSON.stringify({ ref, cursor }),
        });
        setBranches((current) => ({
          ...current,
          [key]: { nodes: [...(cursor ? current[key]?.nodes ?? [] : []), ...page.nodes], cursor: page.cursor, loading: false, error: null },
        }));
      } catch (error) {
        const code = apiErrorCode(error) ?? "generic";
        setBranches((current) => ({ ...current, [key]: { nodes: current[key]?.nodes ?? [], cursor, loading: false, error: code } }));
      }
    },
    [jobId],
  );

  useEffect(() => {
    void load("", null, null);
  }, [load]);

  function toggleOpen(node: CloudNode) {
    const opening = !open.has(node.ref);
    if (opening && !branches[node.ref]) void load(node.ref, node.ref, null);
    setOpen((current) => {
      const next = new Set(current);
      if (opening) next.add(node.ref);
      else next.delete(node.ref);
      return next;
    });
  }

  const matches = (node: CloudNode) => nodeName(t, node).toLowerCase().includes(needle);
  // sichtbar: selbst ein Treffer oder ein geöffneter Ordner mit einem Treffer darunter
  const visible = (node: CloudNode): boolean =>
    matches(node) || (open.has(node.ref) && (branches[node.ref]?.nodes ?? []).some(visible));
  const countMatches = (key: string): number =>
    (branches[key]?.nodes ?? []).reduce((sum, node) => sum + (matches(node) ? 1 : 0) + (open.has(node.ref) ? countMatches(node.ref) : 0), 0);

  /** showAll: ein übergeordneter Ordner ist selbst ein Treffer - darunter wird nichts ausgeblendet. */
  function renderBranch(key: string, inherited: boolean, depth: number, trail: string[], showAll: boolean) {
    const branch = branches[key];
    if (!branch) return null;
    const nodes = showAll ? branch.nodes : branch.nodes.filter(visible);
    return (
      <ul className={depth === 0 ? "file-import-tree" : "file-import-tree-children"}>
        {nodes.map((node) => {
          const name = nodeName(t, node);
          return (
            <TreeRow
              key={node.ref}
              node={node}
              name={name}
              root={depth === 0}
              open={open.has(node.ref)}
              inherited={inherited}
              checked={inherited || selected.has(node.ref)}
              onToggleOpen={() => toggleOpen(node)}
              onToggle={(checked) => onToggle(node, checked, trail)}
              onRequestTier={onRequestTier}
            >
              {open.has(node.ref) ? renderBranch(node.ref, inherited || selected.has(node.ref), depth + 1, [...trail, name], showAll || matches(node)) : null}
            </TreeRow>
          );
        })}
        {branch.loading ? (
          <li className="file-import-tree-status">
            <progress className="gallery-upload-progress" aria-label={t("cloud.loading")} />
          </li>
        ) : null}
        {branch.error ? (
          <li className="file-import-tree-status muted">
            {t.has(`cloud.errors.${branch.error}`) ? t(`cloud.errors.${branch.error}`) : t("errors.generic")}{" "}
            <button type="button" className="button-secondary button-ghost" onClick={() => void load(key, key || null, branch.cursor)}>
              {t("cloud.retry")}
            </button>
          </li>
        ) : null}
        {!branch.loading && !branch.error && branch.cursor ? (
          <li className="file-import-tree-status">
            <button type="button" className="button-secondary button-ghost" onClick={() => void load(key, key || null, branch.cursor)}>
              {t("cloud.loadMore")}
            </button>
          </li>
        ) : null}
        {!branch.loading && !branch.error && branch.nodes.length === 0 ? (
          <li className="file-import-tree-status muted">{t("cloud.emptyFolder")}</li>
        ) : null}
      </ul>
    );
  }

  return (
    <div className="file-import-tree-wrap">
      <SearchInput
        className="file-import-tree-filter"
        value={filter}
        onChange={setFilter}
        placeholder={t("cloud.filter")}
        clearLabel={t("cloud.filterClear")}
        aria-describedby={needle ? "file-import-tree-filter-result" : undefined}
        autoComplete="off"
        spellCheck={false}
        onKeyDown={(event) => {
          // Escape leert zuerst das Feld (und schliesst nichts darüber)
          if (event.key === "Escape" && filter) {
            event.stopPropagation();
            setFilter("");
          }
        }}
      />
      {/* immer im DOM: Screenreader melden die Trefferzahl nur aus einer bestehenden Live-Region */}
      <p className={needle ? "field-help file-import-tree-filter-result" : "visually-hidden"} id="file-import-tree-filter-result" role="status">
        {needle ? t("cloud.filterResult", { count: countMatches("") }) : ""}
      </p>
      <div className="file-import-tree-shell" aria-label={t("cloud.treeLabel")} role="group">{renderBranch("", false, 0, [], needle === "")}</div>
    </div>
  );
}

type TFunc = ((key: string, values?: Record<string, string | number>) => string) & { has: (key: string) => boolean };

/** Anzeigename eines Knotens (Wurzeln wie «Mein OneDrive» übersetzt). */
export function nodeName(t: TFunc, node: CloudNode): string {
  return node.label_key && t.has(`cloud.roots.${node.label_key}`) ? t(`cloud.roots.${node.label_key}`) : node.name;
}

type RowProps = {
  node: CloudNode;
  name: string;
  root: boolean;
  open: boolean;
  inherited: boolean;
  checked: boolean;
  onToggleOpen: () => void;
  onToggle: (checked: boolean) => void;
  onRequestTier: (tier: string) => void;
  children: React.ReactNode;
};

function TreeRow({ node, name, root, open, inherited, checked, onToggleOpen, onToggle, onRequestTier, children }: RowProps) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const folder = node.kind === "folder";
  const locked = !node.available;
  const note = locked && node.requires_tier ? t("cloud.lockedNote") : inherited ? t("cloud.inheritedNote") : null;
  const meta = folder
    ? node.child_count != null ? t("cloud.childCount", { count: node.child_count }) : null
    : `${formatFileSize(node.size ?? 0, locale)}${node.file_kind === "other" ? ` · ${t("cloud.notImported")}` : ""}`;
  return (
    <li className="file-import-tree-item">
      <div className={checked && !inherited ? "file-import-tree-row file-import-tree-row-selected" : "file-import-tree-row"}>
        {folder && !locked ? (
          <button
            type="button"
            className="button-icon-soft button-icon-soft-sm file-import-tree-toggle"
            aria-expanded={open}
            aria-label={t(open ? "cloud.collapse" : "cloud.expand", { name })}
            onClick={onToggleOpen}
          >
            <ImportIcon name="chevron" className={open ? "file-import-chevron file-import-chevron-open" : "file-import-chevron"} />
          </button>
        ) : (
          <span className="file-import-tree-spacer" aria-hidden="true" />
        )}
        {node.selectable ? (
          <input
            type="checkbox"
            className="file-import-tree-check"
            id={`file-import-node-${node.ref}`}
            checked={checked}
            disabled={inherited}
            onChange={(event) => onToggle(event.target.checked)}
          />
        ) : null}
        <span className={`file-import-tree-icon file-import-tree-icon-${root ? "root" : folder ? "folder" : "file"}`} aria-hidden="true">
          <ImportIcon name={root ? "cloud" : folder ? "folder" : "file"} />
        </span>
        <span className="file-import-tree-text">
          {node.selectable ? (
            <label className="file-import-tree-name" htmlFor={`file-import-node-${node.ref}`}>{name}</label>
          ) : (
            <span className="file-import-tree-name file-import-tree-group">{name}</span>
          )}
          {note ? <span className="file-import-tree-note">{note}</span> : null}
        </span>
        {meta ? <span className="file-import-tree-meta num">{meta}</span> : null}
        {locked && node.requires_tier ? (
          <button type="button" className="button-secondary button-ghost" onClick={() => onRequestTier(node.requires_tier!)}>
            <ImportIcon name="lock" />
            {t("cloud.grantMore")}
          </button>
        ) : null}
      </div>
      {children}
    </li>
  );
}
