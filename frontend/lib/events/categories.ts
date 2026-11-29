// Termin-Kategorien mit eigenem Verhalten - Gegenstück zu backend/app/services/event_categories.py.
// «Ferien & Feiertage» (Code `holiday`, feste ID 5, Migration 0360_openholidays) sind Info-Termine
// aus dem Datenconnector OpenHolidays: keine Fotos, keine Statistik/Anwesenheit/Bussen, keine Zyklen,
// in Terminlisten von Protokollen nur, wenn der Baustein sie einschliesst.
export const HOLIDAY_EVENT_CATEGORY_ID = 5;

export function isHolidayEvent(event: { event_category_id?: number | null } | null | undefined): boolean {
  return event?.event_category_id === HOLIDAY_EVENT_CATEGORY_ID;
}
