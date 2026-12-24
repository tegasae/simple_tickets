import { canDirectory, DIRECTORIES } from '../features/admin/directoryModel.js';
import { canCreateTicket } from '../features/tickets/workspaceState.js';
import { directoryPath, queueOptions, queuePath, readRoute } from './routes.js';

export function directoryNavigation(permissions = []) {
  return Object.entries(DIRECTORIES).flatMap(([resource, { labelKey }]) => {
    if (canDirectory(resource, 'read', permissions)) return [{ href: directoryPath(resource), labelKey, resource }];
    return canDirectory(resource, 'create', permissions)
      ? [{ href: directoryPath(resource, 'create'), labelKey: `directory.create.${resource}`, resource }] : [];
  });
}

export function navigationHome(permissions = []) {
  return permissions.includes('ticket.view') ? queuePath()
    : canCreateTicket(permissions) ? '/tickets/new' : directoryNavigation(permissions)[0]?.href ?? queuePath();
}

export function buildNavigation({ permissions = [], checkingPermissions = false, route, queueHref = queuePath() }) {
  if (checkingPermissions) return [];
  const directories = directoryNavigation(permissions);
  const ticketsActive = ['queue', 'ticket', 'related', 'newTicket'].includes(route?.page);
  const remembered = readRoute(...queueHref.split('?').map((part, index) => index ? `?${part}` : part));
  const ticketItems = permissions.includes('ticket.view')
    ? queueOptions.filter((queue) => queue !== 'hotline' || permissions.includes('ticket.at_work_remote')).map((queue) => ({
      id: queue, icon: queue, href: queuePath({ ...remembered, queue, number: queue === remembered.queue ? remembered.number : 1 }),
      labelKey: `queue.${queue}`, current: ticketsActive && route?.page !== 'newTicket' && queue === (route?.page === 'queue' ? route.queue : remembered.queue),
    }))
    : canCreateTicket(permissions) ? [{ id: 'newTicket', icon: 'create', href: '/tickets/new', labelKey: 'work.newTicket', current: route?.page === 'newTicket' }] : [];
  const groups = [
    { id: 'tickets', items: ticketItems, active: ticketsActive },
    { id: 'clients', resources: ['clients', 'users'] },
    { id: 'employees', resources: ['departments', 'admins'] },
    { id: 'settings', resources: ['adminRoles', 'userRoles'] },
  ];
  return groups.map((group) => ({
    ...group, labelKey: `navigation.${group.id}`,
    active: group.active ?? (route?.page === 'roleIndex' ? group.id === 'settings'
      : route?.page === 'directory' && group.resources.includes(route.resource)),
    items: group.items ?? group.resources.flatMap((resource) => {
      const link = directories.find((entry) => entry.resource === resource);
      return link ? [{ ...link, id: resource, icon: resource, current: route?.page === 'directory' && route.resource === resource }] : [];
    }),
  })).filter((group) => group.items.length);
}

export function navigationPreferenceKey(actorId) {
  return Number.isSafeInteger(actorId) && actorId > 0 ? `simple-tickets.v3.sidebar.${actorId}` : null;
}
export function readSidebarCollapsed(actorId, storage) {
  const key = navigationPreferenceKey(actorId);
  if (!key) return false;
  try { return storage?.getItem(key) === 'true'; } catch { return false; }
}
export function saveSidebarCollapsed(actorId, collapsed, storage) {
  const key = navigationPreferenceKey(actorId);
  if (!key || typeof collapsed !== 'boolean') return;
  try { storage?.setItem(key, String(collapsed)); } catch { /* Preference remains in memory. */ }
}
