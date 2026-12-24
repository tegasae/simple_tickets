import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { readSidebarCollapsed, saveSidebarCollapsed } from "./navigation.js";
import { errorText, t } from "../shared/i18n/messages.js";

export function RouteLink({ href, navigate, onFollow, children, ...props }) {
  function follow(event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    if (onFollow) onFollow();
    else navigate(href);
  }
  return <a href={href} onClick={follow} {...props}>{children}</a>;
}

export function Brand({ subtitle = "app.workspace" }) {
  return (
    <div className="brand">
      <span className="brand-mark" aria-hidden="true">{t("app.mark")}</span>
      <div><strong>{t("app.name")}</strong><span>{t(subtitle)}</span></div>
    </div>
  );
}

function localPreferences() {
  try { return window.localStorage; } catch { return null; }
}

const iconPaths = {
  open: "M4 4h16v16H4z M4 10h5l2 3h2l2-3h5", all: "M5 3h14v18H5z M8 7h8 M8 11h8 M8 15h8",
  closed: "M4 4h16v16H4z M8 12l3 3 5-6", hotline: "M13 2L5 14h6l-1 8 9-13h-7z",
  clients: "M3 21V7h11v14 M14 11h7v10 M6 10h2 M10 10h1 M6 14h2 M10 14h1 M7 21v-4h4v4",
  users: "M4 21v-3a5 5 0 0110 0v3 M9 3a4 4 0 100 8 4 4 0 000-8 M17 4a4 4 0 010 8 M17 15a5 5 0 014 5",
  admins: "M4 21v-3a8 8 0 0116 0v3 M12 2a5 5 0 100 10 5 5 0 000-10 M9 15l3 5 3-5",
  departments: "M8 2h8v6H8z M2 16h8v6H2z M14 16h8v6h-8z M12 8v4 M6 16v-4h12v4",
  adminRoles: "M12 2l8 4v6c0 5-8 10-8 10S4 17 4 12V6z M8 12l3 3 5-6",
  userRoles: "M12 2l8 4v6c0 5-8 10-8 10S4 17 4 12V6z M9 9h6 M9 13h6", create: "M12 4v16 M4 12h16",
};
function NavigationIcon({ name }) {
  return <svg className="nav-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"
    fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <path d={iconPaths[name] ?? iconPaths.all} />
  </svg>;
}
function NavigationItem({ item, navigate, onFollow, tooltips }) {
  const [dismissed, setDismissed] = useState(false);
  const [position, setPosition] = useState({});
  const link = useRef(null);
  function positionTooltip(event) {
    link.current = event.currentTarget;
    const rect = link.current.getBoundingClientRect();
    setPosition({ left: `${rect.right + 8}px`, top: `${Math.max(8, Math.min(rect.top, window.innerHeight - 80))}px` });
  }
  useEffect(() => {
    if (!tooltips) return;
    const update = () => {
      if (!link.current) return;
      const rect = link.current.getBoundingClientRect();
      setPosition({ left: `${rect.right + 8}px`, top: `${Math.max(8, Math.min(rect.top, window.innerHeight - 80))}px` });
    };
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => { window.removeEventListener("scroll", update, true); window.removeEventListener("resize", update); };
  }, [tooltips]);
  return <RouteLink href={item.href} navigate={navigate} onFollow={onFollow ? () => onFollow(item.href) : undefined}
    className="nav-item" aria-current={item.current ? "page" : undefined} onMouseEnter={positionTooltip} onFocus={positionTooltip}
    onKeyDown={(event) => { if (tooltips && event.key === "Escape") { setDismissed(true); event.stopPropagation(); } }}
    onBlur={() => setDismissed(false)} onMouseLeave={() => setDismissed(false)}>
    <NavigationIcon name={item.icon} /><span className="nav-label">{t(item.labelKey)}</span>
    {tooltips && <span className="nav-tooltip" style={position} aria-hidden="true" hidden={dismissed}>{t(item.labelKey)}</span>}
  </RouteLink>;
}
function NavigationGroups({ groups, navigate, onFollow, tooltips = false, prefix }) {
  return <nav aria-label={t("app.navigation")}>
    {groups.map((group) => <section key={group.id} className="nav-group" data-active={group.active || undefined} aria-current={group.active ? "true" : undefined}
      aria-labelledby={`${prefix}-${group.id}`}>
      <h2 id={`${prefix}-${group.id}`} className="nav-group-title">{t(group.labelKey)}</h2>
      {group.items.map((item) => <NavigationItem key={item.id} item={item} navigate={navigate} onFollow={onFollow} tooltips={tooltips} />)}
    </section>)}
  </nav>;
}

export function CreateAction({ href, navigate, labelKey }) {
  return <RouteLink className="btn btn-primary create-action" href={href} navigate={navigate} aria-label={t(labelKey)}>
    {t("navigation.create")} <span aria-hidden="true">+</span>
  </RouteLink>;
}

export function Shell({ navigationGroups, actorId, navigate, appearance, storageAvailable, onLogout, children }) {
  const [collapsed, setCollapsed] = useState(() => readSidebarCollapsed(actorId, localPreferences()));
  const [drawerOpen, setDrawerOpen] = useState(false);
  const header = useRef(null);
  const dialog = useRef(null);
  const mobileToggle = useRef(null);
  const main = useRef(null);
  const restoreFocus = useRef(true);
  const id = useId();
  useLayoutEffect(() => {
    const updateHeight = () => document.documentElement.style.setProperty("--shell-header-height", `${header.current.getBoundingClientRect().height}px`);
    updateHeight();
    const observer = new ResizeObserver(updateHeight);
    observer.observe(header.current);
    return () => { observer.disconnect(); document.documentElement.style.removeProperty("--shell-header-height"); };
  }, []);
  useLayoutEffect(() => {
    if (drawerOpen && !dialog.current.open) dialog.current.showModal();
    if (!drawerOpen && dialog.current.open) dialog.current.close();
  }, [drawerOpen]);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 56rem)");
    const changed = () => { if (!media.matches) setDrawerOpen(false); };
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);
  function toggleCollapsed() {
    const next = !collapsed;
    setCollapsed(next);
    saveSidebarCollapsed(actorId, next, localPreferences());
  }
  function followFromDrawer(href) {
    restoreFocus.current = false;
    setDrawerOpen(false);
    navigate(href);
    requestAnimationFrame(() => {
      const heading = main.current?.querySelector("h1[tabindex]");
      (heading ?? main.current)?.focus();
    });
  }
  function cycleDrawerFocus(event) {
    if (event.key !== "Tab") return;
    const controls = [...event.currentTarget.querySelectorAll('button:not(:disabled), a[href]')]
      .filter((element) => element.getClientRects().length > 0);
    const first = controls[0];
    const last = controls.at(-1);
    if (!first) return;
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }
  function restoreDrawerFocus() {
    setDrawerOpen(false);
    if (!restoreFocus.current) return;
    const opener = mobileToggle.current;
    (opener?.getClientRects().length ? opener : main.current)?.focus();
  }
  return (
    <>
      <a className="skip-link" href="#workspace" onClick={() => main.current?.focus()}>{t("app.skip")}</a>
      <header className="top-bar" ref={header}>
        <div className="top-inner">
          {navigationGroups.length > 0 && <button ref={mobileToggle} className="btn navigation-toggle mobile-navigation-toggle" type="button"
            aria-label={t("navigation.open")} aria-haspopup="dialog" aria-controls={`${id}-drawer`} aria-expanded={drawerOpen}
            onClick={() => { restoreFocus.current = true; setDrawerOpen(true); }}><span aria-hidden="true">☰</span></button>}
          <Brand />
          {appearance}
          <button className="btn logout" type="button" onClick={onLogout}>{t("session.logout")}</button>
        </div>
      </header>
      <div className="app-frame" data-collapsed={collapsed} data-navigation={navigationGroups.length > 0}>
        {navigationGroups.length > 0 && <aside className="sidebar" id={`${id}-sidebar`}>
          <button className="btn navigation-toggle desktop-navigation-toggle" type="button" onClick={toggleCollapsed}
            aria-label={t(collapsed ? "navigation.expand" : "navigation.collapse")} aria-expanded={!collapsed} aria-controls={`${id}-navigation`}>
            <span aria-hidden="true">{collapsed ? "»" : "«"}</span>
          </button>
          <div id={`${id}-navigation`}><NavigationGroups groups={navigationGroups} navigate={navigate} tooltips prefix={`${id}-desktop`} /></div>
        </aside>}
        <main ref={main} className="workspace" id="workspace" tabIndex={-1}>
          {!storageAvailable && <p className="storage-notice" role="status">{t("session.storageUnavailable")}</p>}
          {children}
        </main>
      </div>
      <dialog ref={dialog} id={`${id}-drawer`} className="navigation-dialog" aria-labelledby={`${id}-title`} onKeyDown={cycleDrawerFocus}
        onCancel={(event) => { event.preventDefault(); restoreFocus.current = true; setDrawerOpen(false); }}
        onClose={restoreDrawerFocus}>
        <div className="navigation-dialog-head"><h2 id={`${id}-title`}>{t("app.navigation")}</h2>
          <button className="btn" type="button" autoFocus onClick={() => { restoreFocus.current = true; setDrawerOpen(false); }}>{t("navigation.close")}</button></div>
        <NavigationGroups groups={navigationGroups} navigate={navigate} onFollow={followFromDrawer} prefix={`${id}-mobile`} />
      </dialog>
    </>
  );
}

export function StatePanel({ title, description, children, loading = false, error = false, page = false }) {
  const focusTarget = useRef(null);
  useEffect(() => {
    const active = document.activeElement;
    if (page && (active === document.body || active?.id === "workspace")) focusTarget.current?.focus();
  }, [page]);
  const Tag = loading ? "p" : page ? "h1" : "h2";
  return (
    <section className="state-panel">
      <div role={loading ? "status" : error ? "alert" : undefined}>
        <Tag ref={focusTarget} tabIndex={page ? -1 : undefined}>{title}</Tag>
        {description && <p>{description}</p>}
      </div>
      {children && <div className="state-actions">{children}</div>}
    </section>
  );
}

export function ConfirmationDialog({ title, description, confirmLabel, onConfirm, onCancel, busy = false }) {
  const id = useId();
  const dialog = useRef(null);
  const cancelButton = useRef(null);
  useLayoutEffect(() => {
    const element = dialog.current;
    element.showModal();
    cancelButton.current?.focus();
    return () => { if (element.open) element.close(); };
  }, []);

  function cycleFocus(event) {
    if (event.key !== "Tab") return;
    const [first, last] = event.currentTarget.querySelectorAll("button");
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <dialog className="draft-dialog confirmation-dialog" ref={dialog}
      aria-labelledby={`${id}-title`} aria-describedby={description ? `${id}-summary` : undefined}
      onKeyDown={cycleFocus} onCancel={(event) => { event.preventDefault(); if (!busy) onCancel(); }}>
      <h2 id={`${id}-title`}>{title}</h2>
      {description && <p id={`${id}-summary`}>{description}</p>}
      <div className="work-actions">
        <button className="btn" type="button" ref={cancelButton} aria-disabled={busy}
          onClick={() => { if (!busy) onCancel(); }}>{t("common.cancel")}</button>
        <button className="btn btn-primary" type="button" aria-disabled={busy}
          onClick={() => { if (!busy) onConfirm(); }}>{confirmLabel}</button>
      </div>
    </dialog>
  );
}

export function ErrorPanel({ error, retry, back }) {
  if (error?.status === 403) {
    return (
      <StatePanel title={t("error.forbidden")} description={t("error.noTicketsPermission")} error page={Boolean(back)}>
        <button type="button" className="btn" onClick={retry}>{t("common.retry")}</button>
        {back}
      </StatePanel>
    );
  }
  if (error?.status === 404 && back) {
    return <StatePanel title={t("error.notFound")} description={t("error.ticketMissing")} error page>{back}</StatePanel>;
  }
  return (
    <StatePanel title={t("error.title")} description={errorText(error)} error page={Boolean(back)}>
      <button type="button" className="btn" onClick={retry}>{t("common.retry")}</button>
      {back}
    </StatePanel>
  );
}
