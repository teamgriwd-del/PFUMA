// Questions between offices, and who holds which post.
import React, { useState } from 'react';
import { Button, StatusBadge } from '../ui';
import { call, useData, fmtTime, fmtDate } from '../DVS/lib';
import { Page, Load, Panel, Table, Notice, Field, Sheet, input, useAction } from '../DVS/parts';

export function Questions({ token, go }) {
  const s = useData(token, '/zrp/queries'), a = useAction();
  const [f, setF] = useState(null), [answer, setAnswer] = useState({});
  const post = (path, body, then) => a.run(async () => { await call(token, path, { method: 'POST', body }); then?.(); await s.reload(); });
  return (
    <Page title="Questions between offices" sub="Offer help or ask for a record. The answer stays on file." action={<Button onClick={() => setF({ unit_id: '', subject: '', message: '' })}>Ask an office</Button>}>
      <Load state={s}>{d => (
        <>
          {!f && a.note}{d.queries.length === 0 && <Notice>No questions yet.</Notice>}
          <div className="grid gap-5 lg:grid-cols-2 items-start">{d.queries.map(q => (
            <Panel key={q.id} title={q.subject} sub={`${q.asker} to ${q.to_unit}, ${fmtTime(q.asked_at)}`} action={<StatusBadge size="sm" status={q.replied_at ? 'Answered' : q.to_me ? 'Your answer needed' : 'Waiting'} tone={q.replied_at ? 'healthy' : 'review'} />}>
              <p className="text-sm text-gray-900">{q.message}</p>
              {q.case_id && !q.to_me && <button className="mt-1 min-h-10 text-sm font-semibold text-bark-500 underline" onClick={() => go('cases', q.case_id)}>Open the case</button>}
              {q.replied_at ? <div className="mt-3 border-t border-bark-500/10 pt-3"><p className="text-sm font-semibold text-gray-900">{q.reply}</p><p className="mt-1 text-xs text-gray-600">{q.replier}, {fmtTime(q.replied_at)}</p></div>
                : q.to_me && <div className="mt-3 space-y-2"><textarea aria-label="Your answer" rows={2} className={input} value={answer[q.id] || ''} onChange={e => setAnswer({ ...answer, [q.id]: e.target.value })} /><Button size="sm" disabled={a.busy || !(answer[q.id] || '').trim()} onClick={() => post(`/zrp/queries/${q.id}/reply`, { reply: answer[q.id] })}>Send answer</Button></div>}
            </Panel>))}</div>
          {f && <Sheet title="Ask an office" onClose={() => setF(null)}>
            <Field label="Office"><select className={input} value={f.unit_id} onChange={e => setF({ ...f, unit_id: e.target.value })}><option value="">Choose</option>{d.units.map(u => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>
            <Field label="Subject"><input className={input} value={f.subject} onChange={e => setF({ ...f, subject: e.target.value })} /></Field><Field label="Question or offer"><textarea rows={3} className={input} value={f.message} onChange={e => setF({ ...f, message: e.target.value })} /></Field>{a.note}
            <Button className="w-full" disabled={a.busy || !f.unit_id} onClick={() => post('/zrp/queries', f, () => setF(null))}>Send</Button></Sheet>}
        </>)}</Load>
    </Page>
  );
}

export function Posts({ token }) {
  const s = useData(token, '/zrp/posts');
  const cols = [{ key: 'post', label: 'Post' }, { key: 'place', label: 'Place' }, { key: 'name', label: 'Officer' }, { key: 'starts_on', label: 'Since', render: r => fmtDate(r.starts_on) }];
  return (
    <Page title="Posts" sub="Access follows the post, its area and its dates. Rank is not used.">
      <Load state={s}>{d => <div className="space-y-5">
        <Panel flush title="Command" sub="Gives orders and answers for the area"><Table rows={d.posts.filter(p => p.line === 'command')} cols={cols} empty="No posts recorded" /></Panel>
        <Panel flush title="Anti-stock theft" sub="Coordinates stock theft work. Does not give orders to a station"><Table rows={d.posts.filter(p => p.line === 'stock_theft')} cols={cols} empty="No posts recorded" /></Panel></div>}</Load>
    </Page>
  );
}
