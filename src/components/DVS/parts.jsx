// Small shared pieces of the DVS workspace.
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X, ChevronRight, AlertTriangle } from 'lucide-react';
import { BarChart, Bar, ResponsiveContainer, Tooltip, XAxis, LabelList, Cell } from 'recharts';
import { Card, StatusBadge, cx, LoadingState, EmptyState } from '../ui';
import { fmtTime, monthName, num } from './lib';

export const input = 'w-full rounded-lg border border-bark-500/20 bg-white px-3 py-2.5 text-sm text-gray-900 outline-none focus:border-bark-500/60 disabled:bg-gray-50';

export const Page = ({ title, sub, action, back, onBack, children }) => (
  <div className="p-4 sm:p-6 xl:p-8 max-w-[1400px] mx-auto space-y-5 text-left">
    {title && <div className="flex items-end justify-between gap-4 flex-wrap pr-14">
      <div className="min-w-0">
        {back && <button onClick={onBack} className="mb-2 inline-flex min-h-10 items-center text-sm font-semibold text-bark-500 hover:underline">‹ {back}</button>}
        <h1 className="pf-display text-2xl md:text-3xl text-gray-900">{title}</h1>
        {sub && <p className="mt-1 text-sm text-gray-600">{sub}</p>}
      </div>
      {action}
    </div>}
    {children}
  </div>
);

export const Load = ({ state, children }) => {
  if (state.error) return <Notice tone="red">{state.error} <button onClick={state.reload} className="font-bold underline">Try again</button></Notice>;
  if (!state.data) return <LoadingState rows={4} />;
  return <>{state.stale && <Notice>No signal. Showing the last figures received.</Notice>}{children(state.data)}</>;
};

export const Notice = ({ tone = 'amber', title, children, className }) => (
  <div role={tone === 'red' ? 'alert' : 'status'} className={cx('rounded-xl border px-4 py-3 text-sm', className,
    { amber: 'bg-amber-50 border-amber-300 text-amber-900', red: 'bg-red-50 border-red-300 text-red-900', green: 'bg-green-50 border-green-300 text-green-900' }[tone])}>
    {title && <p className="font-bold">{title}</p>}
    <div>{children}</div>
  </div>
);

export const Panel = ({ title, sub, action, children, className, flush }) => (
  <Card padded={false} className={cx('min-w-0 overflow-hidden', className)}>
    {title && (
      <div className="flex items-start justify-between gap-3 px-5 pt-4 pb-3 flex-wrap">
        <div><h2 className="text-base font-bold text-gray-900">{title}</h2>{sub && <p className="text-xs text-gray-600 mt-0.5">{sub}</p>}</div>
        {action}
      </div>
    )}
    <div className={flush ? '' : 'px-5 pb-5'}>{children}</div>
  </Card>
);

/** cols: [{ key, label, num, render, hide }]. Scrolls inside its own box on a phone. */
export const Table = ({ cols, rows, onRow, empty = 'Nothing here yet', rowKey = 'id', total }) => {
  const [all, setAll] = useState(false);
  if (!rows.length) return <p className="px-5 pb-5 text-sm text-gray-500">{empty}</p>;
  const shown = all ? rows : rows.slice(0, 60);
  const cell = (c, r) => (c.render ? c.render(r) : c.num ? num(r[c.key]) : r[c.key] ?? '–');
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead><tr className="border-y border-bark-500/10 bg-bark-50/60">
          {cols.map(c => <th key={c.key} scope="col" className={cx('px-4 py-2.5 text-xs font-semibold text-gray-600 whitespace-nowrap', c.num ? 'text-right' : 'text-left')}>{c.label}</th>)}
          {onRow && <th className="w-8"><span className="sr-only">Open</span></th>}
        </tr></thead>
        <tbody>
          {shown.map(r => (
            <tr key={r[rowKey]} onClick={onRow ? () => onRow(r) : undefined} className={cx('border-b border-bark-500/8 last:border-0', onRow && 'cursor-pointer hover:bg-bark-50/70')}>
              {cols.map((c, i) => (
                <td key={c.key} data-tabular={c.num || undefined} className={cx('px-4 py-3 align-middle', c.num ? 'text-right whitespace-nowrap' : 'text-left', i === 0 && 'font-semibold text-gray-900')}>
                  {i === 0 && onRow ? <button className="text-left hover:underline" onClick={e => { e.stopPropagation(); onRow(r); }}>{cell(c, r)}</button> : cell(c, r)}
                </td>
              ))}
              {onRow && <td className="pr-3 text-gray-400"><ChevronRight size={15} aria-hidden="true" /></td>}
            </tr>
          ))}
        </tbody>
        {total && <tfoot><tr className="border-t-2 border-bark-500/20 font-bold text-gray-900">
          {cols.map((c, i) => <td key={c.key} data-tabular={c.num || undefined} className={cx('px-4 py-3', c.num && 'text-right')}>{i === 0 ? 'Total' : c.num ? (c.render && total[c.key] !== undefined ? c.render(total) : total[c.key] === undefined ? '' : num(total[c.key])) : ''}</td>)}
          {onRow && <td />}
        </tr></tfoot>}
      </table>
      {rows.length > shown.length && <button onClick={() => setAll(true)} className="w-full py-3 text-sm font-semibold text-bark-500 hover:bg-bark-50">Show all {rows.length}</button>}
    </div>
  );
};

export const Badge = ({ of: [text, tone], late }) => <StatusBadge size="sm" status={late ? `${text}, late` : text} tone={late ? 'sick' : tone} />;

export const Field = ({ label, hint, children, className }) => (
  <label className={cx('block', className)}>
    <span className="block text-xs font-semibold text-gray-700 mb-1">{label}</span>
    {children}
    {hint && <span className="block text-xs text-gray-500 mt-1">{hint}</span>}
  </label>
);

export const Checks = ({ label, options, value, onChange }) => (
  <fieldset><legend className="text-xs font-semibold text-gray-700 mb-1.5">{label}</legend>
    <div className="flex flex-wrap gap-2">{options.map(o => (
      <label key={o} className={cx('inline-flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border px-3 text-sm', value.includes(o) ? 'border-bark-500 bg-bark-50 font-semibold text-bark-700' : 'border-bark-500/20 bg-white text-gray-700')}>
        <input type="checkbox" className="accent-[#7A3F0B]" checked={value.includes(o)} onChange={e => onChange(e.target.checked ? [...value, o] : value.filter(x => x !== o))} />{o}
      </label>))}</div>
  </fieldset>
);

export const Facts = ({ rows, cols = 2 }) => (
  <dl className={cx('grid gap-x-6 text-sm', cols === 2 ? 'sm:grid-cols-2' : '')}>
    {rows.filter(Boolean).map(([k, v]) => (
      <div key={k} className="flex justify-between gap-4 border-b border-bark-500/8 py-2"><dt className="text-gray-600">{k}</dt><dd className="font-semibold text-gray-900 text-right">{v ?? '–'}</dd></div>
    ))}
  </dl>
);

export const History = ({ items }) => (
  <ol className="space-y-0">
    {items.map((h, i) => (
      <li key={i} className="relative pl-5 pb-4 last:pb-0">
        {i < items.length - 1 && <span className="absolute left-[3px] top-3 bottom-0 w-px bg-bark-500/20" aria-hidden="true" />}
        <span className="absolute left-0 top-1.5 h-[7px] w-[7px] rounded-full bg-bark-500" aria-hidden="true" />
        <p className="text-sm font-semibold text-gray-900">{h.action}</p>
        {h.detail && <p className="text-sm text-gray-700">{h.detail}</p>}
        <p className="text-xs text-gray-500">{fmtTime(h.at)} · {h.actor}</p>
      </li>
    ))}
  </ol>
);

export const Sheet = ({ title, onClose, children, wide }) => {
  const box = useRef(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const before = document.activeElement;
    box.current?.focus();
    const k = (e) => e.key === 'Escape' && close.current();
    window.addEventListener('keydown', k);
    return () => { window.removeEventListener('keydown', k); before?.focus?.(); };
  }, []);
  return createPortal(
    <div className="fixed inset-0 z-[1000] flex items-end sm:items-center justify-center bg-black/50 sm:p-6" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div ref={box} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} className={cx('w-full max-h-[92vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl bg-white text-left outline-none font-sans', wide ? 'sm:max-w-3xl' : 'sm:max-w-lg')}>
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-bark-500/10 bg-white px-5 py-3">
          <h2 className="text-base font-bold text-gray-900">{title}</h2>
          <button onClick={onClose} aria-label="Close" className="flex h-10 w-10 items-center justify-center rounded-lg text-gray-500 hover:bg-bark-50"><X size={18} /></button>
        </div>
        <div className="p-5 space-y-4">{children}</div>
      </div>
    </div>, document.body);
};

/** Runs an action, keeps its error next to the button that caused it. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async (fn) => {
    setBusy(true); setError('');
    try { await fn(); return true; } catch (e) { setError(e.message); return false; } finally { setBusy(false); }
  };
  return { busy, error, run, setError, note: error ? <Notice tone="red"><AlertTriangle size={14} className="inline mr-1.5 -mt-0.5" aria-hidden="true" />{error}</Notice> : null };
}

/** One measure by month. The current month is lighter because it isn't finished. */
export const MonthBars = ({ title, data, field, unit }) => (
  <Panel title={title}>
    {data.some(d => d[field]) ? (
      <div className="h-44" role="img" aria-label={`${title}: ${data.map(d => `${monthName(d.month)} ${num(d[field])}`).join(', ')}`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 20, right: 0, bottom: 0, left: 0 }} barCategoryGap="28%">
            <XAxis dataKey="month" tickFormatter={m => monthName(m, false)} axisLine={{ stroke: '#CBBFAD' }} tickLine={false} tick={{ fontSize: 12, fill: '#6F665D' }} />
            <Tooltip cursor={{ fill: 'rgb(122 63 11 / 0.06)' }} content={({ active, payload }) => (active && payload?.[0] ? (
              <div className="rounded-lg border border-bark-500/15 bg-white px-3 py-2 text-xs shadow-md"><p className="font-bold text-gray-900">{num(payload[0].value)} {unit}</p><p className="text-gray-600">{monthName(payload[0].payload.month)}</p></div>) : null)} />
            <Bar dataKey={field} radius={[4, 4, 0, 0]} maxBarSize={44} isAnimationActive={false}>
              {data.map((d, i) => <Cell key={d.month} fill={i === data.length - 1 ? '#D2A988' : '#A65312'} />)}
              <LabelList dataKey={field} position="top" formatter={v => (v >= 10000 ? `${Math.round(v / 1000)}k` : num(v))} style={{ fontSize: 11, fill: '#554D45' }} />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    ) : <EmptyState title="No records yet" className="!py-6" />}
    <p className="text-xs text-gray-500 mt-1">{monthName(data[data.length - 1]?.month)} is still open.</p>
  </Panel>
);

/** Shows its children on screen and puts a second copy where only the printer sees it. */
export const Printable = ({ children }) => (
  <>{children}{createPortal(<div className="dvs-print">{children}</div>, document.body)}</>
);
