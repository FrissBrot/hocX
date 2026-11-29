import { formatDate } from "@/lib/utils/format";
import { featureVersionLabel, localized, type NewsEntry } from "@/lib/website/releases";

// «Neu in hocX x.y»: die neusten Punkte der letzten Feature-Versionen (website/content, in der
// UI-Sprache). Serverseitig gerendert, reiner Text - keine HTML-Auszeichnung aus der Quelle.
export function WebsiteNewsList({ entries, locale, versionLabel, listLabel }: Readonly<{
  entries: NewsEntry[];
  locale: string;
  versionLabel: (version: string) => string;
  listLabel: string;
}>) {
  return (
    <ol className="ws-news-list" aria-label={listLabel}>
      {entries.map((entry, index) => (
        <li key={`${entry.version}-${index}`} className="ws-news-item">
          <span className="ws-news-meta">
            <span className="ws-mono">{versionLabel(featureVersionLabel(entry.version))}</span>
            {entry.date ? <span className="ws-muted">{formatDate(entry.date)}</span> : null}
          </span>
          <span className="ws-news-body">
            <strong>{localized(entry.title, locale)}</strong>
            <span className="ws-muted">{localized(entry.text, locale)}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}
