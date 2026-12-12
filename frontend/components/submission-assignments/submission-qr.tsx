"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";

/** Dateiname für den QR-Code aus dem Titel (nur Buchstaben, Ziffern, Bindestrich). */
function qrFileName(title: string): string {
  const slug = title.normalize("NFKD").replace(/[^\w-]+/g, "-").replace(/-+/g, "-").replace(/^-|-$/g, "").slice(0, 60);
  return `${slug || "abgabe"}-qr.png`;
}

/**
 * QR-Code zur öffentlichen Adresse einer Abgabe (Design «hocX Abgaben neu», «Abgabe teilen»).
 * Er enthält nur den Link, den man ohnehin teilt; die Bibliothek lädt erst beim Anzeigen nach,
 * damit die Seite beim ersten Laden nicht grösser wird.
 */
export function SubmissionQrCode({ url, title, size = 176 }: { url: string; title: string; size?: number }) {
  const t = useTranslations("submissionAssignments");
  const [dataUrl, setDataUrl] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setDataUrl(null);
    import("qrcode")
      .then((QRCode) => QRCode.toDataURL(url, { width: size * 2, margin: 1, errorCorrectionLevel: "M" }))
      .then((value) => {
        if (!cancelled) setDataUrl(value);
      })
      .catch(() => {
        if (!cancelled) setDataUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [url, size]);

  return (
    <div className="subm-qr">
      <div className="subm-qr-frame" style={{ width: size, height: size }}>
        {dataUrl ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={dataUrl} alt={t("share.qrAlt", { title })} width={size} height={size} />
        ) : (
          <div className="subm-qr-placeholder" aria-hidden="true" />
        )}
      </div>
      {dataUrl ? (
        <a className="button-secondary" href={dataUrl} download={qrFileName(title)}>
          {t("share.qrDownload")}
        </a>
      ) : null}
    </div>
  );
}

/** «Abgabe teilen»: Link zum Kopieren und QR-Code (z. B. für einen Aushang). */
export function SubmissionShareModal({
  open,
  title,
  url,
  linkName,
  onClose,
}: {
  open: boolean;
  title: string;
  url: string | null;
  linkName: string | null;
  onClose: () => void;
}) {
  const t = useTranslations("submissionAssignments");
  return (
    <Modal open={open && url !== null} onClose={onClose} title={t("share.title")} description={title}>
      {url ? (
        <div className="subm-share-modal">
          <SubmissionQrCode url={url} title={title} />
          <div className="grid">
            <CopyField label={t("publicLinkLabel")} value={url} />
            <p className="field-help">{linkName ? t("share.viaLink", { name: linkName }) : t("share.noLogin")}</p>
          </div>
        </div>
      ) : null}
      <div className="modal-actions">
        <button type="button" className="button-primary" onClick={onClose}>
          {t("done")}
        </button>
      </div>
    </Modal>
  );
}
