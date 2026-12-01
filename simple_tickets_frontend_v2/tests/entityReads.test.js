import assert from "node:assert/strict";
import test from "node:test";
import { createEntityReads } from "../src/api/resources/entityReads.js";
import { ApiError } from "../src/api/transport.js";
import { entityLabel, entityName, entityOptionLabels } from "../src/shared/entityNames.js";

test("repeated names share a pending detail and a loaded catalog takes priority", async () => {
  const calls = [];
  const directory = {
    async get(resource, id) {
      calls.push(["detail", resource, id]);
      return { client_id: id, name: "Первое название" };
    },
    async list(resource) {
      calls.push(["list", resource]);
      return [{ client_id: 1, name: "Новое название" }];
    },
  };
  const reads = createEntityReads({}, directory, () => ["client.view"]);
  const [one, many] = await Promise.all([
    reads.names("clients", [1]),
    reads.names("clients", Array(5000).fill(1)),
  ]);
  assert.deepEqual(calls, [["detail", "clients", 1]]);
  assert.equal(entityLabel({ data: one.records }, 1), "Первое название");
  assert.equal(many.records.get(1), one.records.get(1));

  await reads.list("clients");
  assert.equal((await reads.names("clients", [1])).records.get(1).name, "Новое название");
  assert.deepEqual(calls, [["detail", "clients", 1], ["list", "clients"]]);
});

test("larger selections use one catalog and do not look up inaccessible names", async () => {
  const calls = [];
  const references = {
    async users(clientId) {
      calls.push(clientId);
      return [{ employee_id: 2, client_id: clientId, first_name: "Контакт" }];
    },
  };
  const reads = createEntityReads(references, {}, () => ["user.view"]);
  const names = await reads.names("users", [2, 3, 4, 5, 2], { clientId: 8 });
  await assert.rejects(reads.names("admins", [2]), { status: 403 });
  await assert.rejects(reads.list("clients"), { status: 403 });
  assert.equal(entityName(names.records.get(2)), "Контакт");
  assert.equal(names.records.has(3), false);
  assert.deepEqual(calls, [8]);
});

test("failed reads can be retried and withdrawn readers stop sending requests", async () => {
  let calls = 0;
  const directory = {
    async get() {
      calls += 1;
      if (calls === 1) throw new ApiError(503);
      return { department_id: 1, name: "Отдел" };
    },
  };
  const reads = createEntityReads({}, directory, () => ["department.view"]);
  const previous = await reads.names("departments", [1]);
  assert.equal(previous.failures.get(1).status, 503);
  assert.equal((await reads.names("departments", [1])).records.get(1).name, "Отдел");
  const retiring = reads.detail("departments", 2);
  reads.dispose();
  await assert.rejects(retiring, { name: "AbortError" });
  assert.equal(calls, 2);
});

test("withdrawal drops previously read names without restarting unrelated requests", async () => {
  let permissions = ["client.view", "admin.view"];
  let adminReads = 0;
  let clientReads = 0;
  let completeAdmin;
  const pendingAdmin = new Promise((resolve) => { completeAdmin = resolve; });
  const directory = {
    async get(resource, id) {
      if (resource === "admins") {
        adminReads += 1;
        return pendingAdmin;
      }
      clientReads += 1;
      return { client_id: id, name: `Клиент ${clientReads}` };
    },
  };
  const reads = createEntityReads({}, directory, () => permissions);
  assert.equal((await reads.names("clients", [1])).records.get(1).name, "Клиент 1");
  const previousAdmin = reads.detail("admins", 8);
  permissions = ["admin.view"];
  reads.discardRestricted();
  await assert.rejects(reads.detail("clients", 1), { status: 403 });
  const nextAdmin = reads.detail("admins", 8);
  completeAdmin({ employee_id: 8, first_name: "Исполнитель" });
  assert.equal(await nextAdmin, await previousAdmin);
  assert.equal(adminReads, 1);
  permissions = ["admin.view", "client.view"];
  assert.equal((await reads.names("clients", [1])).records.get(1).name, "Клиент 2");
});

test("technical numbers distinguish duplicate options and serve as unavailable fallback", () => {
  const rows = [
    { employee_id: 1, first_name: "Имя ", last_name: "Фамилия" },
    { employee_id: 2, first_name: "Имя", last_name: "Фамилия" },
    { employee_id: 3, first_name: "Диспетчер", last_name: "" },
  ];
  const labels = entityOptionLabels(rows, "employee_id");
  assert.match(labels.get(1), /^Имя Фамилия.*1\)?$/);
  assert.match(labels.get(2), /^Имя Фамилия.*2\)?$/);
  assert.equal(labels.get(3), "Диспетчер");
  assert.match(entityLabel({ phase: "forbidden" }, 4), /№ 4.*нет доступа/);
  assert.match(entityLabel({ phase: "ready", data: new Map() }, 4), /№ 4.*недоступны/);
});
