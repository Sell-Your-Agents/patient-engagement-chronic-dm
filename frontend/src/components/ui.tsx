import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "@tanstack/react-router";
import { Icon, type IconName } from "./Icon";
import { useSearchResults } from "../hooks/useSearchResults";
import { followUpOutcome } from "../hooks/useFollowUps";
import { useAuthStore } from "../store/authStore";
import { useThemeStore, resolvedMode } from "../store/themeStore";
import { openPalette } from "../lib/nav";
import {
  fromPath,
  markRestore,
  type BackTarget,
  type From,
} from "../lib/backNav";
import { NotificationBell } from "./NotificationBell";

/* ------------------------------------------------------------------ */
/* Page header: date line, title, search, theme, palette, bell, user  */
/* ------------------------------------------------------------------ */

export function todayLabel() {
  return new Date().toLocaleDateString("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
}

/** "Tuesday, 1 December 2026 · 2:45 PM", kept current (ticks every few seconds, so the minute and the day roll over on their own). */
function DateTimeLine() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    // Tick exactly on each new second of the system clock (like a digital watch): 1, 2, 3 … 59, 0 — never skipping or repeating.
    // Each tick re-aims at the next second boundary, so timer drift never builds up.
    let t: number;
    const tick = () => {
      const d = new Date();
      setNow(d);
      t = window.setTimeout(tick, 1000 - d.getMilliseconds() + 5);
    };
    tick();
    return () => window.clearTimeout(t);
  }, []);
  const date = now.toLocaleDateString("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  const time = now.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  });
  return (
    <div className="date">
      {date} · <span className="tabular-nums">{time}</span>
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
  tools,
  back,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  /** Extra controls in the top bar, right after search */
  tools?: ReactNode;
  back?: BackTarget;
}) {
  return (
    <>
      <div className="top">
        <div className="flex min-w-0 items-center gap-3">
          <button
            className="menu no-print"
            onClick={() => window.dispatchEvent(new Event("open-sidebar"))}
            title="Open menu"
          >
            <Icon name="menu" className="h-[18px] w-[18px]" />
          </button>
          <div className="min-w-0">
            <DateTimeLine />
            <h1 className="truncate">{title}</h1>
          </div>
        </div>
        <div className="tools no-print">
          <GlobalSearch />
          {tools}
          <NotificationBell />
          <UserBadge />
        </div>
      </div>
      {(back || subtitle || actions) && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 text-[13.5px] text-ink-muted">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            {back && (
              <Link
                to={back.to}
                params={back.params as never}
                search={back.search as never}
                className="btn sm no-print"
                // Going back to a list brings it back as it was left (tab, filters, page, scroll)
                onClick={() => markRestore(back.to)}
              >
                <Icon name="arrowLeft" className="h-3.5 w-3.5" /> {back.label}
              </Link>
            )}
            {subtitle && <span>{subtitle}</span>}
          </div>
          {actions && (
            <div className="no-print flex flex-wrap items-center gap-2">
              {actions}
            </div>
          )}
        </div>
      )}
    </>
  );
}

export function ThemeToggle() {
  const { mode, toggleMode } = useThemeStore();
  const dark = resolvedMode(mode) === "dark";
  return (
    <button
      className="ibtn"
      onClick={toggleMode}
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
    >
      <Icon name={dark ? "sun" : "moon"} className="h-[18px] w-[18px]" />
    </button>
  );
}

function UserBadge() {
  const { user } = useAuthStore();
  const { mode, toggleMode } = useThemeStore();
  const dark = resolvedMode(mode) === "dark";
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button
        className="av me !h-[42px] !w-[42px]"
        onClick={() => setOpen((o) => !o)}
        title={user?.name || "Account"}
      >
        {initials(user?.name || user?.email || "?")}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div className="card absolute right-0 top-[50px] z-40 w-64 overflow-hidden shadow-lift">
            <div className="flex items-center gap-3 border-b border-line p-4">
              <span className="av me">{initials(user?.name || "?")}</span>
              <div className="min-w-0">
                <b className="block truncate">{user?.name || "User"}</b>
                <small className="block truncate text-ink-muted">
                  {user?.email}
                </small>
              </div>
            </div>
            <div className="flex flex-col gap-1 p-2">
              {/* Dark / light mode switch */}
              <button
                type="button"
                role="switch"
                aria-checked={dark}
                className="btn !justify-between border-transparent"
                onClick={toggleMode}
                title={dark ? "Switch to light mode" : "Switch to dark mode"}
              >
                <span className="flex items-center gap-2">
                  <Icon name={dark ? "sun" : "moon"} className="h-4 w-4" />{" "}
                  {dark ? "Light mode" : "Dark mode"}
                </span>
                <span
                  className="relative inline-block h-5 w-9 shrink-0 rounded-full transition-colors"
                  style={{ background: dark ? "var(--accent)" : "var(--line)" }}
                >
                  <span
                    className="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all"
                    style={{ left: dark ? 18 : 2 }}
                  />
                </span>
              </button>
              <Link
                to="/settings"
                className="btn !justify-start border-transparent"
                onClick={() => setOpen(false)}
              >
                <Icon name="settings" className="h-4 w-4" /> Settings
              </Link>
              <button
                className="btn d !justify-start border-transparent"
                onClick={() => useAuthStore.getState().logout()}
              >
                <Icon name="logout" className="h-4 w-4" /> Sign out
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

type QuickAction = {
  label: string;
  hint: string;
  icon: IconName;
  tone: Tone;
  key: string;
  run: () => void;
};

/** One result in the header dropdown; it opens the item's own page (with a back button to the search). */
type PeekItem = {
  key: string;
  group: string;
  count: number;
  title: string;
  sub: string;
  icon: IconName;
  tone: Tone;
  to: string;
  params?: Record<string, string>;
  search: Record<string, unknown>;
};

const PEEK = 5;

// The patient ID comes first, so two patients with the same name can be told apart
const joinSub = (parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ");

/**
 * Loads the matches for the header dropdown. Mounted only while something is typed, so the lists it reads
 * are not polled on every page all the time. It draws nothing itself; the dropdown shows what it reports.
 */
function SearchPeek({
  term,
  from,
  onItems,
}: {
  term: string;
  from: From | undefined;
  onItems: (items: PeekItem[], loading: boolean) => void;
}) {
  const r = useSearchResults(term, { callPageSize: PEEK });
  const items: PeekItem[] = [
    ...r.patients.slice(0, PEEK).map((p) => ({
      key: `p${p.id}`,
      group: "Patients",
      count: r.counts.patients,
      title: p.name,
      sub: joinSub([p.patient_code, p.phone_number]),
      icon: "users" as IconName,
      tone: "a" as Tone,
      to: "/patients/$id",
      params: { id: String(p.id) },
      search: { from },
    })),
    ...r.appointments.slice(0, PEEK).map((a) => ({
      key: `a${a.id}`,
      group: "Appointments",
      count: r.counts.appointments,
      title: a.patient_saved_name || a.patient_name,
      sub: joinSub([
        a.patient_code,
        a.doctor_name || a.doctor_requested || "Doctor not chosen",
        APPOINTMENT_WORDS[a.status] || a.status,
      ]),
      icon: "calendar" as IconName,
      tone: "violet" as Tone,
      to: "/appointments",
      search: { open: a.id, from },
    })),
    ...r.followUps.slice(0, PEEK).map((row) => ({
      key: `f${row.key}`,
      group: "Follow-ups",
      count: r.counts["follow-ups"],
      title:
        row.lead.patient_saved_name ||
        row.lead.patient_name ||
        row.lead.phone_number ||
        "Unknown caller",
      sub: joinSub([
        row.lead.patient_code,
        followUpOutcome(row.lead),
        row.open ? "To call back" : "Done",
      ]),
      icon: "clock" as IconName,
      tone: (row.urgent ? "bad" : "warn") as Tone,
      to: "/follow-ups",
      search: {
        q: row.lead.call_ref || row.lead.phone_number || row.lead.patient_name,
        tab: row.open ? "pending" : "done",
        from,
      },
    })),
    ...r.calls.slice(0, PEEK).map((c) => ({
      key: `c${c.id}`,
      group: "Call records",
      count: r.counts.calls,
      title: c.patient_saved_name || c.patient_name || "Unknown caller",
      sub: joinSub([
        c.patient_code,
        c.call_ref,
        friendlyTime(c.started_at || c.created_at, true),
      ]),
      icon: "phone" as IconName,
      tone: "info" as Tone,
      to: "/calls/$id",
      params: { id: String(c.id) },
      search: { from },
    })),
    ...r.doctors.slice(0, PEEK).map((d) => ({
      key: `d${d.id}`,
      group: "Doctors",
      count: r.counts.doctors,
      title: d.name,
      sub: d.specialty,
      icon: "stethoscope" as IconName,
      tone: "ok" as Tone,
      to: "/appointments",
      search: { doctor: d.id, from },
    })),
  ];
  const signature = `${r.loading}|${items.map((i) => `${i.key}:${i.count}:${i.sub}`).join(",")}`;
  useEffect(() => {
    onItems(items, r.loading);
  }, [signature]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

const APPOINTMENT_WORDS: Record<string, string> = {
  pending: "Pending",
  confirmed: "Confirmed",
  cancel_requested: "Wants to cancel",
  completed: "Completed",
  cancelled: "Cancelled",
};

/**
 * Header search. Clicking it with nothing typed shows the quick actions. Typing searches everything (patients,
 * appointments, follow-ups, calls, doctors) by name, phone or call ID. Picking a result opens it, with a back
 * button to the page the search was made on (e.g. "← Dashboard"). "/" focuses it from anywhere.
 */
export function GlobalSearch() {
  const navigate = useNavigate();
  // Results opened from here come back to this page
  const origin = fromPath(useLocation().pathname);
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [active, setActive] = useState(0);
  const [peek, setPeek] = useState<{ items: PeekItem[]; loading: boolean }>({
    items: [],
    loading: false,
  });
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const focus = () => {
      setExpanded(true);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    };
    window.addEventListener("focus-search", focus);
    return () => window.removeEventListener("focus-search", focus);
  }, []);

  // Search a moment after typing stops
  useEffect(() => {
    const t = window.setTimeout(() => setTerm(q.trim()), 250);
    return () => window.clearTimeout(t);
  }, [q]);

  const actions: QuickAction[] = [
    {
      label: "Pending appointment requests",
      hint: "Confirm requests the agent recorded",
      icon: "calendar",
      tone: "violet",
      key: "B",
      run: () => navigate({ to: "/appointments" }),
    },
    {
      label: "Follow-ups",
      hint: "Callers waiting for the clinic to call back",
      icon: "clock",
      tone: "warn",
      key: "F",
      run: () => navigate({ to: "/follow-ups" }),
    },
    {
      label: "Talk to the agent",
      hint: "Test call from this browser",
      icon: "phone",
      tone: "a",
      key: "9",
      run: () => navigate({ to: "/call-agent" }),
    },
    {
      label: "Command palette",
      hint: "Jump anywhere, run actions",
      icon: "terminal",
      tone: "mute",
      key: "Ctrl K",
      run: openPalette,
    },
  ];

  const typed = q.trim();
  const items = typed && term === typed ? peek.items : [];
  const count = typed ? items.length : actions.length;

  const close = () => {
    setQ("");
    setOpen(false);
    setExpanded(false);
    inputRef.current?.blur();
  };
  const pick = (i: number) => {
    if (typed) {
      const it = items[i];
      if (!it) return;
      close();
      // No back button when the result is on the page we are already on (it would point to itself)
      const search = { ...it.search };
      if (!search.from || (!it.params && fromPath(it.to) === origin))
        delete search.from;
      navigate({
        to: it.to,
        params: it.params as never,
        search: search as never,
      });
    } else {
      const a = actions[i];
      if (!a) return;
      close();
      a.run();
    }
  };

  if (!expanded)
    return (
      <button
        className="ibtn"
        onClick={() => setExpanded(true)}
        title="Quick Search (press /)"
        aria-label="Quick Search (press /)"
      >
        <Icon name="search" className="h-[18px] w-[18px]" />
      </button>
    );

  return (
    <div className="search search-open">
      <Icon name="search" className="h-4 w-4" />
      <input
        ref={inputRef}
        autoFocus
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => {
          setActive(0);
          setOpen(true);
        }}
        onClick={() => setOpen(true)}
        onBlur={() =>
          window.setTimeout(() => {
            setOpen(false);
            if (!inputRef.current?.value.trim()) setExpanded(false);
          }, 120)
        }
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setOpen(true);
            setActive((a) => Math.min(a + 1, count - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(a - 1, 0));
          } else if (e.key === "Enter") {
            e.preventDefault();
            pick(active);
          } else if (e.key === "Escape") close();
        }}
        aria-label="Search everything or pick a quick action"
        placeholder="Search name, phone, call or patient ID"
        autoComplete="off"
      />
      <kbd>/</kbd>
      {open && term && (
        <SearchPeek
          term={term}
          from={origin}
          onItems={(list, loading) => setPeek({ items: list, loading })}
        />
      )}
      {open && (
        <div className="sres">
          {typed ? (
            <>
              {items.length === 0 ? (
                <div className="empty">
                  {term !== typed || peek.loading
                    ? "Searching…"
                    : `Nothing matches “${typed}”`}
                </div>
              ) : (
                items.map((it, i) => {
                  const first = i === 0 || items[i - 1]!.group !== it.group;
                  return (
                    <div key={it.key}>
                      {first && (
                        <div className="h">
                          {it.group} · {it.count}
                        </div>
                      )}
                      <button
                        className={i === active ? "act" : ""}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => pick(i)}
                        onMouseEnter={() => setActive(i)}
                      >
                        <span className={`ico ${it.tone}`}>
                          <Icon name={it.icon} className="h-4 w-4" />
                        </span>
                        <span className="min-w-0">
                          <b className="block truncate">{it.title}</b>
                          <small className="block truncate text-ink-muted">
                            {it.sub}
                          </small>
                        </span>
                      </button>
                    </div>
                  );
                })
              )}
            </>
          ) : (
            <>
              <div className="h">Quick actions</div>
              {actions.map((a, i) => (
                <button
                  key={a.label}
                  className={i === active ? "act" : ""}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pick(i)}
                  onMouseEnter={() => setActive(i)}
                >
                  <span className={`ico ${a.tone}`}>
                    <Icon name={a.icon} className="h-4 w-4" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <b className="block truncate">{a.label}</b>
                    <small className="block truncate text-ink-muted">
                      {a.hint}
                    </small>
                  </span>
                  <kbd className="k shrink-0">{a.key}</kbd>
                </button>
              ))}
              <div className="h !normal-case !tracking-normal">
                Or type a name, phone number or call ID to search everything
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Building blocks                                                    */
/* ------------------------------------------------------------------ */

export function initials(name: string | null | undefined) {
  const parts = (name || "?")
    .replace(/^Dr\.?\s*/i, "")
    .trim()
    .split(/\s+/);
  return (
    (
      (parts[0]?.[0] || "") +
      (parts.length > 1 ? parts[parts.length - 1]![0] : "")
    ).toUpperCase() || "?"
  );
}

/** Initials avatar with a stable theme-aware tone per name. */
export function Avatar({
  name,
  size = 36,
}: {
  name: string | null | undefined;
  size?: number;
}) {
  const k = [...(name || "")].reduce((a, c) => a + c.charCodeAt(0), 0) % 6;
  return (
    <span
      className={`av t${k}`}
      style={{
        width: size,
        height: size,
        fontSize: Math.max(11, Math.round(size * 0.34)),
      }}
    >
      {initials(name)}
    </span>
  );
}

/** Tiny line chart; the last point is emphasised. */
export function Spark({
  data,
  color = "var(--accent)",
  width = 70,
  height = 24,
  className = "spark",
  style,
}: {
  data: number[];
  color?: string;
  width?: number;
  height?: number;
  className?: string;
  style?: React.CSSProperties;
}) {
  if (data.length < 2) return null;
  const mx = Math.max(...data);
  const mn = Math.min(...data);
  const pts = data.map(
    (v, i) =>
      [
        (i / (data.length - 1)) * width,
        height - 2 - ((v - mn) / (mx - mn || 1)) * (height - 4),
      ] as const,
  );
  const last = pts[pts.length - 1]!;
  return (
    <svg
      className={className}
      style={style}
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
    >
      <polyline
        points={pts.map((p) => p.join(",")).join(" ")}
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <circle cx={last[0]} cy={last[1]} r="2.5" fill={color} />
    </svg>
  );
}

export type Tone = "a" | "ok" | "warn" | "bad" | "violet" | "info" | "mute";
const TONE_COLOR: Record<Tone, string> = {
  a: "var(--accent)",
  ok: "var(--ok)",
  warn: "var(--warn)",
  bad: "var(--bad)",
  violet: "var(--violet)",
  info: "var(--info)",
  mute: "var(--mute)",
};

/** KPI tile: label + icon chip, big number, hint line, optional sparkline. */
export function Kpi({
  label,
  value,
  hint,
  icon,
  tone = "a",
  trend,
  dir,
  valueTone,
  to,
}: {
  to?: string;
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon: IconName;
  tone?: Tone;
  trend?: number[];
  dir?: "up" | "dn";
  valueTone?: "bad";
}) {
  const body = (
    <>
      <div className="lbl">
        <span>{label}</span>
        <span className={`ico ${tone}`}>
          <Icon name={icon} className="h-[17px] w-[17px]" />
        </span>
      </div>
      <div className="flex items-end justify-between gap-2">
        <div
          className="v"
          style={valueTone === "bad" ? { color: "var(--bad)" } : undefined}
        >
          {value}
        </div>
        {trend && (
          <Spark
            data={trend}
            color={TONE_COLOR[tone]}
            className="mb-1 shrink-0"
          />
        )}
      </div>
      {hint && (
        <div className={`s ${dir || ""}`}>
          {dir === "up" && (
            <Icon name="trending" className="h-3.5 w-3.5 shrink-0" />
          )}
          <span>{hint}</span>
        </div>
      )}
    </>
  );
  if (to)
    return (
      <Link
        to={to}
        className="card kpi kpi-link"
        title={`Open ${label.toLowerCase()}`}
      >
        {body}
      </Link>
    );
  return <div className="card kpi">{body}</div>;
}

/** Card with a header row. */
export function Panel({
  title,
  subtitle,
  right,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`card ${className}`}>
      {(title || right) && (
        <div className="card-h">
          <div className="min-w-0">
            {title && <h3>{title}</h3>}
            {subtitle && <p>{subtitle}</p>}
          </div>
          {right}
        </div>
      )}
      {children}
    </div>
  );
}

const STATUS: Record<string, { cls: string; label?: string }> = {
  completed: { cls: "ok" },
  resolved: { cls: "ok" },
  confirmed: { cls: "ok" },
  active: { cls: "ok" },
  booked: { cls: "info" },
  transferred: { cls: "violet", label: "Transferred" },
  done: { cls: "ok" },
  not_applicable: { cls: "mute", label: "Not applicable" },
  "in-progress": { cls: "info", label: "In progress" },
  in_progress: { cls: "info", label: "In progress" },
  initiated: { cls: "info" },
  calling: { cls: "info" },
  ringing: { cls: "info" },
  requested: { cls: "warn" },
  acknowledged: { cls: "warn" },
  pending: { cls: "warn" },
  paused: { cls: "warn" },
  "no-answer": { cls: "warn", label: "No answer" },
  no_answer: { cls: "warn", label: "No answer" },
  open: { cls: "bad" },
  failed: { cls: "bad" },
  busy: { cls: "bad" },
  no_booking: { cls: "mute", label: "No booking" },
  cancelled: { cls: "mute" },
  canceled: { cls: "mute", label: "Cancelled" },
  inactive: { cls: "mute" },
  discharged: { cls: "mute" },
};

export function StatusBadge({
  status,
  dotted = true,
}: {
  status: string;
  dotted?: boolean;
}) {
  const key = status?.toLowerCase() || "";
  const s = STATUS[key] ?? { cls: "mute" };
  const label = s.label ?? key.replace(/[-_]/g, " ");
  return (
    <span className={`pill ${s.cls} ${dotted ? "dotted" : ""} capitalize`}>
      {label}
    </span>
  );
}

export const SEVERITY_TONE: Record<string, Tone> = {
  urgent: "bad",
  critical: "bad",
  high: "warn",
  medium: "info",
  low: "mute",
};

export function SeverityBadge({
  severity,
  fixed = false,
}: {
  severity: string;
  fixed?: boolean;
}) {
  const tone = SEVERITY_TONE[severity?.toLowerCase()] ?? "mute";
  return (
    <span
      className={`pill ${tone} capitalize`}
      style={fixed ? { width: 70, justifyContent: "center" } : undefined}
    >
      {severity}
    </span>
  );
}

export function Field({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <div className="lbl">{label}</div>
      <div className="mt-1 font-bold">{children}</div>
    </div>
  );
}

export function EmptyState({
  icon,
  text,
  action,
}: {
  icon: IconName;
  text: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty flex flex-col items-center gap-3">
      <span className="ico a !h-11 !w-11 !rounded-xl">
        <Icon name={icon} className="h-5 w-5" />
      </span>
      <span className="max-w-sm">{text}</span>
      {action}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Loading                                                            */
/* ------------------------------------------------------------------ */

export function Spinner({ className = "" }: { className?: string }) {
  return <span className={`spinner ${className}`} aria-hidden="true" />;
}

export function Skeleton({
  className = "",
  style,
}: {
  className?: string;
  style?: React.CSSProperties;
}) {
  return <div className={`skel ${className}`} style={style} />;
}

export function TableSkeleton({ rows = 6 }: { rows?: number; cols?: number }) {
  return (
    <div>
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="flex items-center gap-3.5 border-t border-line-soft px-[18px] py-3.5 first:border-t-0"
        >
          <Skeleton style={{ width: 36, height: 36, borderRadius: "50%" }} />
          <div className="flex-1 space-y-2">
            <Skeleton style={{ width: "40%", height: 11 }} />
            <Skeleton style={{ width: "60%", height: 9 }} />
          </div>
          <Skeleton style={{ width: 80, height: 20, borderRadius: 99 }} />
        </div>
      ))}
    </div>
  );
}

/** Page skeleton shown while the page's first data loads. */
export function Loader({
  text = "Loading…",
  variant = "table",
}: {
  text?: string;
  variant?: "table" | "cards" | "detail" | "dashboard" | "list";
}) {
  return (
    <div aria-busy="true" aria-label={text}>
      <div className="top">
        <div>
          <Skeleton style={{ width: 180, height: 12 }} />
          <Skeleton style={{ width: 240, height: 26, marginTop: 10 }} />
        </div>
        <Skeleton style={{ width: 300, height: 42 }} />
      </div>
      {variant !== "cards" && (
        <div className="grid g4 mb-3.5">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="card kpi">
              <Skeleton style={{ width: 100, height: 10 }} />
              <Skeleton style={{ width: 60, height: 28, marginTop: 12 }} />
              <Skeleton style={{ width: 120, height: 10, marginTop: 8 }} />
            </div>
          ))}
        </div>
      )}
      {variant === "cards" ? (
        <div className="grid g3">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="card doc">
              <div className="flex items-center gap-3">
                <Skeleton
                  style={{ width: 46, height: 46, borderRadius: "50%" }}
                />
                <div className="flex-1 space-y-2">
                  <Skeleton style={{ width: "60%", height: 13 }} />
                  <Skeleton style={{ width: "40%", height: 10 }} />
                </div>
              </div>
              <Skeleton style={{ height: 52 }} />
              <Skeleton style={{ height: 10, width: "70%" }} />
            </div>
          ))}
        </div>
      ) : (
        <div className="card">
          <TableSkeleton />
        </div>
      )}
    </div>
  );
}

export function ErrorState({
  text,
  onRetry,
}: {
  text: string;
  onRetry?: () => void;
}) {
  return (
    <div className="card flex flex-wrap items-center gap-4 p-5">
      <span className="ico bad !h-11 !w-11">
        <Icon name="alert" className="h-5 w-5" />
      </span>
      <div className="min-w-0 flex-1">
        <b className="block">{text}</b>
        <span className="text-[13px] text-ink-muted">
          Check that the backend is running, then try again.
        </span>
      </div>
      <button
        className="btn"
        onClick={onRetry ?? (() => window.location.reload())}
      >
        Retry
      </button>
    </div>
  );
}

/** Right-hand slide-over panel. Esc or a click on the backdrop closes it. */
export function Drawer({
  open,
  onClose,
  title,
  subtitle,
  narrow,
  children,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  narrow?: boolean;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="sheet" onClick={onClose} role="dialog" aria-modal="true">
      <div
        className={`drawer ${narrow ? "narrow" : ""}`}
        onClick={(e) => e.stopPropagation()}
      >
        <header>
          <div className="min-w-0">
            <h2>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <button className="btn ic" onClick={onClose} title="Close (Esc)">
            <Icon name="x" className="h-4 w-4" />
          </button>
        </header>
        <div className="body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </div>
  );
}

/** Centered dialog used for edit forms. */
export function Modal({
  open,
  onClose,
  title,
  subtitle,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  children: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-black">{title}</h2>
            {subtitle && (
              <p className="text-[13px] text-ink-muted">{subtitle}</p>
            )}
          </div>
          <button className="btn ic" onClick={onClose} title="Close">
            <Icon name="x" className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Formatting                                                         */
/* ------------------------------------------------------------------ */

/** Treat naive backend timestamps as UTC. */
export function utcDate(value: string) {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
}

/** "Today, 9:42 AM" / "Fri 6 Nov, 6:10 PM" */
export function friendlyTime(
  value: string | null | undefined,
  utc = false,
  withSeconds = false,
) {
  if (!value) return "—";
  const d = utc ? utcDate(value) : new Date(value);
  const now = new Date();
  const time = d.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    ...(withSeconds ? { second: "2-digit" } : {}),
  });
  const sameDay = d.toDateString() === now.toDateString();
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  const tm = new Date(now);
  tm.setDate(now.getDate() + 1);
  if (sameDay) return `Today, ${time}`;
  if (d.toDateString() === y.toDateString()) return `Yesterday, ${time}`;
  if (d.toDateString() === tm.toDateString()) return `Tomorrow, ${time}`;
  const day = d.toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
  return `${day.replace(",", "")}, ${time}`;
}

export function formatLength(seconds: number | null | undefined) {
  if (seconds == null) return "—";
  const m = Math.floor(seconds / 60);
  return m ? `${m}m ${String(seconds % 60).padStart(2, "0")}s` : `${seconds}s`;
}

export function formatDateTime(value: string | null | undefined) {
  if (!value) return "—";
  return new Date(value).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDate(value: string | null | undefined) {
  if (!value) return "—";
  return new Date(value).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/** Compact one-line date for table cells, e.g. "Oct 15, 2:01 PM" (year only if not this year). */
export function formatShortDateTime(
  value: string | null | undefined,
  utc = false,
) {
  if (!value) return "—";
  const d = new Date(
    utc && !/[zZ]|[+-]\d\d:\d\d$/.test(value) ? `${value}Z` : value,
  );
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

// Backend `created_at` / call timestamps are naive UTC; clinic schedule times are naive local.
export function formatUtcDateTime(value: string | null | undefined) {
  if (!value) return "—";
  return formatDateTime(
    /[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`,
  );
}

export function formatTime(value: string | null | undefined) {
  if (!value) return "—";
  return new Date(value).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  });
}

export function formatDayLabel(value: string) {
  return new Date(value).toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function callDuration(start: string | null, end: string | null) {
  if (!start || !end) return "—";
  const secs = Math.round(
    (new Date(end).getTime() - new Date(start).getTime()) / 1000,
  );
  return secs >= 0 ? `${secs}s` : "—";
}

/**
 * Client-side pagination (plain function, so it is safe after early returns).
 * Keep `page` in the component's own useState; the page is clamped to the valid range.
 */
export function paginate<T>(
  items: T[],
  page: number,
  setPage: (n: number) => void,
  pageSize: number,
) {
  const totalPages = Math.max(1, Math.ceil(items.length / pageSize));
  const current = Math.min(Math.max(1, page), totalPages);
  const startIndex = (current - 1) * pageSize;
  return {
    page: current,
    setPage,
    totalPages,
    total: items.length,
    from: items.length === 0 ? 0 : startIndex + 1,
    to: Math.min(startIndex + pageSize, items.length),
    pageItems: items.slice(startIndex, startIndex + pageSize),
  };
}

/** Rows-per-page choices offered under every table. */
export const PAGE_SIZE_OPTIONS = [10, 20, 50] as const;

/** Rows per page for one table, remembered per table in this browser (falls back to 10). */
export function usePageSize(
  table: string,
  fallback = 10,
): [number, (n: number) => void] {
  const key = `page-size:${table}`;
  const [size, setSize] = useState<number>(() => {
    try {
      const n = Number(localStorage.getItem(key));
      if ((PAGE_SIZE_OPTIONS as readonly number[]).includes(n)) return n;
    } catch {
      /* storage unavailable */
    }
    return fallback;
  });
  const update = (n: number) => {
    setSize(n);
    try {
      localStorage.setItem(key, String(n));
    } catch {
      /* not remembered: fine */
    }
  };
  return [size, update];
}

export function Pagination({
  paged,
  noun = "items",
  pageSize,
  onPageSizeChange,
}: {
  paged: {
    page: number;
    setPage: (n: number) => void;
    totalPages: number;
    total: number;
    from: number;
    to: number;
  };
  noun?: string;
  /** With onPageSizeChange, shows a Rows-per-page picker before Previous */
  pageSize?: number;
  onPageSizeChange?: (n: number) => void;
}) {
  const { page, setPage, totalPages, total, from, to } = paged;
  if (total === 0) return null;
  const pages = Array.from({ length: totalPages }, (_, i) => i + 1).filter(
    (n) => n === 1 || n === totalPages || Math.abs(n - page) <= 1,
  );
  return (
    <div className="no-print flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5 text-[12.5px] text-ink-muted">
      <span>
        Showing{" "}
        <b className="text-ink">
          {from}–{to}
        </b>{" "}
        of <b className="text-ink">{total}</b> {noun}
      </span>
      {total > 0 && (
        <span className="flex flex-wrap items-center gap-1.5">
          {pageSize !== undefined && onPageSizeChange && (
            <label className="mr-2 flex items-center gap-1.5">
              Rows per page
              <select
                className="field !h-[30px] !w-auto !py-0 font-bold"
                value={pageSize}
                onChange={(e) => {
                  onPageSizeChange(Number(e.target.value));
                  setPage(1);
                }}
                aria-label="Rows per page"
              >
                {PAGE_SIZE_OPTIONS.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            className="btn sm"
            onClick={() => setPage(page - 1)}
            disabled={page === 1}
          >
            ‹ Previous
          </button>
          {pages.map((n, i) => (
            <span key={n} className="flex items-center gap-1.5">
              {i > 0 && n - pages[i - 1]! > 1 && <span>…</span>}
              <button
                className={`btn sm ${n === page ? "p" : ""}`}
                onClick={() => setPage(n)}
              >
                {n}
              </button>
            </span>
          ))}
          <button
            className="btn sm"
            onClick={() => setPage(page + 1)}
            disabled={page === totalPages}
          >
            Next ›
          </button>
        </span>
      )}
    </div>
  );
}

/** "cough and fever" -> "Cough and fever" (first letter capital, rest untouched). */
export function sentenceCase(text: string | null | undefined) {
  const t = (text || "").trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}

/** "Thursday around 10 AM" -> "Thursday 10 AM" (drops the vague "around"). */
export function plainTime(text: string | null | undefined) {
  return (text || "")
    .replace(/\s*,?\s*\baround\b\s*/gi, (m) => (m.includes(",") ? ", " : " "))
    .trim();
}
