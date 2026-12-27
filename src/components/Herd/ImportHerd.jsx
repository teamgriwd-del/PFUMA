// Add a whole herd from a spreadsheet: paste it or choose a CSV, check it, add it.
import React, { useRef, useState } from 'react';
import { Button } from '../ui';
import { Sheet, Field, Notice, Table, useAction, input } from '../DVS/parts';
import { call, newKey, downloadCsv, num } from '../DVS/lib';

const plural = (n) => `${num(n)} animal${n === 1 ? '' : 's'}`;
const TEMPLATE = [['Name', 'Ear tag', 'RFID number', 'Species', 'Breed', 'Birth date', 'Brand', 'Weight'],
  ['Example cow', 'ZW-0001', '', 'Cattle', 'Mashona', '25/03/2023', 'AB1', '310']];

const readFile = async (file) => {
  if (/\.xlsx?$/i.test(file.name)) throw new Error('This is an Excel file. In Excel choose Save As, then CSV. Or copy the rows and paste them here.');
  const bytes = await file.arrayBuffer();
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch { return new TextDecoder('windows-1252').decode(bytes); }
};

const ImportHerd = ({ token, onClose, onSaved }) => {
  const [text, setText] = useState('');
  const [species, setSpecies] = useState('Cattle');
  const [check, setCheck] = useState(null);
  const [done, setDone] = useState(null);
  const key = useRef(newKey());
  const act = useAction();
  const change = (v) => { setText(v); setCheck(null); act.setError(''); };
  const post = (save) => call(token, '/herd/import', { method: 'POST', body: { text, species, save, client_key: key.current } });
  const look = () => act.run(async () => setCheck(await post(false)));
  const save = () => act.run(async () => { setDone(await post(true)); onSaved?.(); });
  const pick = async (e) => {
    const file = e.target.files?.[0]; e.target.value = '';
    if (!file) return;
    let v = '';
    if (await act.run(async () => { v = await readFile(file); })) change(v);
  };

  if (done) return (
    <Sheet title="Herd added" onClose={onClose}>
      <Notice tone="green" title={`${done.repeat ? 'Already added' : 'Added'}: ${plural(done.added)}`}>
        {done.skipped > 0 && `${num(done.skipped)} row${done.skipped === 1 ? ' was' : 's were'} skipped. `}
        If they were vaccinated before, use "Record for many" to add those dates, so they don't show as overdue.
      </Notice>
      <Button onClick={onClose}>Done</Button>
    </Sheet>
  );

  return (
    <Sheet wide title="Import a herd" onClose={onClose}>
      <p className="text-sm text-gray-700">Copy the rows from your spreadsheet, headings included, and paste them below. You can also choose a CSV file. Each animal needs a name, an ear tag or an RFID number. The printed ear tag and the RFID number go in separate columns.</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" onClick={() => downloadCsv('pfuma-herd.csv', TEMPLATE)}>Download a blank list</Button>
        <label className="pf-btn inline-flex min-h-9 cursor-pointer items-center rounded-lg border border-bark-500/25 bg-white px-3 text-sm font-semibold text-bark-600 focus-within:ring-2 focus-within:ring-bark-500">
          Choose a CSV file<input type="file" accept=".csv,.txt,.tsv,.xlsx,.xls" className="sr-only" onChange={pick} />
        </label>
      </div>
      <Field label="Your list"><textarea rows={7} className={`${input} font-mono text-xs`} value={text} onChange={e => change(e.target.value)} placeholder={'Name\tEar tag\tBreed\tBirth date'} spellCheck={false} /></Field>
      <Field label="If a row has no species, use" className="max-w-xs">
        <select className={input} value={species} onChange={e => { setSpecies(e.target.value); setCheck(null); }}>{['Cattle', 'Goat', 'Sheep', 'Pig'].map(s => <option key={s}>{s}</option>)}</select>
      </Field>

      {check && <>
        <Notice tone={check.ready ? 'green' : 'red'} title={`${plural(check.ready)} ready to add`}>
          {[check.rfid > 0 && `${num(check.rfid)} with an RFID number`, check.untagged > 0 && `${num(check.untagged)} without any tag`, check.no_birth_date > 0 && `${num(check.no_birth_date)} without a birth date, so no vaccination reminders`].filter(Boolean).join('. ')}
        </Notice>
        {check.preview.length > 0 && <div className="overflow-x-auto rounded-lg border border-bark-500/15">
          <Table rowKey="line" rows={check.preview} cols={[
            { key: 'name', label: 'Name' }, { key: 'tag', label: 'Ear tag', render: r => r.tag || '–' }, { key: 'eid', label: 'RFID number', render: r => r.eid || '–' }, { key: 'species', label: 'Species' },
            { key: 'breed', label: 'Breed', render: r => r.breed || '–' }, { key: 'born', label: 'Born', render: r => r.born || '–' }]} />
        </div>}
        {check.problem_count > 0 && <Notice title={`${num(check.problem_count)} row${check.problem_count === 1 ? '' : 's'} will be skipped`}>
          <ul className="mt-1 max-h-40 overflow-y-auto">{check.problems.map(p => <li key={p.line}>Row {p.line}{p.name ? `, ${p.name}` : ''}: {p.error}</li>)}</ul>
          {check.problem_count > check.problems.length && <p>Showing the first {check.problems.length}.</p>}
        </Notice>}
      </>}
      {act.note}
      {check?.ready ? <Button onClick={save} loading={act.busy} disabled={act.busy}>Add {plural(check.ready)}</Button>
        : <Button onClick={look} loading={act.busy} disabled={act.busy || !text.trim()}>Check the list</Button>}
    </Sheet>
  );
};

export default ImportHerd;
