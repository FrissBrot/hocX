"use client";

import type { Route } from "next";
import Link from "next/link";
import { MouseEvent, ReactNode, useId } from "react";
import { useTranslations } from "next-intl";

/**
 * Kleine Bausteine der Assistenten-Schritte (Optik in app/styles/setup.css).
 * - SetupLinkCard: Hinweis mit Link in die zuständige Seite (neuer Tab, der Assistent bleibt offen).
 * - SetupActionCard: dasselbe mit Knopf, der einen Dialog im Assistenten öffnet.
 * - SetupChoiceList: Auswahl als Karten aus echten Radio- oder Checkbox-Feldern (Pfeiltasten bzw.
 *   Leertaste wie gewohnt, Enter sendet das Schrittformular).
 */

export function SetupLinkCard({
  title,
  description,
  href,
  label,
  children,
  onOpen,
}: {
  title: string;
  description?: ReactNode;
  href: string;
  label: string;
  children?: ReactNode;
  /** Vor dem Öffnen (z. B. ungespeicherte Wahl erst speichern); darf das Öffnen selbst übernehmen (preventDefault) */
  onOpen?: (event: MouseEvent<HTMLAnchorElement>) => void;
}) {
  const t = useTranslations("setup.wizard");
  return (
    <div className="setup-link-card">
      <div className="setup-link-card-text">
        <strong>{title}</strong>
        {description ? <span className="muted">{description}</span> : null}
        {children}
      </div>
      <Link className="button-secondary" href={href as Route} target="_blank" rel="noopener" onClick={onOpen}>
        {label}
        <span className="visually-hidden"> ({t("newTab")})</span>
      </Link>
    </div>
  );
}

/** Wie SetupLinkCard, öffnet aber einen Dialog im Assistenten (z. B. hitobito verbinden). */
export function SetupActionCard({ title, description, label, onClick }: { title: string; description?: ReactNode; label: string; onClick: () => void }) {
  return (
    <div className="setup-link-card">
      <div className="setup-link-card-text">
        <strong>{title}</strong>
        {description ? <span className="muted">{description}</span> : null}
      </div>
      <button type="button" className="button-secondary" onClick={onClick}>
        {label}
      </button>
    </div>
  );
}

export type SetupChoiceOption<V extends string> = { value: V; title: string; description?: string; meta?: string; disabled?: boolean };

export function SetupChoiceList<V extends string>({
  legend,
  options,
  value,
  onChange,
  name,
}: {
  legend: string;
  options: SetupChoiceOption<V>[];
  value: V | null;
  onChange: (value: V) => void;
  name?: string;
}) {
  const fallback = useId();
  return (
    <fieldset className="setup-choice-list">
      <legend className="field-label">{legend}</legend>
      {options.map((option) => (
        <label key={option.value} className={`setup-choice${value === option.value ? " setup-choice-active" : ""}`}>
          <input
            type="radio"
            name={name ?? fallback}
            value={option.value}
            checked={value === option.value}
            disabled={option.disabled}
            onChange={() => onChange(option.value)}
          />
          <span className="setup-choice-text">
            <strong>
              {option.title}
              {option.meta ? <span className="setup-choice-meta">{option.meta}</span> : null}
            </strong>
            {option.description ? <span className="muted">{option.description}</span> : null}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

export function SetupCheckList<V extends string>({
  legend,
  options,
  values,
  onChange,
  stacked = false,
}: {
  legend: string;
  options: (SetupChoiceOption<V> & { extra?: ReactNode })[];
  values: V[];
  onChange: (values: V[]) => void;
  /** Untereinander statt in Spalten (Optionen mit eingebetteten Formularen) */
  stacked?: boolean;
}) {
  return (
    <fieldset className={`setup-choice-list${stacked ? " setup-choice-list-stack" : ""}`}>
      <legend className="field-label">{legend}</legend>
      {options.map((option) => {
        const checked = values.includes(option.value);
        return (
          <div key={option.value} className={`setup-choice${checked ? " setup-choice-active" : ""}`}>
            <input
              id={`setup-check-${option.value}`}
              type="checkbox"
              checked={checked}
              disabled={option.disabled}
              onChange={() => onChange(checked ? values.filter((value) => value !== option.value) : [...values, option.value])}
            />
            <span className="setup-choice-text">
              <label htmlFor={`setup-check-${option.value}`}>
                <strong>{option.title}</strong>
              </label>
              {option.description ? <span className="muted">{option.description}</span> : null}
              {option.extra}
            </span>
          </div>
        );
      })}
    </fieldset>
  );
}

/** Kurze Liste mit Nummer (persönliche Schritte «So arbeitest du», «Kasse kennenlernen»). */
export function SetupNumberedList({ items }: { items: { title: string; description: string }[] }) {
  return (
    <ol className="setup-numbered">
      {items.map((item) => (
        <li key={item.title}>
          <strong>{item.title}</strong>
          <span className="muted">{item.description}</span>
        </li>
      ))}
    </ol>
  );
}
