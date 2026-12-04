// Shared building blocks for the admin tables (Users, Listings, Ratings).
// Spec: Codex's phase 2 notes in HANDOFF.md. Real table on desktop, stacked
// rows on mobile, text labels on every status (never colour alone), one
// consistent Actions column, and distinct loading / empty / error states.
import React, { useState, useEffect, useRef } from 'react';
import { MoreHorizontal, Search, X, AlertTriangle, Inbox } from 'lucide-react';

const BADGE_TONES = {
  green: 'bg-green-50 text-green-700 ring-green-600/20',
  amber: 'bg-amber-50 text-amber-800 ring-amber-600/25',
  red: 'bg-red-50 text-red-700 ring-red-600/20',
  gray: 'bg-gray-100 text-gray-600 ring-gray-500/20',
  bark: 'bg-bark-50 text-bark-600 ring-bark-500/20',
  purple: 'bg-purple-50 text-purple-700 ring-purple-600/20',
};

export const Badge = ({ tone = 'gray', children, title }) => (
  <span title={title}
    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-semibold ring-1 ring-inset whitespace-nowrap ${BADGE_TONES[tone]}`}>
    {children}
  </span>
);

export const fmtDate = v => {
  if (!v) return '—';
  const d = new Date(String(v).includes('GMT') ? v : String(v).replace(' ', 'T'));
  return isNaN(d) ? '—' : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
};
export const fmtDateTime = v => {
  if (!v) return '';
  const d = new Date(String(v).includes('GMT') ? v : String(v).replace(' ', 'T'));
  return isNaN(d) ? '' : d.toLocaleString();
};

// "More" menu for a row. Rendered position:fixed so the table's
// overflow-x-auto wrapper can't clip it.
const place = r => (window.innerHeight - r.bottom > 260
  ? { top: r.bottom + 6, right: window.innerWidth - r.right }
  : { bottom: window.innerHeight - r.top + 6, right: window.innerWidth - r.right });

export const RowMenu = ({ label, items }) => {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);
  const btn = useRef(null);
  const menu = useRef(null);
  const visible = items.filter(Boolean);

  useEffect(() => {
    if (!open) return;
    const close = e => {
      if (menu.current?.contains(e.target) || btn.current?.contains(e.target)) return;
      setOpen(false);
    };
    // Follow the button when anything scrolls (a click can scroll the table
    // into view); close only once the button has left the viewport.
    const follow = () => {
      const r = btn.current?.getBoundingClientRect();
      if (!r || r.bottom < 0 || r.top > window.innerHeight) { setOpen(false); return; }
      setPos(place(r));
    };
    const esc = e => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    window.addEventListener('scroll', follow, true);
    window.addEventListener('resize', follow);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('mousedown', close);
      window.removeEventListener('scroll', follow, true);
      window.removeEventListener('resize', follow);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  if (!visible.length) return null;

  const toggle = () => {
    if (!open) setPos(place(btn.current.getBoundingClientRect()));
    setOpen(o => !o);
  };

  return (
    <>
      <button ref={btn} type="button" onClick={toggle} aria-haspopup="menu" aria-expanded={open}
        aria-label={label} title={label}
        className="p-2 rounded-lg border border-gray-200 bg-white text-gray-500 hover:text-gray-900 hover:bg-gray-50 transition">
        <MoreHorizontal size={15} aria-hidden="true" />
      </button>
      {open && (
        <div ref={menu} role="menu" style={{ position: 'fixed', ...pos }}
          className="z-[4000] min-w-[220px] bg-white rounded-xl border border-gray-200 shadow-xl py-1.5">
          {visible.map((it, i) => it === 'divider' ? (
            <div key={`d${i}`} className="my-1.5 border-t border-gray-100" />
          ) : (
            <button key={it.label} role="menuitem" type="button" disabled={it.disabled}
              onClick={() => { setOpen(false); it.onClick(); }}
              className={`w-full flex items-center gap-2.5 px-3.5 py-2 text-sm text-left transition disabled:opacity-40 ${it.danger ? 'text-red-700 hover:bg-red-50' : 'text-gray-700 hover:bg-gray-50'}`}>
              {it.icon && <it.icon size={15} aria-hidden="true" className={it.danger ? 'text-red-500' : 'text-gray-400'} />}
              <span>{it.label}</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
};

export const ActionButton = ({ children, tone = 'neutral', className = '', ...rest }) => {
  const tones = {
    neutral: 'border border-gray-200 bg-white text-gray-700 hover:bg-gray-50',
    primary: 'bg-bark-500 text-white hover:bg-bark-600',
    success: 'bg-green-600 text-white hover:bg-green-700',
    danger: 'border border-red-200 bg-white text-red-700 hover:bg-red-50',
  };
  return (
    <button type="button" {...rest}
      className={`px-3 py-1.5 rounded-lg text-xs font-semibold whitespace-nowrap transition disabled:opacity-40 disabled:cursor-not-allowed ${tones[tone]} ${className}`}>
      {children}
    </button>
  );
};

export const SearchBox = ({ value, onChange, placeholder }) => (
  <div className="relative flex-1 min-w-[220px] max-w-md">
    <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" aria-hidden="true" />
    <input value={value} onChange={e => onChange(e.target.value)} placeholder={placeholder} aria-label={placeholder}
      className="w-full pl-9 pr-3 py-2 bg-white rounded-xl border border-gray-200 text-sm outline-none focus:ring-2 focus:ring-bark-500/25 focus:border-bark-500/40" />
  </div>
);

export const Select = ({ label, value, onChange, options }) => (
  <label className="flex items-center gap-2 text-xs font-medium text-gray-500">
    <span className="sr-only sm:not-sr-only">{label}</span>
    <select value={value} onChange={e => onChange(e.target.value)} aria-label={label}
      className="px-3 py-2 bg-white rounded-xl border border-gray-200 text-sm text-gray-800 outline-none focus:ring-2 focus:ring-bark-500/25">
      {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </select>
  </label>
);

// Frame: filters row, "N results" + active filter chips + Clear, then the
// body (loading / error / empty / content).
export const TableFrame = ({ filters, count, noun, activeFilters = [], onClear, loading, error, onRetry, emptyText, help, children }) => {
  const filtered = activeFilters.length > 0;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">{filters}</div>
      {help && <p className="text-xs text-gray-500 font-medium">{help}</p>}
      <div className="flex flex-wrap items-center gap-2 min-h-[1.75rem]">
        {!loading && !error && (
          <p className="text-sm text-gray-600"><span className="font-semibold text-gray-900 tabular-nums">{count}</span> {count === 1 ? noun : `${noun}s`}</p>
        )}
        {activeFilters.map(f => <Badge key={f} tone="bark">{f}</Badge>)}
        {filtered && (
          <button type="button" onClick={onClear} className="inline-flex items-center gap-1 text-xs font-semibold text-bark-500 hover:text-bark-700">
            <X size={12} aria-hidden="true" /> Clear filters
          </button>
        )}
      </div>
      <div className="bg-white border border-gray-200/70 rounded-2xl overflow-hidden">
        {loading ? (
          <div className="divide-y divide-gray-100" aria-busy="true" aria-label="Loading">
            {[0, 1, 2, 3].map(i => (
              <div key={i} className="px-5 py-4 flex gap-4 animate-pulse">
                <div className="h-3 w-40 bg-gray-100 rounded" /><div className="h-3 w-24 bg-gray-100 rounded" /><div className="h-3 flex-1 bg-gray-50 rounded" />
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="py-12 text-center">
            <AlertTriangle size={22} className="mx-auto text-amber-500 mb-2" aria-hidden="true" />
            <p className="text-sm font-semibold text-gray-900">Couldn't load {noun}s</p>
            <p className="text-xs text-gray-500 mt-1 mb-3">Check the connection and try again.</p>
            <ActionButton onClick={onRetry}>Try again</ActionButton>
          </div>
        ) : count === 0 ? (
          <div className="py-12 text-center">
            <Inbox size={22} className="mx-auto text-gray-300 mb-2" aria-hidden="true" />
            <p className="text-sm font-semibold text-gray-900">{filtered ? `No ${noun}s match these filters` : emptyText}</p>
            {filtered && <button type="button" onClick={onClear} className="mt-2 text-xs font-semibold text-bark-500 hover:text-bark-700">Clear filters</button>}
          </div>
        ) : children}
      </div>
    </div>
  );
};

// Table header cell / body cell helpers so every table shares spacing.
const ALIGN = { left: 'text-left', right: 'text-right', center: 'text-center' };
export const Th = ({ children, align = 'left', className = '' }) => (
  <th scope="col" className={`sticky top-0 bg-gray-50/95 backdrop-blur px-4 py-2.5 text-xs font-semibold text-gray-500 whitespace-nowrap ${ALIGN[align]} ${className}`}>{children}</th>
);
export const Td = ({ children, align = 'left', className = '' }) => (
  <td className={`px-4 py-3 align-middle text-sm text-gray-700 ${ALIGN[align]} ${className}`}>{children}</td>
);

// Mobile stacked row: label/value pairs in the same order as the columns.
export const MobileRow = ({ title, subtitle, fields, actions, muted }) => (
  <div className={`p-4 space-y-3 ${muted ? 'opacity-60' : ''}`}>
    <div>
      <p className="text-sm font-semibold text-gray-900">{title}</p>
      {subtitle && <p className="text-xs text-gray-500 mt-0.5">{subtitle}</p>}
    </div>
    <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
      {fields.filter(Boolean).map(([k, v]) => (
        <div key={k} className="min-w-0">
          <dt className="text-[0.6875rem] font-medium text-gray-400">{k}</dt>
          <dd className="text-sm text-gray-700 mt-0.5 break-words">{v}</dd>
        </div>
      ))}
    </dl>
    <div className="flex flex-wrap items-center gap-2">{actions}</div>
  </div>
);
