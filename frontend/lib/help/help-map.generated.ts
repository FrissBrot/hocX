// Generiert von scripts/sync-help-map.py aus help/map.json - nicht von Hand ändern.
// Ziele des KI-Assistenten (Navigation «Hierhin», Spotlight über data-help-id).

export const HELP_TARGETS = {
  "dashboard": { kind: "page", route: "/" },
  "my_tasks": { kind: "page", route: "/my-tasks" },
  "protocols": { kind: "page", route: "/protocols" },
  "protocols.create": { kind: "action", route: "/protocols" },
  "protocols.block.new_event": { kind: "action", route: "/protocols" },
  "protocols.block.people": { kind: "action", route: "/protocols" },
  "protocols.close_check": { kind: "action", route: "/protocols" },
  "events": { kind: "page", route: "/events" },
  "agenda": { kind: "page", route: "/agenda" },
  "todos": { kind: "page", route: "/todos" },
  "todos.create": { kind: "action", route: "/todos" },
  "todos.remind": { kind: "action", route: "/todos" },
  "submissions": { kind: "page", route: "/submission-assignments" },
  "finances": { kind: "page", route: "/finances" },
  "finances.reports": { kind: "page", route: "/finances/reports" },
  "finances.from_receipt": { kind: "action", route: "/finances" },
  "fines": { kind: "page", route: "/fines" },
  "participants": { kind: "page", route: "/participants" },
  "files": { kind: "page", route: "/files" },
  "photos": { kind: "page", route: "/photos" },
  "lists": { kind: "page", route: "/lists" },
  "lists.from_file": { kind: "action", route: "/lists" },
  "lists.columns": { kind: "action", route: "/lists" },
  "lists.classification": { kind: "action", route: "/lists" },
  "templates": { kind: "setting", route: "/templates" },
  "task_packages": { kind: "setting", route: "/task-packages" },
  "users": { kind: "setting", route: "/users" },
  "access_security": { kind: "setting", route: "/users/security" },
  "reading_circles": { kind: "setting", route: "/users/reading-circles" },
  "access_who_missing": { kind: "action", route: "/users" },
  "reading_circles.from_list": { kind: "action", route: "/users/reading-circles" },
  "reading_circles.from_matrix": { kind: "action", route: "/users/reading-circles" },
  "people_settings": { kind: "setting", route: "/tenant-settings/people" },
  "tenant_profile": { kind: "setting", route: "/tenant-settings" },
  "subscription": { kind: "setting", route: "/tenant-settings/abo" },
  "subscription_assistant": { kind: "setting", route: "/tenant-settings/abo?tab=assistant" },
  "package_request": { kind: "action", route: "/tenant-settings/abo?tab=assistant" },
  "privacy": { kind: "setting", route: "/tenant-settings/privacy" },
  "assistant_settings": { kind: "setting", route: "/tenant-settings/assistant" },
  "security": { kind: "setting", route: "/tenant-settings/security" },
  "profile": { kind: "page", route: "/profile" },
  "profile.contact": { kind: "action", route: "/profile" },
  "finances.invoices": { kind: "page", route: "/finances/invoices" },
  "finances.invoices.new": { kind: "action", route: "/finances/invoices" },
  "finances.invoices.settings": { kind: "action", route: "/finances/invoices" },
  "my_invoices": { kind: "page", route: "/my-invoices" },
} as const;

export type HelpId = keyof typeof HELP_TARGETS;

export function isHelpId(value: unknown): value is HelpId {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(HELP_TARGETS, value);
}
