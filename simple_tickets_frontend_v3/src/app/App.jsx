import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createReferencesApi } from "../api/resources/references.js";
import { createDirectoryApi } from "../api/resources/directory.js";
import { createEntityReads } from "../api/resources/entityReads.js";
import { createTicketsApi } from "../api/resources/tickets.js";
import { createWorkflowApi } from "../api/resources/workflow.js";
import QueuePage from "../features/tickets/QueuePage.jsx";
import DirectoryActions from "../features/admin/DirectoryActions.jsx";
import DirectoryPage from "../features/admin/DirectoryPage.jsx";
import { canDirectory, DIRECTORIES } from "../features/admin/directoryModel.js";
import { useDirectoryMutations } from "../features/admin/useDirectoryMutations.js";
import AppearanceControls from "../features/appearance/AppearanceControls.jsx";
import { useAppearance } from "../features/appearance/useAppearance.js";
import TicketPage from "../features/tickets/TicketPage.jsx";
import { CloseDraftDialog, NewTicketPage, RelatedPage, WorkTabs } from "../features/tickets/WorkPages.jsx";
import { useNewTicket } from "../features/tickets/useNewTicket.js";
import { useTicketWork } from "../features/tickets/useTicketWork.js";
import { availableActions } from "../features/tickets/workflow/policy.js";
import { allowedFields, canCreateTicket, canPostComment, hasEdits, hasNewDraft, hasWorkflowInput, isDirty } from "../features/tickets/workspaceState.js";
import { errorText, getMessageRevision, subscribeMessages, t } from "../shared/i18n/messages.js";
import { ErrorPanel, RouteLink, Shell, StatePanel } from "./layout.jsx";
import LoginPage from "./LoginPage.jsx";
import { directoryPath, queuePath, readRoute, relatedPath, ticketPath } from "./routes.js";
import { EntityReads } from "./EntityReads.jsx";
import { useRemoteData } from "./useRemoteData.js";

function currentRoute() {
  return readRoute(window.location.pathname, window.location.search);
}

const initialCriteria = { draft: "", search: "", status: "", urgency: "", filtersOpen: false };

function directoryNavigation(permissions) {
  return Object.entries(DIRECTORIES).flatMap(([resource, { labelKey }]) => {
    if (canDirectory(resource, "read", permissions)) return [{ href: directoryPath(resource), labelKey, resource }];
    if (!canDirectory(resource, "create", permissions)) return [];
    return [{ href: directoryPath(resource, "create"), labelKey: `directory.create.${resource}`, resource }];
  });
}

function QueueResource({ api, route, permissions, actorId, ...props }) {
  const hotline = route.queue === "hotline";
  const sourceQueue = hotline ? "open" : route.queue;
  const load = useCallback((signal) => api.list({ queue: sourceQueue, signal }), [api, sourceQueue]);
  const result = useRemoteData(route.queue, load);
  const data = useMemo(() => hotline && result.data
    ? result.data.filter((ticket) => availableActions(ticket, { permissions, actorId }).includes("startRemoteWork"))
    : result.data, [hotline, result.data, permissions, actorId]);
  return <QueuePage route={route} result={{ ...result, data }} {...props} />;
}

function TicketResource({ api, route, work, record, onBackRelated, navigate, ...props }) {
  const { id } = route;
  const load = useCallback((signal) => api.get(id, { signal }), [api, id]);
  const result = useRemoteData(`${id}:${record.revision}`, load);
  const remember = work.remember;
  useEffect(() => {
    if (result.phase === "ready") remember(id, result.data);
  }, [id, result.phase, result.data, remember]);

  if (route.page === "related") {
    if (result.phase === "ready") {
      return <RelatedPage ticket={result.data} route={route}
        permissions={props.permissions} onBack={onBackRelated} navigate={navigate} />;
    }
    const back = <RouteLink href={ticketPath(id)} onFollow={onBackRelated} className="back-link">
      {t("relation.back", { id })}
    </RouteLink>;
    if (result.phase === "error") return <ErrorPanel error={result.error} retry={result.reload} back={back} />;
    return <>{back}<StatePanel title={t("common.loading")} loading /></>;
  }
  return <TicketPage id={id} result={result} work={work} record={record} {...props} />;
}

function Workspace({ session, snapshot, route, navigate, appearance }) {
  const api = useMemo(() => createTicketsApi(session), [session]);
  const referencesApi = useMemo(() => createReferencesApi(session), [session]);
  const directoryApi = useMemo(() => createDirectoryApi(session), [session]);
  const workflowApi = useMemo(() => createWorkflowApi(session), [session]);
  const [criteria, setCriteria] = useState(initialCriteria);
  const [returnFocus, setReturnFocus] = useState(null);
  const [queueRevision, setQueueRevision] = useState(0);
  const [directoryRevision, setDirectoryRevision] = useState(0);
  const queueLocation = useRef(null);
  const relationOrigin = useRef(null);
  const previousRoute = useRef(null);
  const activeWorkspace = useRef(true);
  const viewAvailable = useRef(false);
  const [relationFocus, setRelationFocus] = useState(null);
  const [closingId, setClosingId] = useState(null);
  const [removedTicket, setRemovedTicket] = useState(null);
  const [directoryDrafts, setDirectoryDrafts] = useState({});
  const { permissions, actorId, checkingPermissions } = snapshot;
  const entityReads = useMemo(() => createEntityReads(referencesApi, directoryApi, () => {
    const current = session.getSnapshot();
    return current.phase === "authenticated" && !current.checkingPermissions ? current.permissions : [];
  }), [referencesApi, directoryApi, session, checkingPermissions, directoryRevision]);
  useLayoutEffect(() => () => entityReads.dispose(), [entityReads]);
  useLayoutEffect(() => { entityReads.discardRestricted(); }, [entityReads, permissions]);
  const entityContext = useMemo(() => ({ api: entityReads, permissions }), [entityReads, permissions]);
  const canView = permissions.includes("ticket.view");
  const canHotline = permissions.includes("ticket.at_work_remote");
  const canCreate = canCreateTicket(permissions);
  const onChanged = useCallback(() => setQueueRevision((value) => value + 1), []);
  const work = useTicketWork(api, session, canView, permissions, onChanged, { workflowApi, actorId });
  const creation = useNewTicket(api, session, canCreate, onChanged);
  const onDirectoryChanged = useCallback(() => {
    setDirectoryRevision((value) => value + 1);
    onChanged();
  }, [onChanged]);
  const mutations = useDirectoryMutations(directoryApi, session, onDirectoryChanged);
  const directories = useMemo(() => directoryNavigation(permissions), [permissions]);
  const home = canView ? queuePath() : canCreate ? "/tickets/new" : directories[0]?.href ?? queuePath();
  const roleHome = directories.find(({ resource }) => resource === "adminRoles" || resource === "userRoles")?.href;
  const directoryRoute = route.page === "directory" ? route : route.page === "roleIndex" && roleHome ? readRoute(roleHome) : null;
  useEffect(() => {
    setDirectoryDrafts((previous) => {
      const kept = Object.entries(previous).filter(([, { resource, id, clientId }]) =>
        (!clientId || canDirectory("clients", "read", permissions)) && (id
          ? canDirectory(resource, "read", permissions) && canDirectory(resource, "update", permissions)
          : canDirectory(resource, "create", permissions)));
      return kept.length === Object.keys(previous).length ? previous : Object.fromEntries(kept);
    });
  }, [permissions]);
  if (route.page === "queue" && (route.queue !== "hotline" || canHotline)) queueLocation.current = queuePath(route);
  const queueHref = queueLocation.current ?? queuePath();

  const ticket = route.page === "ticket" || route.page === "related" ? route.id : null;
  const [refreshingPermissions, setRefreshingPermissions] = useState(false);
  const openWork = work.open;
  useLayoutEffect(() => {
    viewAvailable.current = canView;
    if (canView && ticket) openWork(ticket);
    if (!canView) setClosingId(null);
  }, [canView, ticket, openWork]);
  useLayoutEffect(() => {
    activeWorkspace.current = true;
    return () => { activeWorkspace.current = false; };
  }, []);

  useEffect(() => {
    if (!checkingPermissions && (route.page === "login" || (route.page === "queue" && !canView && window.location.pathname === "/"))) {
      if (route.page === "login" || canCreate || directories.length) navigate(home, { replace: true });
    }
  }, [route, navigate, canCreate, canView, directories.length, home, checkingPermissions]);

  const titleKey = directoryRoute?.clientId ? "directory.clientEmployees" : directoryRoute ? DIRECTORIES[directoryRoute.resource].labelKey
    : route.page === "newTicket" ? "work.newTicket" : ticket ? "ticket.title" : "queue.title";
  const title = `${t(titleKey)} · ${t("app.name")}`;
  useEffect(() => { document.title = title; }, [title]);

  useLayoutEffect(() => {
    const previous = previousRoute.current;
    const returned = previous?.page === "related" && route.page === "ticket" && previous.id === ticket;
    if (returned && relationOrigin.current?.id === ticket) setRelationFocus(relationOrigin.current.linkId);
    else setRelationFocus(null);
    if (ticket && canView && !returned) {
      window.scrollTo(0, 0);
      document.getElementById("workspace")?.focus({ preventScroll: true });
    }
    previousRoute.current = route;
  }, [route, ticket, canView]);

  const hasDrafts = Object.values(work.records).some(isDirty) || hasNewDraft(creation.state.values) || Object.keys(directoryDrafts).length > 0;
  useEffect(() => {
    if (!hasDrafts) return;
    const prevent = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", prevent);
    return () => window.removeEventListener("beforeunload", prevent);
  }, [hasDrafts]);

  function updateRoute(patch, options) {
    navigate(queuePath({ ...route, ...patch }), options);
  }

  function openTicket(id, fromQueue = true) {
    openWork(id);
    if (fromQueue) setReturnFocus({ id, scroll: window.scrollY });
    navigate(ticketPath(id), fromQueue ? { state: { i1TicketFromQueue: true } } : undefined);
  }

  function goBack() {
    if (window.history.state?.i1TicketFromQueue) window.history.back();
    else {
      setReturnFocus({ id: null, scroll: 0 });
      navigate(queueHref);
    }
  }

  function openRelation(href, linkId) {
    relationOrigin.current = { id: ticket, linkId };
    navigate(href, { state: { i2RelatedFromTicket: ticket } });
  }

  function goBackRelated() {
    if (window.history.state?.i2RelatedFromTicket === ticket) window.history.back();
    else navigate(ticketPath(ticket));
  }

  function closeTab(id) {
    if (!work.close(id)) return;
    setClosingId(null);
    const index = work.openIds.indexOf(id);
    const next = work.openIds[index + 1] ?? work.openIds[index - 1];
    const current = previousRoute.current;
    if ((current?.page === "ticket" || current?.page === "related") && current.id === id) {
      navigate(next ? ticketPath(next) : queueHref, { replace: true });
      if (!next) setReturnFocus({ id: null, scroll: 0 });
    } else {
      requestAnimationFrame(() => (document.getElementById(`work-tab-${next}`) ?? document.getElementById("workspace"))?.focus());
    }
  }

  function deleteTicket(id) {
    if (!activeWorkspace.current || !viewAvailable.current) return;
    closeTab(id);
    setRemovedTicket(id);
  }

  function requestClose(id) {
    const record = work.record(id);
    if (record.busy) return;
    if (isDirty(record)) setClosingId(id);
    else closeTab(id);
  }

  const closingRecord = closingId && work.record(closingId);
  const closingHasEdits = hasEdits(closingRecord);
  const closingComment = closingRecord?.comment.trim();
  const canSaveClosing = Boolean(closingRecord && (closingHasEdits || closingComment)
    && !hasWorkflowInput(closingRecord.workflowForm)
    && !closingRecord.workflowPending
    && (!closingHasEdits || Object.keys(closingRecord.changes).every((field) => allowedFields(closingRecord.status, permissions).includes(field)))
    && closingRecord.outcome?.status !== "unconfirmed" && closingRecord.outcome?.status !== "conflict"
    && !closingRecord.outcome?.conflicts?.length
    && (!closingComment || canPostComment(closingRecord.status, permissions, closingRecord.closed)));

  async function saveAndClose() {
    const id = closingId;
    if (!canSaveClosing || !id || closingRecord.busy) return;
    const saved = (!closingHasEdits || await work.save(id))
      && (!closingComment || await work.addComment(id, closingComment));
    if (!activeWorkspace.current || !viewAvailable.current) return;
    if (saved) closeTab(id);
    else {
      setClosingId(null);
      navigate(ticketPath(id));
    }
  }

  const onFocusRestored = useCallback(() => setReturnFocus(null), []);
  const linkFocusRestored = useCallback(() => setRelationFocus(null), []);
  let content;

  async function retryPermissions() {
    if (refreshingPermissions) return;
    setRefreshingPermissions(true);
    try {
      await (checkingPermissions ? session.recheckPermissions() : session.reloadPermissions());
    } finally {
      setRefreshingPermissions(false);
    }
  }

  if (checkingPermissions) {
    content = snapshot.error ? <StatePanel title={t("directory.permissionsUnavailable")} description={errorText(snapshot.error)} error page>
      <button type="button" className="btn" disabled={refreshingPermissions} onClick={retryPermissions}>{t("common.retry")}</button>
    </StatePanel> : <StatePanel title={t("directory.recheckingPermissions")} loading />;
  } else if (directoryRoute) {
    const { resource, id, mode, clientId } = directoryRoute;
    const write = mutations.state(resource, id, clientId);
    const key = `${resource}:${id ?? "new"}${clientId ? `:${clientId}` : ""}`;
    const contextClientId = clientId ?? (resource === "clients" ? id : undefined);
    const returnPath = window.history.state?.clientEmployeesReturn;
    const origin = canView && typeof returnPath === "string" ? readRoute(returnPath) : null;
    const returnTo = origin?.page === "related" && origin.type === "client" && origin.relatedId === contextClientId
      ? { href: relatedPath(origin.id, "client", origin.relatedId), ticketId: origin.id } : null;
    const navigateInDirectory = (href, options) => {
      if (href === window.location.pathname + window.location.search && !options?.state) return;
      const next = returnTo ? readRoute(href) : null;
      if (next?.page === "directory" && (next.clientId === contextClientId ||
          (next.resource === "clients" && next.id === contextClientId))) {
        navigate(href, { ...options, state: { ...options?.state, clientEmployeesReturn: returnTo.href } });
      } else navigate(href, options);
    };
    const storeDraft = (draft) => setDirectoryDrafts((previous) => {
      if (draft) return { ...previous, [key]: { ...draft, resource, id, clientId } };
      if (!Object.hasOwn(previous, key)) return previous;
      const next = { ...previous };
      delete next[key];
      return next;
    });
    const save = async (transaction) => {
      const result = await mutations.save(transaction);
      if (result?.status === "success") storeDraft(null);
      return result;
    };
    const canReadDirectory = canDirectory(resource, "read", permissions);
    const check = async () => {
      const result = await mutations.check(resource, id, clientId);
      if (result?.status === "success") storeDraft(null);
      if (previousRoute.current !== route || result?.status !== "success") return;
      if (result.removed) navigateInDirectory(directoryPath(resource, "list", undefined, clientId), {
        replace: true, state: clientId ? { clientEmployeeDeleted: true } : null,
      });
      else if (mode === "edit") navigateInDirectory(directoryPath(resource, "detail", id, clientId), { replace: true });
    };
    const replayCreate = async () => {
      const result = await mutations.replayCreate(resource, clientId);
      if (result?.status === "success") storeDraft(null);
      return result;
    };
    const listFeedback = clientId && mode === "list" && window.history.state?.clientEmployeeDeleted === true
      ? { key: "directory.employeeRemoved" } : null;
    const createdEmployee = Boolean(clientId && mode === "detail" && window.history.state?.clientEmployeeCreated === true);
    content = <DirectoryPage route={directoryRoute} api={directoryApi} permissions={permissions} navigate={navigateInDirectory}
      returnTo={returnTo} listFeedback={listFeedback} createdEmployee={createdEmployee}
      onSave={save} savedDraft={directoryDrafts[key]} onDraftChange={storeDraft} mutating={write.busy} writeFeedback={write.feedback}
      onCheckWrite={canReadDirectory && !(clientId && mode === "create") ? check : undefined}
      onClearConflict={() => mutations.clearConflict(resource, id)}
      onReplayCreate={mode === "create" && write.canReplay ? replayCreate : undefined}
      renderActions={(props) => <DirectoryActions {...props} mutations={mutations} actorId={actorId}
        navigate={navigateInDirectory} />} />;
  } else if (route.page === "roleIndex") {
    content = <StatePanel title={t("error.forbidden")} description={t("directory.noRead")} error page />;
  } else if (route.page === "newTicket" && canCreate) {
    content = <NewTicketPage creation={creation} permissions={permissions}
      canView={canView} openTicket={openTicket} />;
  } else if (route.page === "newTicket") {
    content = <StatePanel title={t("error.forbidden")} description={t("work.writeForbidden")} error page>
      {canView && <RouteLink href={queueHref} navigate={navigate}>{t("ticket.back")}</RouteLink>}
    </StatePanel>;
  } else if (!canView) {
    const failedRecheck = snapshot.error && snapshot.error.status !== 403;
    content = <StatePanel title={t("error.forbidden")}
      description={failedRecheck ? errorText(snapshot.error) : t("error.noTicketsPermission")} error page>
      <button type="button" className="btn" onClick={retryPermissions} aria-disabled={refreshingPermissions} aria-busy={refreshingPermissions}>
        {t(refreshingPermissions ? "common.loading" : "common.retry")}
      </button>
    </StatePanel>;
  } else if (ticket) {
    content = <TicketResource key={ticket} api={api} route={route} work={work} record={work.record(ticket)}
      navigate={navigate} permissions={permissions} actorId={actorId}
      backHref={queueHref} onBack={goBack}
      onBackRelated={goBackRelated} onRelation={openRelation} focusLink={relationFocus}
      onFocusRestored={linkFocusRestored} onDeleted={deleteTicket} />;
  } else if (route.page === "queue" && route.queue === "hotline" && !canHotline) {
    content = <StatePanel title={t("error.forbidden")} description={t("queue.hotlineForbidden")} error page>
      <RouteLink href={queuePath()} navigate={navigate}>{t("ticket.back")}</RouteLink>
    </StatePanel>;
  } else if (route.page === "queue" || route.page === "login") {
    const activeRoute = route.page === "login" ? readRoute("/tickets") : route;
    content = <QueueResource key={`${activeRoute.queue}:${queueRevision}`} api={api} route={activeRoute} criteria={criteria} setCriteria={setCriteria}
      returnFocus={returnFocus} onFocusRestored={onFocusRestored} canHotline={canHotline} permissions={permissions} actorId={actorId}
      navigate={navigate} updateRoute={updateRoute} openTicket={openTicket} />;
  } else {
    content = <StatePanel title={t("error.notFound")} page>
      <RouteLink href={queueHref} navigate={navigate}>{t("ticket.back")}</RouteLink>
    </StatePanel>;
  }

  return <Shell canView={canView && !checkingPermissions} canCreate={canCreate && !checkingPermissions}
    directoryLinks={checkingPermissions ? [] : directories} activeDirectory={directoryRoute?.clientId ? "clients" : directoryRoute?.resource}
    queueHref={queueHref} navigate={navigate}
    appearance={appearance} storageAvailable={snapshot.storageAvailable} onLogout={() => session.logout()}>
    {canView && !checkingPermissions && <WorkTabs ids={work.openIds} activeId={ticket} record={work.record} navigate={navigate} requestClose={requestClose} />}
    {canView && !checkingPermissions && route.page === "queue" && removedTicket && <p role="status">{t("workflow.ticketRemoved", { id: removedTicket })}</p>}
    <EntityReads.Provider value={entityContext}>{content}</EntityReads.Provider>
    {canView && !checkingPermissions && closingId && <CloseDraftDialog id={closingId} busy={closingRecord.busy} canSave={canSaveClosing}
      pendingWorkflow={closingRecord.workflowPending?.action}
      onSaveClose={saveAndClose} onDiscard={() => closeTab(closingId)} onContinue={() => setClosingId(null)} />}
  </Shell>;
}

export default function App({ session }) {
  const snapshot = useSyncExternalStore(session.subscribe, session.getSnapshot);
  useSyncExternalStore(subscribeMessages, getMessageRevision);
  const appearanceSettings = useAppearance();
  const appearance = <AppearanceControls {...appearanceSettings} />;
  const [booting, setBooting] = useState(true);
  const [route, setRoute] = useState(currentRoute);
  const idleTitle = t("app.name");
  useEffect(() => {
    if (booting || snapshot.phase === "restoring" || snapshot.phase === "error") document.title = idleTitle;
  }, [booting, snapshot.phase, idleTitle]);

  useEffect(() => {
    let active = true;
    session.restore().finally(() => { if (active) setBooting(false); });
    return () => { active = false; };
  }, [session]);

  useEffect(() => {
    const onPop = () => setRoute(currentRoute());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const navigate = useCallback((href, { replace = false, state = null } = {}) => {
    if (href === window.location.pathname + window.location.search && !state) return;
    if (replace) window.history.replaceState(state, "", href);
    else window.history.pushState(state, "", href);
    setRoute(currentRoute());
  }, []);

  if (booting || snapshot.phase === "restoring") {
    return <main className="login-page"><StatePanel title={t("session.restoring")} loading /></main>;
  }
  if (snapshot.phase === "error") {
    return (
      <main className="login-page">
        <StatePanel title={t("error.title")} description={errorText(snapshot.error)} error page>
          <button type="button" className="btn btn-primary" onClick={() => session.restore()}>{t("common.retry")}</button>
          <button type="button" className="btn" onClick={() => session.logout()}>{t("session.logout")}</button>
        </StatePanel>
      </main>
    );
  }
  if (snapshot.phase !== "authenticated") return <LoginPage snapshot={snapshot} session={session} appearance={appearance} />;
  return <Workspace key={snapshot.actorId ?? "admin"} session={session} snapshot={snapshot} route={route} navigate={navigate}
    appearance={appearance} />;
}
