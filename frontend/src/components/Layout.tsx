import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Stats } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useAsync } from "../hooks/useAsync";
import { ChangePasswordDialog } from "./AccountDialog";
import { BrandMark, Icon, type IconName } from "./icons";

export function Wordmark() {
  return (
    <span className="brand-name">
      doc<span>flow</span>
    </span>
  );
}

interface NavItem {
  to: string;
  label: string;
  icon: IconName;
  end?: boolean;
  count?: number;
  hot?: boolean;
}

function initials(name: string, email: string) {
  const src = name.trim() || email.split("@")[0] || "?";
  const parts = src.split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

export function Layout() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [drawer, setDrawer] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  // Navigation counts: refreshed on every route change so they follow the reviewer's own decisions.
  const stats = useAsync<Stats>(() => api.stats(), [location.pathname]);
  const s = stats.data;
  const issueCount = s ? s.open_anomalies_by_level.high + s.open_duplicates : undefined;

  useEffect(() => setDrawer(false), [location.pathname, location.search]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      const typing = t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable;
      if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        searchRef.current?.focus();
      }
      if (e.key === "Escape") setDrawer(false);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const work: NavItem[] = [
    { to: "/", label: "Overview", icon: "overview", end: true },
    { to: "/review", label: "Review queue", icon: "review", count: s?.needs_review, hot: (s?.needs_review ?? 0) > 0 },
    // Only actionable work gets a count; a running total in the navigation is noise.
    { to: "/documents", label: "Documents", icon: "documents" },
    { to: "/issues", label: "Anomalies & duplicates", icon: "issues", count: issueCount, hot: (issueCount ?? 0) > 0 },
  ];
  const admin: NavItem[] = user?.role === "admin" ? [{ to: "/users", label: "Users", icon: "users" }] : [];

  function search(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const q = String(new FormData(e.currentTarget).get("q") ?? "").trim();
    navigate(q ? `/documents?q=${encodeURIComponent(q)}` : "/documents");
  }

  const isWorkspace = /^\/documents\/[^/]+$/.test(location.pathname);

  return (
    <div className="app">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <aside className={`sidebar ${drawer ? "open" : ""}`} aria-label="Primary">
        <Link to="/" className="brand" aria-label="docflow, overview">
          <BrandMark />
          <Wordmark />
        </Link>
        <NavGroup label="Work" items={work} />
        {admin.length > 0 && <NavGroup label="Administration" items={admin} />}
        <div className="sidebar-foot">
          <span className="avatar" aria-hidden="true">
            {user ? initials(user.full_name, user.email) : "?"}
          </span>
          <div className="who">
            <div className="who-name" title={user?.email}>
              {user?.full_name || user?.email}
            </div>
            <div className="who-role">{user?.role}</div>
          </div>
          <button className="icon-btn" onClick={() => setPasswordOpen(true)} aria-label="Change password" title="Change password" style={{ marginLeft: "auto" }}>
            <Icon name="key" />
          </button>
          <button className="icon-btn" onClick={logout} aria-label="Sign out" title="Sign out">
            <Icon name="logout" />
          </button>
        </div>
      </aside>
      <ChangePasswordDialog open={passwordOpen} onClose={() => setPasswordOpen(false)} />
      {drawer && <div className="scrim" onClick={() => setDrawer(false)} aria-hidden="true" />}

      <div className="workspace">
        <header className="topbar">
          <button className="icon-btn menu-btn" aria-label="Open navigation" aria-expanded={drawer} onClick={() => setDrawer(true)}>
            <Icon name="menu" />
          </button>
          <form className="search" role="search" onSubmit={search}>
            <Icon name="search" size={16} />
            <input
              ref={searchRef}
              key={location.search}
              name="q"
              type="search"
              aria-label="Search documents by file name or supplier"
              placeholder="Search documents"
              defaultValue={location.pathname === "/documents" ? new URLSearchParams(location.search).get("q") ?? "" : ""}
            />
            <kbd aria-hidden="true">/</kbd>
          </form>
          <div className="spacer" />
          <Link to="/documents#upload" className="btn btn--primary hide-sm">
            <Icon name="upload" size={16} />
            Upload PDF
          </Link>
        </header>
        <main id="main" tabIndex={-1} className={`content ${isWorkspace ? "full" : ""}`}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}

function NavGroup({ label, items }: { label: string; items: NavItem[] }) {
  return (
    <nav className="nav-group" aria-label={label}>
      <div className="eyebrow">{label}</div>
      {items.map((l) => (
        <NavLink key={l.to} to={l.to} end={l.end} className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`} title={l.label}>
          <Icon name={l.icon} />
          <span className="nav-label">{l.label}</span>
          {l.count !== undefined && (
            <span className={`nav-count ${l.hot ? "hot" : ""}`} aria-label={`${l.count} ${l.hot ? "waiting" : "in total"}`}>
              {l.count}
            </span>
          )}
        </NavLink>
      ))}
    </nav>
  );
}
