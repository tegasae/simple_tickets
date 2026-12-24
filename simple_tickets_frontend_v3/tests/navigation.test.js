import assert from 'node:assert/strict';
import test from 'node:test';
import { buildNavigation, directoryNavigation, navigationHome, navigationPreferenceKey, readSidebarCollapsed, saveSidebarCollapsed } from '../src/app/navigation.js';
import { readRoute } from '../src/app/routes.js';

const nav = (permissions, path = '/tickets', extra = {}) => buildNavigation({ permissions, route: readRoute(path), ...extra });

test('navigation denies all links while permissions are being checked and hides empty groups', () => {
  assert.deepEqual(nav([]), []);
  assert.deepEqual(nav(['ticket.view', 'admin.view', 'role.assign'], '/tickets', { checkingPermissions: true }), []);
  assert.deepEqual(nav(['admin.view']).map((group) => group.id), ['employees']);
  assert.deepEqual(nav(['role_user.assign']).map((group) => group.id), ['settings']);
});

test('four navigation groups preserve every existing directory and separate client users from internal employees', () => {
  const groups = nav(['ticket.view', 'client.view', 'user.view', 'admin.view', 'department.view', 'role.assign', 'role_user.assign']);
  assert.deepEqual(groups.map(({ id }) => id), ['tickets', 'clients', 'employees', 'settings']);
  assert.deepEqual(groups.slice(1).map(({ items }) => items.map(({ href }) => href)), [
    ['/clients', '/users'], ['/departments', '/admins'], ['/roles/admin', '/roles/user'],
  ]);
});

test('create-only links and initial route go directly to authorized forms, with read preferred when both rights exist', () => {
  for (const permission of ['client.create', 'client.operation', 'client.decision']) {
    assert.equal(navigationHome([permission]), '/clients/new');
    assert.equal(directoryNavigation([permission])[0].href, '/clients/new');
  }
  for (const [permission, path] of [['user.operation', '/users/new'], ['admin.operation', '/admins/new'], ['department.operation', '/departments/new']]) {
    assert.equal(navigationHome([permission]), path);
    assert.equal(nav([permission])[0].items[0].href, path);
  }
  assert.equal(navigationHome(['ticket.created', 'client.view']), '/tickets/new');
  assert.equal(nav(['ticket.created', 'client.view'])[0].items[0].href, '/tickets/new');
  assert.equal(directoryNavigation(['client.create', 'client.view'])[0].href, '/clients');
  assert.equal(navigationHome(['ticket.view', 'ticket.created', 'client.view']), '/tickets?queue=open&sort=created-desc&page=1');
});

test('existing queue links preserve sort and size and keep the remembered page only in the same queue', () => {
  const queueHref = '/tickets?queue=closed&sort=id-asc&page=3&size=50';
  const items = nav(['ticket.view'], '/tickets', { queueHref })[0].items;
  assert.deepEqual(items.map(({ id }) => id), ['open', 'all', 'closed']);
  assert.equal(items[2].href, queueHref);
  assert.equal(items[0].href, '/tickets?queue=open&sort=id-asc&page=1&size=50');
  assert.deepEqual(nav(['ticket.view', 'ticket.at_work_remote'])[0].items.map(({ id }) => id), ['open', 'all', 'closed', 'hotline']);
  assert.deepEqual(nav(['ticket.at_work_remote']), []);
  assert.equal(nav(['ticket.view', 'ticket.created'])[0].items.some(({ href }) => href === '/tickets/new'), false);
});

test('nested directory, role and ticket routes identify their group without changing direct URLs', () => {
  const permissions = ['ticket.view', 'client.view', 'user.view', 'admin.view', 'department.view', 'role.assign'];
  for (const [path, groupId, itemId] of [
    ['/clients/11/employees/new', 'clients', 'users'], ['/users/4/edit', 'clients', 'users'],
    ['/admins/3', 'employees', 'admins'], ['/roles/admin/new', 'settings', 'adminRoles'],
    ['/tickets/9/client/11', 'tickets', 'open'],
  ]) {
    const groups = nav(permissions, path);
    assert.deepEqual(groups.filter(({ active }) => active).map(({ id }) => id), [groupId]);
    assert.equal(groups.find(({ id }) => id === groupId).items.find(({ id }) => id === itemId).current, true);
  }
  assert.equal(nav(permissions, '/roles').find(({ id }) => id === 'settings').active, true);
});

test('sidebar persists only a boolean UI preference for an identified actor and handles denied storage', () => {
  const values = new Map();
  const storage = { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value) };
  saveSidebarCollapsed(4, true, storage);
  assert.equal(readSidebarCollapsed(4, storage), true);
  assert.equal(readSidebarCollapsed(5, storage), false);
  saveSidebarCollapsed(5, false, storage);
  assert.deepEqual([...values], [['simple-tickets.v3.sidebar.4', 'true'], ['simple-tickets.v3.sidebar.5', 'false']]);
  for (const actor of [null, undefined, 0, -1, '4', NaN, Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    assert.equal(navigationPreferenceKey(actor), null);
    saveSidebarCollapsed(actor, true, storage);
    assert.equal(readSidebarCollapsed(actor, storage), false);
  }
  values.set(navigationPreferenceKey(4), '{"collapsed":true}');
  assert.equal(readSidebarCollapsed(4, storage), false);
  const denied = { getItem() { throw Error('denied'); }, setItem() { throw Error('denied'); } };
  assert.equal(readSidebarCollapsed(4, denied), false);
  assert.doesNotThrow(() => saveSidebarCollapsed(4, true, denied));
  assert.doesNotThrow(() => saveSidebarCollapsed(4, true, null));
});
