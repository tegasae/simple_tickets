import { ApiError } from "../transport.js";
import { entityIds } from "../../shared/entityNames.js";

const READ_PERMISSIONS = {
  clients: "client.view", users: "user.view", admins: "admin.view",
  departments: "department.view", adminRoles: "role.assign", userRoles: "role_user.assign",
};
const CACHE_MS = 120000;
const CACHE_SIZE = 128;
const DETAIL_LIMIT = 3;

export function createEntityReads(references, directory, getPermissions) {
  const cache = new Map();
  const controller = new AbortController();
  const allowed = (resource) => getPermissions().includes(READ_PERMISSIONS[resource]);
  const listKey = (resource, clientId) => `list:${resource}:${clientId}`;

  function cached(key) {
    const entry = cache.get(key);
    if (!entry || entry.expiresAt < Date.now()) return null;
    return entry.promise;
  }

  function read(resource, key, load) {
    const existing = cached(key);
    if (existing) return existing;
    cache.delete(key);
    const entry = { resource, expiresAt: Infinity };
    entry.promise = Promise.resolve().then(() => {
      controller.signal.throwIfAborted();
      if (!allowed(resource)) throw new ApiError(403);
      return load({ signal: controller.signal });
    }).then((value) => {
      controller.signal.throwIfAborted();
      if (!allowed(resource)) throw new ApiError(403);
      entry.expiresAt = Date.now() + CACHE_MS;
      return value;
    }).catch((error) => {
      if (error?.status === 403) {
        for (const [storedKey, stored] of cache) {
          if (stored.resource === resource) cache.delete(storedKey);
        }
      }
      if (cache.get(key) === entry) cache.delete(key);
      throw error;
    });
    if (cache.size >= CACHE_SIZE) cache.delete(cache.keys().next().value);
    cache.set(key, entry);
    return entry.promise;
  }

  async function list(resource, clientId = 0) {
    if (!allowed(resource)) throw new ApiError(403);
    return read(resource, listKey(resource, clientId), async (options) => {
      const rows = resource === "users" && clientId
        ? await references.users(clientId, options)
        : await directory.list(resource, options);
      return new Map(rows.map((row) => [row[entityIds[resource]], row]));
    });
  }

  async function detail(resource, id, clientId) {
    if (!allowed(resource)) throw new ApiError(403);
    const scope = resource === "users" ? clientId || undefined : undefined;
    return read(resource, `detail:${resource}:${id}:${scope}`, (options) =>
      directory.get(resource, id, { ...options, clientId: scope }));
  }

  async function names(resource, ids, { clientId = 0 } = {}) {
    if (!allowed(resource)) throw new ApiError(403);
    const selected = [...new Set(ids.filter((id) => Number.isSafeInteger(id) && id > 0))];
    if (!selected.length) return { records: new Map() };
    const existing = cached(listKey(resource, clientId));
    if (existing || selected.length > DETAIL_LIMIT) {
      return { records: await (existing ?? list(resource, clientId)) };
    }
    const responses = await Promise.allSettled(selected.map((id) => detail(resource, id, clientId)));
    const records = new Map();
    const failures = new Map();
    responses.forEach((response, index) => {
      if (response.status === "fulfilled") records.set(selected[index], response.value);
      else failures.set(selected[index], response.reason);
    });
    return { records, failures };
  }

  function discardRestricted() {
    for (const [key, entry] of cache) {
      if (!allowed(entry.resource)) cache.delete(key);
    }
  }

  return { allowed, detail, list, names, discardRestricted, dispose: () => controller.abort() };
}
