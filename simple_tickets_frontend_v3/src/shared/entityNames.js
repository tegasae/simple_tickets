import { locale, t } from "./i18n/messages.js";

export const entityIds = {
  clients: "client_id", users: "employee_id", admins: "employee_id",
  departments: "department_id", adminRoles: "role_id", userRoles: "role_id",
};

export function entityName(row) {
  return row?.name?.trim() || [row?.first_name?.trim(), row?.last_name?.trim()].filter(Boolean).join(" ");
}

export function entityOptionLabels(rows, idKey) {
  const counts = new Map();
  const names = rows.map((row) => {
    const name = entityName(row);
    const key = name.toLocaleLowerCase(locale);
    counts.set(key, (counts.get(key) ?? 0) + 1);
    return { id: row[idKey], name, key };
  });
  return new Map(names.map(({ id, name, key }) => [
    id, !name ? t("common.identifier", { id })
      : counts.get(key) > 1 ? t("ticketForm.optionIdentity", { name, id }) : name,
  ]));
}

export function entityLabel(result, id) {
  if (!(id > 0)) return t("common.missing");
  const name = entityName(result.data?.get(id));
  if (name) return name;
  if (result.phase === "loading") return t("common.loading");
  const error = result.error ?? result.failures?.get(id);
  if (result.phase === "forbidden" || error?.status === 403) return t("entity.restricted", { id });
  if (error && error.status !== 404) return t("entity.loadError", { id });
  return t("entity.unavailable", { id });
}
