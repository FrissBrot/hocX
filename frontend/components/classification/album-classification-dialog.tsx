"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

/**
 * Stufe eines eigenen Albums (1.16, K5): wer das Album sieht, ob ein Link oder eine
 * Partner-Organisation es zeigt, und Album-Standard - Bilder, die ins Album kommen, werden
 * mindestens auf diese Stufe gehoben. Beim Hochstufen wahlweise auch die vorhandenen Bilder.
 */
export function AlbumClassificationDialog({
  open,
  albumId,
  current,
  onClose,
  onDone,
}: {
  open: boolean;
  albumId: string;
  current: number;
  onClose: () => void;
  onDone: (level: number) => void;
}) {
  const t = useTranslations("files.classification");
  const showToast = useToast();
  const [applyToItems, setApplyToItems] = useState(true);

  async function submit(level: number, reason: string | null) {
    const result = await browserApiFetch<{ classification: number; raised_items: number }>(`/api/files/albums/${albumId}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason, apply_to_items: applyToItems && level > current }),
      stepUpDescription: t("stepUpDescription"),
    });
    showToast(result && result.raised_items > 0 ? t("albumSavedItemsToast", { count: result.raised_items }) : t("albumSavedToast"), "success");
    onDone(result?.classification ?? level);
  }

  return (
    <ClassificationDialog open={open} onClose={onClose} title={t("albumTitle")} description={t("albumDescription")} current={current} onSubmit={submit}>
      <label className="checkbox-row">
        <input type="checkbox" checked={applyToItems} onChange={(event) => setApplyToItems(event.target.checked)} />
        <span>{t("albumApplyToItems")}</span>
      </label>
    </ClassificationDialog>
  );
}
