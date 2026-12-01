import { createContext, useCallback, useContext, useMemo } from "react";
import { useRemoteData } from "./useRemoteData.js";

export const EntityReads = createContext(null);

function useEntityRead(resource, target, enabled, request) {
  const { api } = useContext(EntityReads);
  const allowed = Boolean(api?.allowed(resource));
  const key = useMemo(() => ({ api, resource, target, enabled, allowed }), [api, resource, target, enabled, allowed]);
  const load = useCallback(() => allowed && enabled
    ? request(api, resource, target) : Promise.resolve(null), [api, resource, target, allowed, enabled, request]);
  const result = useRemoteData(key, load);
  if (!enabled) return { phase: "idle" };
  if (!allowed) return { phase: "forbidden" };
  return result;
}

const readList = (api, resource, clientId) => api.list(resource, clientId);
const readNames = (api, resource, { ids, clientId }) => api.names(resource, ids, { clientId });

export function useEntityCatalog(resource, enabled = true, clientId = 0) {
  return useEntityRead(resource, clientId, enabled, readList);
}

export function useEntityNames(resource, ids, { clientId = 0 } = {}) {
  const target = useMemo(() => ({ ids, clientId }), [ids, clientId]);
  const result = useEntityRead(resource, target, ids.some((id) => id > 0), readNames);
  return { ...result, data: result.data?.records, failures: result.data?.failures };
}
