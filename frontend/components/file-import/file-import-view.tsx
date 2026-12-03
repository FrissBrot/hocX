"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import {
  apiErrorCode,
  cloudSelectionMode,
  cloudSubStep,
  isActive,
  isCloudSource,
  plannedCount,
  readCloudReturn,
  wizardStep,
  type CloudProvider,
  type CloudSelection,
  type ImportJob,
  type ImportSource,
  type PathedFile,
} from "@/lib/files/file-import";

import { ImportProgress } from "./import-progress";
import { ImportReport } from "./import-report";
import { ImportRulesStep } from "./import-rules-step";
import { ImportCloudStep } from "./import-cloud-step";
import { ImportSidebar } from "./import-sidebar";
import { ImportIcon } from "./import-source-mark";
import { ImportSourceStep } from "./import-source-step";
import { ImportStepBar } from "./import-step-bar";

export function FileImportView({
  initialJobs,
  providers,
  initialSource = null,
  backTo = "files",
}: {
  initialJobs: ImportJob[];
  providers: CloudProvider[];
  /** Vorgewählte Quelle aus dem Menü «Fotos/Dateien hinzufügen» (Design 53288f050355). */
  initialSource?: ImportSource | null;
  /** Zurück-Knopf: zur Seite, von der das Menü kam. */
  backTo?: "photos" | "files";
}) {
  const t = useTranslations("fileImport");
  const showToast = useToast();
  // Rückkehr vom Anbieter (OAuth-Callback): Fehlercode in der Query, Abschluss-Token im Fragment
  const [cloudError, setCloudError] = useState<string | null>(null);
  const finishing = useRef(false);
  const [jobs, setJobs] = useState<ImportJob[]>(initialJobs);
  const [selectedId, setSelectedId] = useState<string | null>(() => initialJobs.find(isActive)?.id ?? null);
  const [startingNew, setStartingNew] = useState(false);
  // Kachel der Quellenwahl (vor dem Anlegen des Auftrags) und Auswahl im Ordnerbaum
  const [pendingSource, setPendingSource] = useState<ImportSource>(() =>
    initialSource && (!isCloudSource(initialSource) || providers.some((entry) => entry.key === initialSource))
      ? initialSource
      : providers[0]?.key ?? "zip",
  );
  const [selection, setSelection] = useState<CloudSelection>(() => new Map());
  // Ordner-Quelle: die gewählten Dateien bleiben nur im Speicher dieser Seite (nie im Browser-Speicher).
  const folderFiles = useRef<Map<string, File>>(new Map());

  const selected = jobs.find((job) => job.id === selectedId) ?? null;
  const active = jobs.find(isActive) ?? null;

  const reload = useCallback(async () => {
    const next = await browserApiFetch<ImportJob[]>("/api/cloud-import/jobs");
    setJobs(next);
    return next;
  }, []);

  const replaceJob = useCallback((job: ImportJob) => {
    setJobs((current) => (current.some((entry) => entry.id === job.id) ? current.map((entry) => (entry.id === job.id ? job : entry)) : [job, ...current]));
    setSelectedId(job.id);
  }, []);

  // Stabile Referenz: der Auflisten-Takt im Cloud-Schritt hängt an onJob und soll nicht bei jedem
  // Rendern neu anlaufen
  const replaceCloudJob = useCallback(
    (job: ImportJob) => {
      setCloudError(null);
      replaceJob(job);
    },
    [replaceJob],
  );

  // Nach dem Verwerfen zurück zur Quellenwahl. Den Auftrag sofort lokal als abgebrochen führen:
  // sonst wählt der Effekt unten den (bis zum Neuladen noch aktiven) Entwurf gleich wieder aus.
  const leaveJob = useCallback(async () => {
    const left = selectedId;
    setStartingNew(false);
    setJobs((list) => list.map((entry) => (entry.id === left && isActive(entry) ? { ...entry, status: "cancelled" } : entry)));
    setSelectedId(null);
    await reload();
  }, [reload, selectedId]);

  useEffect(() => {
    if (active && !selectedId && !startingNew) setSelectedId(active.id);
  }, [active, selectedId, startingNew]);

  // Auswahl im Baum gehört zu genau einem Auftrag
  useEffect(() => {
    setSelection(new Map());
  }, [selectedId]);

  useEffect(() => {
    const result = readCloudReturn(window.location.search, window.location.hash);
    // Frischer Stand beim Mount: AppShell tauscht beim Wechsel Desktop/Mobil den Baum aus, die
    // Ansicht wird dann neu gemountet und hätte sonst die veralteten Daten des Seitenaufrufs
    // (z. B. «nicht verbunden» nach der Anmeldung). Beim Abschluss einer Anmeldung liefert
    // /oauth/finish den neuen Stand selbst (ein paralleles Neuladen könnte ihn mit dem alten
    // überschreiben) - auch beim zweiten Effektlauf im Strict Mode, wenn das Fragment schon weg ist.
    if (!result.finish && !finishing.current) void reload().catch(() => undefined);
    if (!result.job && !result.error && !result.notice && !result.finish) return;
    // Token und Codes sofort aus Adresszeile und Verlauf entfernen
    window.history.replaceState(null, "", window.location.pathname);
    if (result.job) setSelectedId(result.job);
    if (result.notice) showToast(t.has(`cloud.notices.${result.notice}`) ? t(`cloud.notices.${result.notice}`) : t("cloud.notices.generic"), "info");
    if (result.error) setCloudError(result.error);
    if (!result.finish || finishing.current) return;
    finishing.current = true;
    browserApiFetch<ImportJob>("/api/cloud-import/oauth/finish", { method: "POST", body: JSON.stringify({ token: result.finish }) })
      .then((job) => {
        replaceJob(job);
        setCloudError(null);
        showToast(t("cloud.connectedToast", { account: job.connection?.account_label ?? "" }), "success");
      })
      .catch((error) => setCloudError(apiErrorCode(error) ?? "generic"));
  }, [reload, replaceJob, showToast, t]);

  function rememberFiles(files: PathedFile[]) {
    folderFiles.current = new Map(files.map((entry) => [entry.path, entry.file]));
  }

  function openJob(id: string) {
    setStartingNew(false);
    setSelectedId(id);
  }

  const current = startingNew ? null : selected;
  const step = wizardStep(current);
  const readOnly = current !== null && !current.is_owner;
  const source: ImportSource = current?.source ?? pendingSource;
  const cloud = isCloudSource(source);
  const provider = cloud ? providers.find((entry) => entry.key === source) ?? null : null;
  const subStep = cloudSubStep(current);
  const cloudStep = step === "source" && !readOnly && current !== null && isCloudSource(current.source);

  const sourceShort = t(current?.takeout ? "source.takeout" : cloud ? `source.providerShort.${source}` : `source.${source}`);
  const subtitles = {
    source:
      step === "source" && !current
        ? t("steps.sub.sourceChoose")
        : current?.connection?.status === "active"
          ? t("steps.sub.sourceConnected", { source: sourceShort })
          : sourceShort,
    rules:
      step === "import" || step === "report"
        ? t("steps.sub.rulesDone", { rules: current?.rules.length ?? 0, files: current ? plannedCount(current) : 0 })
        : t("steps.sub.rules"),
    import:
      step === "import"
        ? t("steps.sub.importRunning")
        : step === "report" && current
          ? t(`steps.sub.importEnd.${current.status === "done" || current.status === "failed" ? current.status : "cancelled"}`)
          : t("steps.sub.import"),
    report: t("steps.sub.report"),
  };
  const subSteps =
    step === "source" && cloud && providers.length
      ? {
          labels: [t("steps.cloud.service"), t("steps.cloud.connect"), t(cloudSelectionMode(provider) === "tree" ? "steps.cloud.folders" : "steps.cloud.files"), t("steps.cloud.listing")],
          current: subStep,
        }
      : null;

  return (
    <div className="grid file-import-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
        <div className="table-toolbar-actions">
          <Link href={backTo === "photos" ? "/photos" : "/files"} className="button-secondary">
            <ImportIcon name="back" />
            {t(backTo === "photos" ? "backToPhotos" : "backToFiles")}
          </Link>
          {!active && !startingNew && selected ? (
            <button type="button" className="button-primary" onClick={() => { setSelectedId(null); setStartingNew(true); }}>
              {t("newImport")}
            </button>
          ) : null}
        </div>
      </div>

      <ImportStepBar step={step} subtitles={subtitles} subSteps={subSteps} />

      <div className="file-import-layout">
        <div className="file-import-main">
          {readOnly && current ? (
            <StatusBanner tone="neutral" message={t("othersImport", { name: current.requested_by_name ?? t("someone") })} />
          ) : null}

          {cloudStep && current ? (
            <ImportCloudStep
              job={current}
              provider={provider}
              returnError={cloudError}
              selected={selection}
              onSelectedChange={setSelection}
              onJob={replaceCloudJob}
              onCancelled={leaveJob}
            />
          ) : null}
          {step === "source" && !readOnly && !cloudStep ? (
            <ImportSourceStep
              providers={providers}
              source={pendingSource}
              onSourceChange={setPendingSource}
              job={current}
              blocked={active !== null && current === null}
              onJob={(job) => { setStartingNew(false); replaceJob(job); }}
              onFiles={rememberFiles}
              onCancelled={leaveJob}
            />
          ) : null}
          {step === "source" && readOnly && current ? (
            <section className="section-card file-import-card">
              <p className="muted">{t(`status.${current.status}`)}</p>
            </section>
          ) : null}
          {step === "rules" && current ? (
            <ImportRulesStep job={current} readOnly={readOnly} onJob={replaceJob} onCancelled={leaveJob} />
          ) : null}
          {step === "import" && current ? (
            <ImportProgress job={current} provider={provider} onJob={replaceJob} folderFiles={folderFiles} onFiles={rememberFiles} />
          ) : null}
          {step === "report" && current ? <ImportReport job={current} onJob={replaceJob} /> : null}
        </div>

        <ImportSidebar
          source={source}
          job={current}
          selection={selection}
          canEditSelection={cloudStep && subStep === 2}
          onRemoveSelection={(ref) => setSelection((value) => { const next = new Map(value); next.delete(ref); return next; })}
          history={!current || step === "report" ? jobs : null}
          currentId={current?.id ?? null}
          onOpen={openJob}
        />
      </div>
    </div>
  );
}
