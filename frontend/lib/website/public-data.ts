import { backendFetch } from "@/lib/api/client";
import type { PublicCustomer, PublicCustomerCount } from "@/types/api";

// Kundenliste und Anzahl der Website je Frontend-Prozess 60 s halten (Security-Review Website v2):
// alle Besucher teilen beim Backend dieselbe Quell-IP und damit ein Rate-Limit; ohne diesen Speicher
// verbrauchte jeder Seitenaufruf Treffer, und viele Aufrufe liessen die Kundenleiste verschwinden.
// Fehlschläge werden nicht gespeichert. Preise und Abos bleiben ungespeichert (live aus der DB).
export const PUBLIC_DATA_TTL_MS = 60_000;

const cache = new Map<string, { until: number; value: unknown }>();

async function cached<T>(path: string): Promise<T | null> {
  const now = Date.now();
  const hit = cache.get(path);
  if (hit && hit.until > now) return hit.value as T;
  const value = await backendFetch<T>(path);
  if (value !== null) cache.set(path, { until: now + PUBLIC_DATA_TTL_MS, value });
  return value;
}

export function websiteCustomers(): Promise<PublicCustomer[] | null> {
  return cached<PublicCustomer[]>("/api/public/customers");
}

export function websiteCustomerCount(): Promise<PublicCustomerCount | null> {
  return cached<PublicCustomerCount>("/api/public/customers/count");
}

/** Nur für Tests. */
export function clearWebsitePublicData(): void {
  cache.clear();
}
