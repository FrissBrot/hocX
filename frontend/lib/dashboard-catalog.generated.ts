// GENERATED FILE - do not edit by hand. Source of truth: permissions/dashboard-widgets.json (repo root).
// Regenerate with: python3 scripts/sync-dashboard-catalog.py
// Bewusst ohne Berechtigungen: was ein Konto sieht, liefert GET /api/dashboard.

export const DASHBOARD_LAYOUT_VERSION = 1;

export const DASHBOARD_WIDGET_IDS = ["session", "todos", "agenda", "drafts", "approve", "packages", "attend", "counts", "cash", "fines", "tx", "chart", "myfines", "subs", "review", "files", "org", "access", "security"] as const;
export type DashboardWidgetId = (typeof DASHBOARD_WIDGET_IDS)[number];

export const DASHBOARD_FOCUS_IDS = ["admin", "cash", "meet", "member"] as const;
export type DashboardFocusId = (typeof DASHBOARD_FOCUS_IDS)[number];

export const DASHBOARD_QUICK_ACTIONS = ["invite", "new_protocol", "new_transaction", "new_fine", "new_todo"] as const;
export type DashboardQuickAction = (typeof DASHBOARD_QUICK_ACTIONS)[number];

export const DASHBOARD_SIZES = ["S", "M", "L", "XL"] as const;
export type DashboardWidgetSize = (typeof DASHBOARD_SIZES)[number];

/** Spalten im 12er-Raster je Grösse */
export const DASHBOARD_SIZE_COLUMNS: Record<DashboardWidgetSize, number> = { S: 4, M: 6, L: 8, XL: 12 };

/** Erlaubte Grössen je Widget */
export const DASHBOARD_WIDGET_SIZES: Record<DashboardWidgetId, readonly DashboardWidgetSize[]> = {
  session: ["M", "L", "XL"],
  todos: ["S", "M", "L", "XL"],
  agenda: ["S", "M", "L", "XL"],
  drafts: ["S", "M", "L", "XL"],
  approve: ["S", "M", "L", "XL"],
  packages: ["S", "M", "L", "XL"],
  attend: ["S", "M"],
  counts: ["M", "L"],
  cash: ["M", "L", "XL"],
  fines: ["S", "M", "L", "XL"],
  tx: ["S", "M", "L", "XL"],
  chart: ["M", "L", "XL"],
  myfines: ["S", "M", "L"],
  subs: ["S", "M", "L", "XL"],
  review: ["S", "M", "L", "XL"],
  files: ["S", "M", "L", "XL"],
  org: ["M", "L", "XL"],
  access: ["S", "M", "L"],
  security: ["S", "M", "L"],
};
