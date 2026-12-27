import React, { useState, useRef, useEffect } from 'react';
import { BREED_PROFILES } from '../HealthManagement/healthData';
import {
  PlusCircle, ChevronRight, Users, ShieldCheck, X,
  TrendingUp, Tag, ArrowLeft, Calendar, Weight,
  Info, CheckCircle, Edit3, BarChart2, Camera, AlertTriangle, Landmark, FileText, Truck,
} from 'lucide-react';
import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import LifecycleTimeline from './LifecycleTimeline';
import { BatteryGauge } from '../Collars/Power';
import Lightbox from '../Lightbox';
import StolenCard from '../Theft/StolenCard';
import GroupRecord, { unsentJob } from '../Herd/GroupRecord';
import ImportHerd from '../Herd/ImportHerd';
import { API } from '../../config';
import { Hero, Button, StatusBadge, EmptyState, SearchInput, FilterSelect, FilterBar, Tips } from '../ui';
import { photo, speciesPhoto } from '../../theme/imagery';
import './AnimalProfile.css';

// ── helpers ────────────────────────────────────────────────────────────────
// Exported so App.jsx's API mapper can populate `age` from birth_date —
// the backend sends birth_date only, and every screen that displayed
// `animal.age` was rendering an empty string because nothing ever set it.
export const calculateAge = (dob) => {
  if (!dob) return 'N/A';
  const birth = new Date(dob);
  const now   = new Date();
  let years   = now.getFullYear() - birth.getFullYear();
  let months  = now.getMonth()    - birth.getMonth();
  if (months < 0) { years--; months += 12; }
  return `${years}y ${months}m`;
};

// Offline/first-paint fallback only — real per-kg live-weight rates live in
// the backend's market_rates table (see getMarketRates() below), refreshed
// from AMA Zimbabwe's real weekly market bulletin. These numbers are AMA's
// own live-cattle-auction average and carcass-producer-price-converted-to-
// live-weight figures for goat/sheep/pig, checked September 2026 — not a
// certified appraisal, and not meant to go stale silently the way the old
// flat $500/$100 placeholder did, which is the whole point of the scanner.
const LIVESTOCK_PRICE_PER_KG_USD = { Cattle: 1.79, Goat: 1.02, Sheep: 1.25, Pig: 1.66 };

// Fetched once per page load and cached at module scope — every
// calculateValue() call below is synchronous (called inline during render
// in several components in this file), so this fetch can't block them; it
// just means the very first render or two may show the fallback numbers
// above until the fetch resolves, after which every subsequent render
// (any state change, navigation, etc.) picks up the live rate.
let _marketRatesCache = null;
let _marketRatesFetching = false;
function getMarketRates() {
  if (!_marketRatesCache && !_marketRatesFetching) {
    _marketRatesFetching = true;
    fetch(`${API}/market-rates`)
      .then(r => r.json())
      .then(data => { if (data?.rates) _marketRatesCache = data.rates; })
      .catch(() => { /* offline — keep using the fallback defaults */ })
      .finally(() => { _marketRatesFetching = false; });
  }
  return _marketRatesCache || LIVESTOCK_PRICE_PER_KG_USD;
}

const calculateValue = (animal, auditLog) => {
  const rates = getMarketRates();
  const pricePerKg  = rates[animal.species] ?? rates.Cattle ?? LIVESTOCK_PRICE_PER_KG_USD.Cattle;
  const healthBonus = auditLog.filter(l => l.animalId === animal.id).length * 10;
  return Math.round(animal.currentWeight * pricePerKg + healthBonus).toLocaleString();
};

const SPECIES_COLORS = { Cattle: 'bg-green-100 text-green-700', Goat: 'bg-orange-100 text-orange-700', Sheep: 'bg-blue-100 text-blue-700', Pig: 'bg-pink-100 text-pink-700' };

// Module-scope (not defined inside RegistrationForm) so its identity is
// stable across re-renders — a component defined inside another component's
// body gets recreated on every keystroke, which makes React unmount and
// remount the <input> it wraps, dropping focus after every character typed.
const Field = ({ id, label, required, children }) => (
  <div className="space-y-1.5">
    <label htmlFor={id} className="block text-xs font-bold text-gray-500 uppercase tracking-wide">
      {label} {required && <span className="text-red-400">*</span>}
    </label>
    {children}
  </div>
);

// ── HEALTH PASSPORT MODAL ──────────────────────────────────────────────────
// Print/Export PDF/download are all the same real capability: the browser's
// native print dialog, which can also target "Save as PDF" — no heavy
// client-side PDF library needed. Printing directly from this modal (via
// @media print visibility tricks) rendered a blank page in practice —
// `position: fixed` + `backdrop-blur` on the overlay doesn't reliably
// translate to the print layout across browsers/WebViews. Instead this
// clones the passport markup into a separate, isolated print window (same
// compiled stylesheet, none of the modal's fixed/blur baggage) and prints
// that — the standard robust pattern for printing one part of a page.
const HealthPassport = ({ animal, auditLog, currentUser, onClose }) => {
  const printRef = useRef(null);
  const [certData, setCertData] = useState(null);
  const [certBusy, setCertBusy] = useState(false);
  const [certError, setCertError] = useState('');

  const printNode = (node, title) => {
    const printWindow = window.open('', '_blank', 'width=900,height=1200');
    if (!printWindow || !node) {
      window.alert('Your browser blocked the print window — allow pop-ups for this site and try again.');
      return;
    }
    const styleTags = Array.from(document.querySelectorAll('link[rel="stylesheet"], style'))
      .map(el => el.outerHTML).join('\n');
    printWindow.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8" />
      <title>${title}</title>
      ${styleTags}
      <style>
        body{margin:0;background:#fff;}
        /* The on-screen modal caps itself to the viewport (max-h-[90vh]) and
           scrolls internally (overflow-y-auto) — cloned as-is into this
           print window, that clips Identity Details and the Health Event
           Log to whatever fit in the visible area instead of flowing them
           onto the page (only the photo, which sits above the fold, made
           it through). Overriding by id — not the Tailwind classes
           themselves, which are fragile to target from injected CSS —
           forces the full content to lay out and print/paginate normally.
        */
        #pfuma-passport-root { max-height: none !important; overflow: visible !important; }
        #pfuma-passport-body { overflow: visible !important; flex: none !important; }
      </style>
    </head><body>${node.outerHTML}</body></html>`);
    printWindow.document.close();
    printWindow.onload = () => {
      printWindow.focus();
      printWindow.print();
    };
  };

  const handlePrint = () => printNode(printRef.current, `${animal.name} — Health Passport`);

  // The estimated value shown above is a client-side display-only number —
  // not evidence a bank/insurer should trust. Issuing a certificate asks the
  // backend to compute the same figure server-side and hand back a
  // verification code anyone can independently check at /verify/certificate,
  // with no PFUMA/INOTHO account needed.
  const issueCertificate = async () => {
    setCertBusy(true); setCertError('');
    try {
      const res = await fetch(`${API}/animals/${animal.id}/valuation-certificate`, {
        method: 'POST', headers: { Authorization: `Bearer ${currentUser?.token}` },
      });
      const data = await res.json();
      if (!res.ok) { setCertError(data.error || 'Could not issue a certificate.'); setCertBusy(false); return; }
      setCertData(data);
    } catch { setCertError('Could not reach the PFUMA/INOTHO API.'); }
    setCertBusy(false);
  };

  const certRef = useRef(null);
  const handlePrintCertificate = () => printNode(certRef.current, `${animal.name} — Valuation Certificate`);

  return (
  <div className="fixed inset-0 z-[2000] flex items-center justify-center p-4 bg-gray-900/90 backdrop-blur-md">
    <div ref={printRef} id="pfuma-passport-root" className="bg-white w-full max-w-4xl rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
      {/* Header */}
      <div className="bg-pfuma-green px-10 py-8 text-white flex justify-between items-center relative overflow-hidden">
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-1">
            <ShieldCheck size={28} className="text-yellow-400" />
            <h2 className="text-2xl font-bold tracking-tight uppercase">Health Passport</h2>
          </div>
          <p className="text-sm opacity-60 font-medium uppercase tracking-[3px]">Verified Digital Pedigree & Medical Record</p>
        </div>
        <button onClick={onClose} className="relative z-10 w-10 h-10 bg-white/10 hover:bg-white/20 rounded-full flex items-center justify-center transition print:hidden" aria-label="Close passport">
          <X size={20} />
        </button>
        <div className="absolute -top-10 -right-10 w-64 h-64 bg-white/5 rounded-full" aria-hidden="true" />
      </div>

      {/* Body */}
      <div id="pfuma-passport-body" className="flex-1 overflow-y-auto p-5 md:p-10 bg-ivory text-left">
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 lg:gap-10">
          <div className="lg:col-span-1 space-y-5">
            <div className="w-full aspect-square rounded-2xl overflow-hidden border-4 border-white shadow-xl bg-gray-100">
              <img src={animal.imageUrl} className="w-full h-full object-cover" alt={animal.name} />
            </div>
            <div className="bg-white p-5 rounded-2xl border border-gray-100 shadow-sm">
              <p className="text-xs font-bold text-gray-400 uppercase tracking-wide mb-2">Estimated Market Value</p>
              <div className="flex items-baseline gap-1">
                <span className="text-sm font-bold text-pfuma-green">USD</span>
                <strong className="text-3xl font-bold text-gray-800">${calculateValue(animal, auditLog)}</strong>
              </div>
              <p className="text-xs text-gray-400 font-medium mt-1">Based on weight, species, and health records</p>
            </div>

            {/* Bank/insurer collateral evidence — a server-issued, independently
                verifiable certificate, distinct from the display-only estimate above. */}
            <div className="bg-white p-5 rounded-2xl border border-gray-100 shadow-sm print:hidden">
              <div className="flex items-center gap-2 mb-2">
                <Landmark size={14} className="text-pfuma-green" />
                <p className="text-xs font-bold text-gray-400 uppercase tracking-wide">Valuation Certificate</p>
              </div>
              {certData ? (
                <>
                  <p className="text-xs font-bold text-gray-800">Certificate issued</p>
                  <p className="text-xs text-gray-400 font-medium mt-1">Code: {certData.verification_code}</p>
                  <p className="text-xs text-gray-400 font-medium break-all mb-3">
                    Share this link with your bank or insurer:{' '}
                    <a href={`/verify/certificate/${certData.verification_code}`} target="_blank" rel="noreferrer" className="text-pfuma-green font-bold hover:underline">
                      {window.location.origin}/verify/certificate/{certData.verification_code}
                    </a>
                  </p>
                  <button onClick={handlePrintCertificate} className="w-full py-2 bg-pfuma-green text-white rounded-lg font-bold text-xs uppercase tracking-wide hover:bg-green-700 transition">
                    Print Certificate
                  </button>
                </>
              ) : (
                <>
                  <Tips className="mb-3">A signed, independently-checkable document a bank or insurer can accept as collateral evidence.</Tips>
                  <button onClick={issueCertificate} disabled={certBusy} className="w-full py-2 bg-gray-800 text-white rounded-lg font-bold text-xs uppercase tracking-wide hover:bg-gray-900 transition disabled:opacity-50">
                    {certBusy ? 'Issuing…' : 'Issue Valuation Certificate'}
                  </button>
                  {certError && <p className="text-xs text-red-500 font-bold mt-2">{certError}</p>}
                </>
              )}
            </div>
          </div>

          <div className="lg:col-span-2 space-y-8">
            <section>
              <h3 className="text-xs font-bold text-gray-400 uppercase tracking-[4px] mb-5 border-b pb-2">Identity Details</h3>
              <div className="grid grid-cols-2 gap-6">
                {[
                  { label: 'Name',       value: animal.name },
                  { label: 'Ear Tag',    value: animal.tagId   ? `#${animal.tagId}` : '—' },
                  { label: 'Owner Brand', value: animal.brandId || '—' },
                  { label: 'Breed',      value: animal.breed   || '—' },
                  { label: 'Species',    value: animal.species },
                  { label: 'Age',        value: animal.age },
                  { label: 'Weight',     value: `${animal.currentWeight} kg` },
                  { label: 'Sire ID',    value: animal.sireId  || '—' },
                ].map(f => (
                  <div key={f.label}>
                    <p className="text-xs font-bold text-pfuma-green uppercase mb-0.5">{f.label}</p>
                    <p className="text-lg font-bold text-gray-800">{f.value}</p>
                  </div>
                ))}
              </div>
            </section>

            <section>
              <h3 className="text-xs font-bold text-gray-400 uppercase tracking-[4px] mb-5 border-b pb-2">Health Event Log</h3>
              {auditLog.filter(l => l.animalId === animal.id).length === 0 ? (
                <p className="italic text-gray-400 text-sm font-medium">No certified events recorded yet.</p>
              ) : (
                <div className="space-y-3">
                  {auditLog.filter(l => l.animalId === animal.id).map(log => (
                    <div key={log.id} className="flex justify-between items-center bg-white p-4 rounded-xl border border-gray-100 shadow-sm">
                      <div className="flex items-center gap-3">
                        <div className="w-2 h-2 rounded-full bg-pfuma-green shrink-0" />
                        <p className="text-sm font-bold text-gray-800">{log.action}</p>
                      </div>
                      <span className="text-xs text-gray-400 font-bold uppercase shrink-0 ml-4">{log.date}</span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        </div>
      </div>

      {/* Footer */}
      <div className="px-10 py-5 bg-gray-50 border-t border-gray-100 flex justify-between items-center print:hidden">
        <div className="flex items-center gap-2 text-xs font-bold text-gray-400 uppercase tracking-wide">
          <ShieldCheck size={14} className="text-pfuma-green" /> PFUMA/INOTHO Verified · {new Date().getFullYear()}
        </div>
        <div className="flex gap-3">
          <button onClick={handlePrint} className="px-6 py-2.5 bg-white border-2 border-gray-200 rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-gray-100 transition">Print</button>
          <button onClick={handlePrint} title="Choose &quot;Save as PDF&quot; as the destination in the print dialog to download it" className="px-6 py-2.5 bg-pfuma-green text-white rounded-xl font-bold text-xs uppercase tracking-wide shadow-md hover:bg-green-700 transition">Export PDF</button>
        </div>
      </div>
    </div>

    {/* Off-screen — never shown in the modal itself, only cloned into the
        print window by handlePrintCertificate (same pattern as printRef above). */}
    {certData && (
      <div hidden>
        <div ref={certRef} id="pfuma-passport-root" className="bg-white w-full max-w-2xl mx-auto p-10">
          <div className="flex items-center gap-3 mb-8 border-b-2 border-pfuma-green pb-6">
            <ShieldCheck size={32} className="text-pfuma-green" />
            <div>
              <h2 className="text-xl font-bold text-gray-900 uppercase tracking-tight">PFUMA/INOTHO Livestock Valuation Certificate</h2>
              <p className="text-xs text-gray-400 font-medium">Issued {new Date(certData.issued_at).toLocaleString()}</p>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-6 mb-8">
            {[
              { label: 'Animal', value: animal.name },
              { label: 'Species / Breed', value: `${animal.species}${animal.breed ? ' — ' + animal.breed : ''}` },
              { label: 'Ear Tag', value: animal.tagId ? `#${animal.tagId}` : '—' },
              { label: 'Owner', value: currentUser?.name || '—' },
            ].map(f => (
              <div key={f.label}>
                <p className="text-xs font-bold text-pfuma-green uppercase mb-0.5">{f.label}</p>
                <p className="text-base font-bold text-gray-800">{f.value}</p>
              </div>
            ))}
          </div>
          <div className="bg-gray-50 rounded-2xl p-6 mb-8 text-center">
            <p className="text-xs font-bold text-gray-400 uppercase tracking-wide mb-1">Certified Estimated Value</p>
            <p className="text-4xl font-bold text-gray-900">USD {Number(certData.estimated_value).toLocaleString()}</p>
          </div>
          <div className="border-t border-gray-100 pt-6">
            <p className="text-xs font-bold text-gray-400 uppercase tracking-wide mb-1">Independent Verification</p>
            <p className="text-sm font-bold text-gray-800">Code: {certData.verification_code}</p>
            <p className="text-xs text-gray-500 font-medium mt-1 mb-2">
              A bank, insurer, or any third party can verify this certificate at any time — no PFUMA/INOTHO account required — by
              visiting the link below and entering the code above.
            </p>
            <p className="text-xs font-bold text-pfuma-green break-all">
              {window.location.origin}/verify/certificate/{certData.verification_code}
            </p>
          </div>
        </div>
      </div>
    )}
  </div>
  );
};

// ── REGISTRATION FORM ──────────────────────────────────────────────────────
const RegistrationForm = ({ onSubmit, onCancel }) => {
  const [form, setForm] = useState({
    name: '', species: 'Cattle', breed: '', birthDate: '',
    tagId: '', brandId: '', sireId: '', damId: '', birthWeight: ''
  });
  const [photoFiles, setPhotoFiles]     = useState([]); // first is the cover photo
  const [submitting, setSubmitting]     = useState(false);
  const [error, setError]               = useState('');
  const set = (k, v) => setForm(p => ({ ...p, [k]: v }));

  const handlePhotoChange = (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setPhotoFiles(prev => [...prev, ...files.map(f => ({ file: f, preview: URL.createObjectURL(f) }))]);
    e.target.value = ''; // lets picking the same file again re-add it after a removal
  };
  const removePhoto = (i) => setPhotoFiles(prev => prev.filter((_, idx) => idx !== i));

  const handleSubmit = async (e) => {
    e.preventDefault();
    const bw = parseFloat(form.birthWeight);
    if (!form.name.trim() || !form.birthDate || isNaN(bw) || bw <= 0) return;
    const age = calculateAge(form.birthDate);
    setSubmitting(true);
    setError('');
    const result = await onSubmit({ ...form, age, birthWeight: bw, currentWeight: bw }, photoFiles.map(p => p.file));
    setSubmitting(false);
    if (!result?.ok) setError(result?.error || 'Could not register animal — try again.');
  };

  const inputCls = "w-full p-3 bg-gray-50 rounded-xl border-2 border-transparent focus:border-pfuma-green outline-none font-bold text-sm transition";

  return (
    <div className="p-6 bg-gray-50 min-h-full">
      <div className="max-w-2xl mx-auto">
        {/* Header */}
        <div className="bg-gray-900 rounded-2xl p-6 mb-6 relative overflow-hidden">
          <div className="absolute inset-0 opacity-10" style={{ backgroundImage: 'radial-gradient(circle at 85% 50%, #7A3F0B 0%, transparent 60%)' }} aria-hidden="true" />
          <div className="relative z-10 flex items-center gap-4">
            <button onClick={onCancel} className="w-9 h-9 bg-white/10 hover:bg-white/20 rounded-full flex items-center justify-center transition" aria-label="Go back">
              <ArrowLeft size={18} className="text-white" />
            </button>
            <div>
              <h3 className="text-xl font-bold text-white">Register New Animal</h3>
              <p className="text-xs text-gray-400 font-medium mt-0.5">Fields marked <span className="text-red-400">*</span> are required. The rest can be filled in later.</p>
            </div>
          </div>
        </div>

        <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-8">
          <form onSubmit={handleSubmit} className="space-y-6">
            {/* Identity */}
            <div>
              <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-4 pb-2 border-b">Animal Identity</h4>
              <div className="grid grid-cols-2 gap-4">
                <Field id="f-name" label="Animal Name" required>
                  <input id="f-name" type="text" placeholder="e.g. Bessie" required className={inputCls} value={form.name} onChange={e => set('name', e.target.value)} />
                </Field>
                <Field id="f-species" label="Species">
                  <select id="f-species" className={inputCls + ' appearance-none'} value={form.species} onChange={e => set('species', e.target.value)}>
                    {['Cattle','Goat'].map(s => <option key={s}>{s}</option>)}
                  </select>
                </Field>
                <Field id="f-breed" label="Breed">
                  <select id="f-breed" className={inputCls + ' appearance-none'} value={form.breed} onChange={e => set('breed', e.target.value)}>
                    <option value="">Select breed...</option>
                    {(BREED_PROFILES[form.species] || []).map(b => <option key={b.breed} value={b.breed}>{b.breed}</option>)}
                  </select>
                </Field>
                <Field id="f-tag" label="Ear Tag ID">
                  <input id="f-tag" type="text" placeholder="TAG-XXX" className={inputCls} value={form.tagId} onChange={e => set('tagId', e.target.value)} />
                </Field>
              </div>
            </div>

            {/* Birth info */}
            <div>
              <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-4 pb-2 border-b">Birth & Weight</h4>
              <div className="grid grid-cols-2 gap-4">
                <Field id="f-dob" label="Date of Birth" required>
                  <input id="f-dob" type="date" required max={new Date().toISOString().split('T')[0]} className={inputCls} value={form.birthDate} onChange={e => set('birthDate', e.target.value)} />
                </Field>
                <Field id="f-bw" label="Birth Weight (kg)" required>
                  <input id="f-bw" type="number" min="0.1" step="0.1" required placeholder="e.g. 35" className={inputCls} value={form.birthWeight} onChange={e => set('birthWeight', e.target.value)} />
                </Field>
              </div>
            </div>

            {/* Photos */}
            <div>
              <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-4 pb-2 border-b">
                Photos <span className="text-gray-400 font-medium normal-case tracking-normal">(optional — add as many as you like; a stock photo is used if you skip this)</span>
              </h4>
              <div className="flex flex-wrap items-center gap-3">
                {photoFiles.map((p, i) => (
                  <div key={p.preview} className="relative w-20 h-20 rounded-2xl overflow-hidden bg-gray-100 shrink-0 group">
                    <img src={p.preview} alt={`Photo ${i + 1}`} className="w-full h-full object-cover" />
                    {i === 0 && <span className="absolute bottom-0 left-0 right-0 bg-black/60 text-white text-xs font-bold text-center py-0.5">COVER</span>}
                    <button type="button" onClick={() => removePhoto(i)} aria-label="Remove photo"
                      className="absolute top-1 right-1 w-5 h-5 rounded-full bg-red-600 text-white flex items-center justify-center opacity-0 group-hover:opacity-100 transition">
                      <X size={11} />
                    </button>
                  </div>
                ))}
                <label htmlFor="f-photo" className="w-20 h-20 rounded-2xl bg-gray-100 border-2 border-dashed border-gray-200 flex flex-col items-center justify-center shrink-0 cursor-pointer hover:border-pfuma-green transition">
                  <Camera size={20} className="text-gray-300" />
                  <span className="text-xs font-bold text-pfuma-green mt-1">Add</span>
                </label>
                <input id="f-photo" type="file" accept="image/*" multiple className="hidden" onChange={handlePhotoChange} />
              </div>
            </div>

            {/* Ownership */}
            <div>
              <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-4 pb-2 border-b">Ownership & Pedigree <span className="text-gray-400 font-medium normal-case tracking-normal">(optional)</span></h4>
              <div className="grid grid-cols-2 gap-4">
                <Field id="f-brand" label="Owner Brand ID">
                  <input id="f-brand" type="text" placeholder="AR-MP" className={inputCls} value={form.brandId} onChange={e => set('brandId', e.target.value)} />
                </Field>
                <Field id="f-sire" label="Sire ID (Father)">
                  <input id="f-sire" type="text" placeholder="S-XXX" className={inputCls} value={form.sireId} onChange={e => set('sireId', e.target.value)} />
                </Field>
              </div>
            </div>

            {error && (
              <div className="flex items-start gap-2 bg-red-50 border border-red-200 rounded-xl p-3 text-xs text-red-700 font-bold">
                <AlertTriangle size={14} className="shrink-0 mt-0.5" /> {error}
              </div>
            )}

            <button type="submit" disabled={submitting} className="w-full py-4 bg-pfuma-green text-white rounded-2xl font-bold uppercase text-xs tracking-wide shadow-lg hover:bg-green-700 transition flex items-center justify-center gap-2 disabled:opacity-50">
              <CheckCircle size={16} /> {submitting ? 'Registering…' : 'Register Animal'}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};

// ── CLAIM AN ANIMAL (off-platform transfer) ─────────────────────────────────
// Brings an animal bought outside the Marketplace (cash sale, handshake deal)
// into this farmer's herd, with its full existing history intact — the
// counterpart to TransferCard below, which the seller uses to generate the code.
const ClaimAnimalModal = ({ currentUser, onClose, onClaimed }) => {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!code.trim()) return;
    setBusy(true); setError('');
    try {
      const res = await fetch(`${API}/transfers/claim`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser?.token}` },
        body: JSON.stringify({ transfer_code: code.trim() }),
      });
      const data = await res.json();
      if (!res.ok) { setError(data.error || 'Could not claim this animal.'); setBusy(false); return; }
      setResult(data);
      onClaimed && onClaimed();
    } catch { setError('Could not reach the PFUMA/INOTHO API.'); }
    setBusy(false);
  };

  return (
    <div className="fixed inset-0 z-[2000] flex items-center justify-center p-4 bg-gray-900/90 backdrop-blur-md">
      <div className="bg-white w-full max-w-md rounded-2xl shadow-2xl p-8">
        {result ? (
          <div className="text-center">
            <CheckCircle size={40} className="mx-auto text-pfuma-green mb-3" />
            <h3 className="text-lg font-bold text-gray-900 mb-1">{result.animal_name} is now yours</h3>
            <p className="text-xs text-gray-500 font-medium mb-6">
              Bought from {result.seller_name} — its full health and weight history came with it.
            </p>
            <button onClick={onClose} className="w-full py-3 bg-pfuma-green text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-green-700 transition">Done</button>
          </div>
        ) : (
          <form onSubmit={submit}>
            <h3 className="text-lg font-bold text-gray-900 mb-1">Claim an Animal</h3>
            <p className="text-xs text-gray-400 font-medium mb-5">
              Bought an animal from another PFUMA/INOTHO farmer off-platform? Enter the transfer code they gave you.
            </p>
            <input
              autoFocus value={code} onChange={e => setCode(e.target.value.toUpperCase())}
              placeholder="e.g. 7K4PXR" maxLength={12}
              className="w-full p-3.5 bg-gray-50 rounded-xl border-2 border-transparent focus:border-pfuma-green outline-none font-bold text-lg text-center tracking-[0.3em] text-gray-800 placeholder:text-gray-300 placeholder:tracking-[0.3em] placeholder:font-bold mb-4"
            />
            {error && <p className="text-xs text-red-500 font-bold mb-4">{error}</p>}
            <div className="flex gap-3">
              <button type="button" onClick={onClose} className="flex-1 py-3 bg-gray-100 text-gray-600 rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-gray-200 transition">Cancel</button>
              <button type="submit" disabled={busy || !code.trim()} className="flex-1 py-3 bg-pfuma-green text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-green-700 transition disabled:opacity-50">{busy ? 'Claiming…' : 'Claim Animal'}</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};

// ── TRANSFER TO NEW OWNER (off-platform transfer, seller side) ─────────────
const TransferCard = ({ animal, currentUser }) => {
  const [transfer, setTransfer] = useState(undefined); // undefined = loading, null = none pending
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const res = await fetch(`${API}/animals/${animal.id}/transfer`, { headers: { Authorization: `Bearer ${currentUser?.token}` } });
      if (res.ok) setTransfer(await res.json());
    } catch { setTransfer(null); }
  };

  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [animal.id]);

  const generate = async () => {
    setBusy(true);
    try {
      const res = await fetch(`${API}/animals/${animal.id}/transfer`, { method: 'POST', headers: { Authorization: `Bearer ${currentUser?.token}` } });
      const data = await res.json();
      if (res.ok) setTransfer(data);
      else window.alert(data.error || 'Could not generate a transfer code.');
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusy(false);
  };

  const cancel = async () => {
    setBusy(true);
    try {
      await fetch(`${API}/animals/${animal.id}/transfer`, { method: 'DELETE', headers: { Authorization: `Bearer ${currentUser?.token}` } });
      setTransfer(null);
    } catch { /* offline */ }
    setBusy(false);
  };

  if (animal.marketplaceStatus === 'sold') return null; // already gone — nothing to transfer

  return (
    <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5">
      <div className="flex items-center gap-2 mb-1">
        <Users size={15} className="text-pfuma-green" />
        <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide">Transfer to New Owner</h4>
      </div>
      <Tips className="mb-3" items={[
        'Selling off-platform (cash, in person)? Generate a code and share it with the buyer.',
        'They enter it on their own account to claim this animal, with its full history intact.',
        'Not needed for a Marketplace sale, which transfers automatically.',
      ]} />
      {transfer === undefined ? (
        <p className="text-xs text-gray-400 italic">Checking…</p>
      ) : transfer ? (
        <div className="flex items-center justify-between bg-pfuma-green/5 border border-pfuma-green/20 rounded-xl p-4">
          <div>
            <p className="text-2xl font-bold text-gray-900 tracking-[0.3em]">{transfer.transfer_code}</p>
            <p className="text-xs text-gray-400 font-medium mt-1">Expires {new Date(transfer.expires_at).toLocaleDateString()}</p>
          </div>
          <button onClick={cancel} disabled={busy} className="px-4 py-2 bg-white border-2 border-gray-200 rounded-lg font-bold text-xs uppercase hover:bg-gray-50 transition disabled:opacity-50">Cancel</button>
        </div>
      ) : (
        <button onClick={generate} disabled={busy} className="px-5 py-2.5 bg-gray-800 text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-gray-900 transition disabled:opacity-50">
          {busy ? 'Generating…' : 'Generate Transfer Code'}
        </button>
      )}
    </div>
  );
};

// ── MOVEMENT PERMIT REQUEST (DVS Form V27) ──────────────────────────────────
const EMPTY_PERMIT_FORM = { bulls: '', calves: '', cows: '', oxen: '', steers: '', pigs: '', sheep: '', goats: '', other_count: '', other_description: '', from_district: '', to_district: '', period_days: '7', route_method: '', fee_amount: '', fee_words: '', special_instructions: '' };

export const MovementPermitCard = ({ animal, currentUser }) => {
  const [permits, setPermits] = useState([]);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY_PERMIT_FORM);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (k, v) => setForm(p => ({ ...p, [k]: v }));

  const load = async () => {
    try {
      const res = await fetch(`${API}/movement-permits/mine`, { headers: { Authorization: `Bearer ${currentUser?.token}` } });
      if (res.ok) setPermits((await res.json()).filter(p => p.animal_id === animal.id));
    } catch { /* offline */ }
  };
  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [animal.id]);

  const submit = async (e) => {
    e.preventDefault();
    if (!form.from_district.trim() || !form.to_district.trim() || !form.period_days) return;
    setBusy(true); setError('');
    try {
      const res = await fetch(`${API}/movement-permits`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser?.token}` },
        body: JSON.stringify({ ...form, animal_id: animal.id }),
      });
      const data = await res.json();
      if (!res.ok) { setError(data.error || 'Could not submit request.'); setBusy(false); return; }
      setForm(EMPTY_PERMIT_FORM);
      setShowForm(false);
      await load();
    } catch { setError('Could not reach the PFUMA/INOTHO API.'); }
    setBusy(false);
  };

  const countCls = 'p-2 bg-gray-50 rounded-lg border-2 border-transparent focus:border-pfuma-green outline-none font-semibold text-xs text-center';
  const fieldCls = 'w-full p-2.5 bg-gray-50 rounded-lg border-2 border-transparent focus:border-pfuma-green outline-none font-semibold text-xs';

  return (
    <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5">
      <div className="flex items-center justify-between mb-1">
        <div className="flex items-center gap-2">
          <Truck size={15} className="text-pfuma-green" />
          <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide">Movement Permit (DVS Form V27)</h4>
        </div>
        <button onClick={() => setShowForm(s => !s)} className="text-xs font-bold text-pfuma-green hover:underline uppercase">{showForm ? 'Cancel' : '+ Request'}</button>
      </div>
      <p className="text-xs text-gray-400 font-medium mb-3">Authorization to move livestock between districts — a vet signs before it's valid, same as the paper form.</p>

      {permits.length > 0 && (
        <div className="space-y-2 mb-3">
          {permits.map(p => (
            <div key={p.id} className="flex items-center justify-between bg-gray-50 rounded-xl p-3">
              <div>
                <p className="text-xs font-bold text-gray-800">{p.from_district} → {p.to_district} <span className="text-gray-400 font-medium">· {p.period_days}d</span></p>
                {p.status === 'issued' && <p className="text-xs text-green-600 font-bold mt-0.5">Permit {p.permit_number} · signed by {p.vet_name_block} ({p.vet_rank}) · expires {new Date(p.expires_at).toLocaleDateString()}</p>}
                {p.status === 'pending' && <p className="text-xs text-amber-600 font-bold mt-0.5">Awaiting a vet's signature</p>}
                {p.status === 'rejected' && <p className="text-xs text-red-500 font-bold mt-0.5">Rejected{p.rejection_reason ? `: ${p.rejection_reason}` : ''}</p>}
              </div>
              <span className={`text-xs font-bold px-2 py-1 rounded-full uppercase shrink-0 ${p.status === 'issued' ? 'bg-green-100 text-green-700' : p.status === 'rejected' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-700'}`}>{p.status}</span>
            </div>
          ))}
        </div>
      )}

      {showForm && (
        <form onSubmit={submit} className="space-y-3 border-t border-gray-100 pt-3">
          <div>
            <label className="block text-xs font-bold text-gray-500 uppercase tracking-wide mb-1.5">Number and Description of Animals</label>
            <div className="grid grid-cols-4 gap-1.5">
              {['bulls', 'calves', 'cows', 'oxen', 'steers', 'pigs', 'sheep', 'goats'].map(f => (
                <div key={f}>
                  <input type="number" min="0" placeholder="0" className={countCls + ' w-full'} value={form[f]} onChange={e => set(f, e.target.value)} />
                  <p className="text-xs text-gray-400 font-bold uppercase text-center mt-0.5">{f}</p>
                </div>
              ))}
            </div>
            <div className="grid grid-cols-2 gap-2 mt-2">
              <input type="number" min="0" placeholder="Other (count)" className={fieldCls} value={form.other_count} onChange={e => set('other_count', e.target.value)} />
              <input type="text" placeholder="Other (description)" className={fieldCls} value={form.other_description} onChange={e => set('other_description', e.target.value)} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <input required type="text" placeholder="From district *" className={fieldCls} value={form.from_district} onChange={e => set('from_district', e.target.value)} />
            <input required type="text" placeholder="To district *" className={fieldCls} value={form.to_district} onChange={e => set('to_district', e.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <input required type="number" min="1" placeholder="Period (days) *" className={fieldCls} value={form.period_days} onChange={e => set('period_days', e.target.value)} />
            <input type="text" placeholder="Fee paid (USD)" className={fieldCls} value={form.fee_amount} onChange={e => set('fee_amount', e.target.value)} />
          </div>
          <input type="text" placeholder="Route and method of movement" className={fieldCls} value={form.route_method} onChange={e => set('route_method', e.target.value)} />
          <input type="text" placeholder="Special instructions (optional)" className={fieldCls} value={form.special_instructions} onChange={e => set('special_instructions', e.target.value)} />
          {error && <p className="text-xs text-red-500 font-bold">{error}</p>}
          <button type="submit" disabled={busy} className="w-full py-2.5 bg-gray-800 text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-gray-900 transition disabled:opacity-50">
            {busy ? 'Submitting…' : 'Submit Request'}
          </button>
        </form>
      )}
    </div>
  );
};

// ── MAIN COMPONENT ─────────────────────────────────────────────────────────
const AnimalProfile = ({ animals, onAddAnimal, onAddAnimalPhotos, auditLog, onListAnimal, currentUser, onAnimalsChanged }) => {
  const [selectedAnimalId, setSelectedAnimalId] = useState(null);
  const [isRegistering,    setIsRegistering]    = useState(false);
  const [isPassportOpen,   setIsPassportOpen]   = useState(false);
  const [isClaiming,       setIsClaiming]       = useState(false);
  const [herdTool,         setHerdTool]         = useState(null); // 'record' | 'import'
  const [showing,          setShowing]          = useState(60);   // cards drawn; a herd of 1,000 would freeze a phone
  const [activeTab,        setActiveTab]        = useState('lifecycle');
  const [uploadingPhotos,  setUploadingPhotos]  = useState(false);
  const [lightboxIndex,    setLightboxIndex]    = useState(null); // null = closed
  // Registry filters. A smallholder with 5 animals never needs these, but a
  // commercial herd of 200 is unusable without them — so the bar only
  // appears once there are enough animals for scanning to be a real problem.
  const [query,       setQuery]       = useState('');
  const [speciesFilt, setSpeciesFilt] = useState('All species');
  const [marketFilt,  setMarketFilt]  = useState('All statuses');

  const handleAddPhotos = async (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = '';
    if (!files.length || !onAddAnimalPhotos || !selectedAnimalId) return;
    setUploadingPhotos(true);
    const result = await onAddAnimalPhotos(selectedAnimalId, files);
    setUploadingPhotos(false);
    if (result && !result.ok) alert(result.error || 'Could not add photos — try again.');
    else if (result?.error) alert(result.error); // partial failure — some uploaded, some didn't
  };

  const selectedAnimal = animals.find(a => a.id === selectedAnimalId);

  const handleRegister = async (data, photoFiles) => {
    const result = await onAddAnimal(data, photoFiles);
    if (result?.ok) setIsRegistering(false);
    return result;
  };

  // Registration form
  if (isRegistering) return <RegistrationForm onSubmit={handleRegister} onCancel={() => setIsRegistering(false)} />;

  // Detail view
  if (selectedAnimal) {
    const animalLogs = auditLog.filter(l => l.animalId === selectedAnimal.id);
    return (
      <div className="p-6 bg-gray-50 min-h-full space-y-5 text-left">
        {/* Back */}
        <button onClick={() => { setSelectedAnimalId(null); setActiveTab('lifecycle'); setLightboxIndex(null); }} className="flex items-center gap-1.5 text-pfuma-green font-bold text-xs uppercase tracking-wide hover:underline">
          <ArrowLeft size={14} /> Back to Herd
        </button>

        {/* Hero card */}
        <div className="bg-white rounded-2xl shadow-xl overflow-hidden border border-gray-100 flex flex-col md:flex-row" style={{ minHeight: 280 }}>
          <div className="w-full md:w-2/5 relative cursor-zoom-in bg-gray-900" style={{ minHeight: 220 }} onClick={() => setLightboxIndex(0)}>
            {/* object-contain, not object-cover — a cover crop was cutting
                animals out of frame on anything but a square photo; farmers
                want the whole animal visible without having to click through
                to the lightbox to see it. */}
            <img src={selectedAnimal.imageUrl} className="w-full h-full object-contain absolute inset-0" alt={selectedAnimal.name} />
            <div className="absolute inset-0 bg-gradient-to-t from-black/70 via-black/20 to-transparent flex flex-col justify-end p-8">
              <h1 className="text-4xl font-bold text-white leading-none mb-2">{selectedAnimal.name}</h1>
              <div className="flex items-center gap-2 flex-wrap">
                <span className={`text-xs font-bold px-2.5 py-1 rounded-full uppercase ${SPECIES_COLORS[selectedAnimal.species] || 'bg-gray-100 text-gray-700'}`}>{selectedAnimal.species}</span>
                <span className="text-xs font-bold text-white/60 uppercase tracking-wide">{selectedAnimal.breed}</span>
              </div>
            </div>
          </div>
          <div className="flex-1 p-8 flex flex-col">
            <div className="flex justify-between items-start mb-6">
              <div>
                <p className="text-xs font-bold text-gray-400 uppercase tracking-wide mb-0.5">Ear Tag</p>
                <h2 className="text-2xl font-bold text-gray-900">#{selectedAnimal.tagId || '—'}</h2>
              </div>
              <button
                onClick={() => setIsPassportOpen(true)}
                className="flex items-center gap-2 px-5 py-2.5 bg-yellow-400 text-gray-900 rounded-xl font-bold text-xs uppercase tracking-wide shadow-lg hover:bg-yellow-300 transition"
              >
                <ShieldCheck size={14} /> Open Passport
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-6">
              <div className="bg-gray-50 p-4 rounded-2xl border border-gray-100">
                <p className="text-xs font-bold text-gray-400 uppercase mb-1">Age</p>
                <p className="text-lg font-bold text-gray-900">{selectedAnimal.age}</p>
              </div>
              <div className="bg-gray-50 p-4 rounded-2xl border border-gray-100">
                <p className="text-xs font-bold text-gray-400 uppercase mb-1">Weight</p>
                <p className="text-lg font-bold text-gray-900">{selectedAnimal.currentWeight} kg</p>
              </div>
              {selectedAnimal.marketplaceStatus === 'sold' ? (
                <div className="p-4 rounded-2xl border-2 text-left bg-red-50 border-red-300">
                  <p className="text-xs font-bold text-gray-400 uppercase mb-1">Market</p>
                  <p className="text-sm font-bold text-red-600">SOLD</p>
                  <p className="text-xs text-gray-400 font-medium mt-0.5">Cannot be listed again</p>
                </div>
              ) : selectedAnimal.marketplaceStatus === 'pending_clearance' ? (
                <div className="p-4 rounded-2xl border-2 text-left bg-amber-50 border-amber-300">
                  <p className="text-xs font-bold text-gray-400 uppercase mb-1">Market</p>
                  <p className="text-sm font-bold text-amber-600">Awaiting Clearance</p>
                  <p className="text-xs text-gray-400 font-medium mt-0.5">Not visible until Police clear it</p>
                </div>
              ) : selectedAnimal.marketplaceStatus === 'available' ? (
                <div className="p-4 rounded-2xl border-2 text-left bg-green-50 border-green-300">
                  <p className="text-xs font-bold text-gray-400 uppercase mb-1">Market</p>
                  <p className="text-sm font-bold text-pfuma-green">Live on Marketplace</p>
                  <p className="text-xs text-gray-400 font-medium mt-0.5">Cleared by Police</p>
                </div>
              ) : (
                <button
                  onClick={() => onListAnimal && onListAnimal(selectedAnimal.id)}
                  className="p-4 rounded-2xl border-2 text-left transition hover:scale-105 bg-gray-50 border-gray-100 hover:border-pfuma-green"
                >
                  <p className="text-xs font-bold text-gray-400 uppercase mb-1">Market</p>
                  <p className="text-sm font-bold text-pfuma-green">Not Listed</p>
                  <p className="text-xs text-gray-400 font-medium mt-0.5">Tap to list on Marketplace</p>
                </button>
              )}
            </div>

            {selectedAnimal.collar && !selectedAnimal.collar.is_demo && (
              <div className="bg-gray-50 p-4 rounded-2xl border border-gray-100 mb-6" data-testid="animal-collar">
                <p className="text-xs font-bold text-gray-400 uppercase mb-2">GPS collar {selectedAnimal.collar.serial}
                  {selectedAnimal.collar.paused ? <span className="ml-2 normal-case text-slate-600">· tracking paused</span> : null}
                  {selectedAnimal.collar.switched_off ? <span className="ml-2 normal-case text-red-700">· switched off</span> : null}</p>
                <BatteryGauge size="lg" pct={selectedAnimal.collar.battery_pct} volts={selectedAnimal.collar.battery_v}
                  level={selectedAnimal.collar.battery_level} seenAgo={selectedAnimal.collar.seen_ago} />
              </div>
            )}

            {/* Valuation */}
            <div className="bg-pfuma-green/5 border border-pfuma-green/20 rounded-2xl px-4 py-3 flex items-center justify-between mt-auto">
              <div>
                <p className="text-xs font-bold text-pfuma-green uppercase">Estimated Value</p>
                <p className="text-xs text-gray-500 font-medium">Weight + species + {animalLogs.length} health record{animalLogs.length !== 1 ? 's' : ''}</p>
              </div>
              <p className="text-2xl font-bold text-gray-900">USD ${calculateValue(selectedAnimal, auditLog)}</p>
            </div>
          </div>
        </div>

        {/* Photo gallery — every picture of this animal, shown together on
            listings/marketplace once it's for sale */}
        <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5">
          <h4 className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-3">
            Photos {selectedAnimal.photos?.length > 1 ? `(${selectedAnimal.photos.length})` : ''}
          </h4>
          <div className="flex flex-wrap gap-3">
            {(selectedAnimal.photos || []).map((url, i) => (
              <button key={url + i} type="button" onClick={() => setLightboxIndex(i)}
                className="w-20 h-20 rounded-2xl overflow-hidden bg-gray-100 shrink-0 cursor-zoom-in">
                <img src={url} alt={`${selectedAnimal.name} ${i + 1}`} className="w-full h-full object-cover" />
              </button>
            ))}
            <label htmlFor="add-more-photos" className={`w-20 h-20 rounded-2xl bg-gray-50 border-2 border-dashed border-gray-200 flex flex-col items-center justify-center shrink-0 transition ${uploadingPhotos ? 'opacity-50' : 'cursor-pointer hover:border-pfuma-green'}`}>
              <Camera size={18} className="text-gray-300" />
              <span className="text-xs font-bold text-pfuma-green mt-1">{uploadingPhotos ? 'Adding…' : 'Add'}</span>
            </label>
            <input id="add-more-photos" type="file" accept="image/*" multiple className="hidden" disabled={uploadingPhotos} onChange={handleAddPhotos} />
          </div>
        </div>

        {lightboxIndex !== null && (
          <Lightbox
            photos={selectedAnimal.photos || []} index={lightboxIndex}
            onIndexChange={setLightboxIndex} onClose={() => setLightboxIndex(null)}
            alt={selectedAnimal.name}
          />
        )}

        {currentUser?.role === 'Farmer' && (
          <StolenCard animal={selectedAnimal} currentUser={currentUser} onChanged={() => onAnimalsChanged && onAnimalsChanged()} />
        )}
        <TransferCard animal={selectedAnimal} currentUser={currentUser} />
        <MovementPermitCard animal={selectedAnimal} currentUser={currentUser} />

        {/* Tabs */}
        <div className="bg-white border border-gray-100 rounded-2xl shadow-sm overflow-hidden">
          <div className="flex border-b border-gray-100">
            {[
              { id: 'lifecycle', label: 'Lifecycle',        desc: 'Everything recorded for this animal, in date order' },
              { id: 'history',   label: 'Health Events',    desc: 'All recorded treatments, vaccines, and diagnostics' },
              { id: 'growth',    label: 'Weight Growth',    desc: 'Weight trend since birth' },
            ].map(t => (
              <button
                key={t.id}
                onClick={() => setActiveTab(t.id)}
                className={`flex-1 px-6 py-4 text-left transition ${activeTab === t.id ? 'border-b-2 border-pfuma-green bg-green-50/50' : 'hover:bg-gray-50'}`}
              >
                <p className={`text-xs font-bold uppercase tracking-wide ${activeTab === t.id ? 'text-pfuma-green' : 'text-gray-500'}`}>{t.label}</p>
                <p className="text-xs text-gray-400 font-medium mt-0.5">{t.desc}</p>
              </button>
            ))}
          </div>

          <div className="p-6">
            {activeTab === 'lifecycle' ? (
              <LifecycleTimeline animalId={selectedAnimal.id} currentUser={currentUser} />
            ) : activeTab === 'history' ? (
              animalLogs.length === 0 ? (
                <div className="text-center py-12">
                  <ShieldCheck size={32} className="mx-auto text-gray-200 mb-3" />
                  <p className="text-sm font-bold text-gray-400">No health events recorded yet</p>
                  <p className="text-xs text-gray-300 font-medium mt-1">Events appear here when you administer medicine, complete vaccinations, or run a diagnosis.</p>
                </div>
              ) : (
                <div className="space-y-3">
                  {animalLogs.map(log => (
                    <div key={log.id} className="flex items-center gap-4 p-4 bg-gray-50 rounded-2xl border border-transparent hover:border-pfuma-green/20 transition">
                      <div className="w-10 h-10 bg-white rounded-xl flex items-center justify-center text-pfuma-green shadow-sm shrink-0">
                        <ShieldCheck size={20} />
                      </div>
                      <div className="flex-1">
                        <p className="font-bold text-gray-800 text-sm">{log.action}</p>
                        <p className="text-xs text-gray-400 font-bold uppercase tracking-wide mt-0.5">{log.date}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )
            ) : (
              <div>
                <div className="flex items-center gap-2 mb-4">
                  <TrendingUp size={16} className="text-pfuma-green" />
                  <h4 className="text-sm font-bold text-gray-800">Weight Over Time (kg)</h4>
                  <span className="text-xs text-gray-400 font-medium">— shows growth from birth to current weight</span>
                </div>
                {(!selectedAnimal.weightHistory || selectedAnimal.weightHistory.length < 2) ? (
                  <div className="h-52 flex items-center justify-center text-gray-300 text-sm font-medium italic">Not enough weight data yet.</div>
                ) : (
                  <div className="h-52">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={selectedAnimal.weightHistory} margin={{ top: 5, right: 5, bottom: 0, left: -10 }}>
                        <defs>
                          <linearGradient id="wGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%"  stopColor="#7A3F0B" stopOpacity={0.3} />
                            <stop offset="95%" stopColor="#7A3F0B" stopOpacity={0} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#EFE8DD" />
                        <XAxis dataKey="month" fontSize={11} fontWeight="bold" stroke="#CBBFAD" tickLine={false} />
                        <YAxis fontSize={11} fontWeight="bold" stroke="#CBBFAD" tickLine={false} />
                        <Tooltip contentStyle={{ borderRadius: 12, border: 'none', boxShadow: '0 4px 20px rgba(0,0,0,0.08)', fontSize: 12, fontWeight: 700 }} formatter={v => [`${v} kg`, 'Weight']} />
                        <Area type="monotone" dataKey="weight" stroke="#7A3F0B" fill="url(#wGrad)" strokeWidth={3} dot={{ fill: '#7A3F0B', r: 4 }} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {isPassportOpen && <HealthPassport animal={selectedAnimal} auditLog={auditLog} currentUser={currentUser} onClose={() => setIsPassportOpen(false)} />}
      </div>
    );
  }

  // ── LIST VIEW ─────────────────────────────────────────────────────────────
  const marketRates  = getMarketRates();
  // Herd Value means the herd you currently have — a sold animal's value
  // belongs to its buyer now, even though it still appears (correctly) in
  // the list below, split into its own "sold" section for record-keeping.
  const totalValue   = animals
    .filter(a => a.marketplaceStatus !== 'sold')
    .reduce((acc, a) => acc + a.currentWeight * (marketRates[a.species] ?? marketRates.Cattle ?? LIVESTOCK_PRICE_PER_KG_USD.Cattle), 0);
  const forSaleCount = animals.filter(a => a.marketplaceStatus === 'pending_clearance' || a.marketplaceStatus === 'available').length;
  const soldCount    = animals.filter(a => a.marketplaceStatus === 'sold').length;
  const speciesCounts = ['Cattle', 'Goat', 'Sheep', 'Pig'].map(s => ({ s, n: animals.filter(a => a.species === s).length })).filter(x => x.n > 0);
  // Sold animals are kept for record-keeping but split into their own
  // section, well away from the active herd — they can't be listed again
  // and shouldn't be mistaken for stock still available to sell.
  // Search matches the fields a farmer actually knows an animal by: its
  // name, its ear tag, and its breed.
  const q = query.trim().toLowerCase();
  const matches = (a) => {
    if (q && ![a.name, a.tagId, a.rfid, a.breed].some(v => String(v || '').toLowerCase().includes(q))) return false;
    if (speciesFilt !== 'All species' && a.species !== speciesFilt) return false;
    if (marketFilt === 'On marketplace'      && a.marketplaceStatus !== 'available') return false;
    if (marketFilt === 'Awaiting clearance'  && a.marketplaceStatus !== 'pending_clearance') return false;
    if (marketFilt === 'Not listed'          && a.marketplaceStatus) return false;
    return true;
  };
  const filtered      = animals.filter(matches);
  const activeAnimals = filtered.filter(a => a.marketplaceStatus !== 'sold');
  const soldAnimals   = filtered.filter(a => a.marketplaceStatus === 'sold');
  const isFarmer      = currentUser?.role === 'Farmer';
  const isFiltering   = Boolean(q) || speciesFilt !== 'All species' || marketFilt !== 'All statuses';
  // Only species actually present are offered — an empty "Sheep" filter is
  // a dead end, not a feature.
  const speciesPresent = ['Cattle', 'Goat', 'Sheep', 'Pig'].filter(s => animals.some(a => a.species === s));

  // One animal, as a row in the registry. The photograph is the anchor —
  // a farmer recognises the animal before they read the tag — so an animal
  // with no uploaded photo falls back to its species rather than to a
  // generated initials avatar, which told the reader nothing at all.
  const renderAnimalCard = (a, { sold = false } = {}) => {
    const logs = auditLog.filter(l => l.animalId === a.id).length;
    const marketLabel = {
      sold: 'Sold',
      pending_clearance: 'Awaiting clearance',
      available: 'On marketplace',
    }[a.marketplaceStatus];
    const marketTone = {
      sold: 'neutral',
      pending_clearance: 'review',
      available: 'trade',
    }[a.marketplaceStatus];

    return (
      <button
        key={a.id}
        onClick={() => setSelectedAnimalId(a.id)}
        className={`w-full group rounded-2xl flex items-stretch gap-0 text-left overflow-hidden border pf-lift ${
          sold
            ? 'bg-ivory border-bark-500/10 opacity-75 hover:opacity-100'
            : 'bg-white border-bark-500/10'
        }`}
      >
        <div className={`w-28 sm:w-36 shrink-0 self-stretch overflow-hidden pf-zoom ${sold ? 'grayscale' : ''}`}>
          <img
            src={a.imageUrl || speciesPhoto(a.species, { w: 320, q: 68 })}
            className="w-full h-full min-h-[7rem] pf-photo"
            alt={a.name}
            loading="lazy"
          />
        </div>

        <div className="flex-1 min-w-0 p-4 sm:p-5 flex items-center gap-4">
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 flex-wrap mb-2">
              <span data-tabular className="text-[0.6875rem] font-bold text-bark-600 bg-cream px-2 py-0.5 rounded tracking-wide">
                {a.tagId || (a.rfid ? `RFID ${a.rfid}` : 'No tag')}
              </span>
              <span className="text-[0.6875rem] font-semibold text-gray-500">{a.species}</span>
              {marketLabel && <StatusBadge status={marketLabel} tone={marketTone} size="sm" />}
              {a.collar && !a.collar.is_demo && (
                <span className="inline-flex items-center gap-1.5 text-[0.6875rem] font-semibold text-gray-600 bg-gray-50 border border-gray-200 rounded px-1.5 py-0.5" data-testid="herd-collar">
                  GPS collar{a.collar.paused ? ' · paused' : a.collar.switched_off ? ' · off' : ''}
                  <BatteryGauge pct={a.collar.battery_pct} volts={null} level={a.collar.battery_level} seenAgo={a.collar.seen_ago} />
                </span>
              )}
            </div>

            <h4 className="pf-display text-lg text-gray-900 truncate">{a.name}</h4>

            <div className="flex items-center gap-2 mt-1.5 flex-wrap text-xs text-gray-500 font-medium">
              <span>{a.breed || 'Unknown breed'}</span>
              <span className="text-gray-300" aria-hidden="true">·</span>
              <span data-tabular>{a.age}</span>
              <span className="text-gray-300" aria-hidden="true">·</span>
              <span data-tabular>{Number(a.currentWeight) > 0 ? `${a.currentWeight} kg` : 'Not weighed'}</span>
              {logs > 0 && (
                <>
                  <span className="text-gray-300" aria-hidden="true">·</span>
                  <span className="text-bark-500 font-semibold">{logs} health record{logs !== 1 ? 's' : ''}</span>
                </>
              )}
            </div>
          </div>

          <div className="text-right shrink-0 hidden sm:block">
            <p className="text-[0.6875rem] text-gray-500 font-semibold uppercase tracking-[0.1em]">Est. value</p>
            <p data-tabular className="pf-display text-lg text-gray-900 mt-1">{Number(a.currentWeight) > 0 ? `$${calculateValue(a, auditLog)}` : '–'}</p>
          </div>
          <ChevronRight size={18} className="text-gray-300 group-hover:text-bark-500 group-hover:translate-x-0.5 transition-all shrink-0" aria-hidden="true" />
        </div>
      </button>
    );
  };

  return (
    <div className="bg-ivory min-h-full text-left">

      {/* ── REGISTRY HERO ── */}
      <Hero
        size="sm"
        image={photo('cattleField', { w: 1800, q: 74 })}
        eyebrow="Herd registry · identity management"
        title={`Your herd — ${animals.length} animal${animals.length !== 1 ? 's' : ''}`}
        sub="Every animal carries a digital identity: ear tag, breed, birth date, weight history, and a certified Health Passport you can print for trade and movement permits."
        aside={animals.length > 0 && (
          <div className="flex gap-8">
            {[
              { v: animals.length, l: 'Animals' },
              { v: `$${(totalValue / 1000).toFixed(1)}k`, l: 'Est. value' },
              forSaleCount > 0 && { v: forSaleCount, l: 'On marketplace' },
              soldCount > 0 && { v: soldCount, l: 'Sold' },
            ].filter(Boolean).map(s => (
              <div key={s.l}>
                <p data-tabular className="pf-display text-3xl text-white">{s.v}</p>
                <p className="text-[0.6875rem] font-semibold uppercase tracking-[0.1em] text-white/60 mt-1.5">{s.l}</p>
              </div>
            ))}
          </div>
        )}
      />

      <div className="p-6 xl:p-8 flex gap-6">
        {/* Animal list */}
        <div className="flex-1 space-y-4 min-w-0">
          <div className="flex justify-between items-center gap-4 flex-wrap">
            <h3 className="pf-display text-lg text-gray-900">
              {animals.length === 0
                ? 'No animals registered yet'
                : `${activeAnimals.length} active animal${activeAnimals.length !== 1 ? 's' : ''}`}
              {isFiltering && animals.length > 0 && (
                <span className="text-sm font-medium text-gray-500 ml-2 tracking-normal">of {animals.length}</span>
              )}
            </h3>
            <div className="flex flex-wrap gap-2.5">
              {isFarmer && activeAnimals.length > 1 && <Button variant="secondary" onClick={() => setHerdTool('record')}>{unsentJob(currentUser?.id) ? '1 job not sent' : 'Record for many'}</Button>}
              {isFarmer && <Button variant="secondary" onClick={() => setHerdTool('import')}>Import herd</Button>}
              <Button variant="secondary" icon={Users} onClick={() => setIsClaiming(true)}>Claim animal</Button>
              <Button icon={PlusCircle} onClick={() => setIsRegistering(true)}>Add animal</Button>
            </div>
          </div>

          {/* Search & filters — appear once a herd is big enough to need
              them. Scrolls sideways on a phone rather than stacking into a
              tall block that pushes the animals off-screen. */}
          {animals.length > 4 && (
            <FilterBar>
              <SearchInput
                value={query}
                onChange={e => setQuery(e.target.value)}
                placeholder="Search by name, ear tag or breed"
                aria-label="Search your herd"
              />
              {speciesPresent.length > 1 && (
                <FilterSelect
                  label="Filter by species"
                  value={speciesFilt}
                  onChange={e => setSpeciesFilt(e.target.value)}
                  options={['All species', ...speciesPresent]}
                  className="shrink-0"
                />
              )}
              <FilterSelect
                label="Filter by market status"
                value={marketFilt}
                onChange={e => setMarketFilt(e.target.value)}
                options={['All statuses', 'On marketplace', 'Awaiting clearance', 'Not listed']}
                className="shrink-0"
              />
              {isFiltering && (
                <button
                  onClick={() => { setQuery(''); setSpeciesFilt('All species'); setMarketFilt('All statuses'); }}
                  className="shrink-0 text-sm font-semibold text-bark-500 hover:text-bark-700 px-2 whitespace-nowrap"
                >
                  Clear
                </button>
              )}
            </FilterBar>
          )}

          {herdTool === 'record' && <GroupRecord animals={animals} userId={currentUser?.id} token={currentUser?.token} onClose={() => setHerdTool(null)} onSaved={onAnimalsChanged} />}
          {herdTool === 'import' && <ImportHerd token={currentUser?.token} onClose={() => setHerdTool(null)} onSaved={onAnimalsChanged} />}
          {isClaiming && (
            <ClaimAnimalModal
              currentUser={currentUser}
              onClose={() => setIsClaiming(false)}
              onClaimed={() => onAnimalsChanged && onAnimalsChanged()}
            />
          )}

          {animals.length === 0 ? (
            <div className="bg-white rounded-2xl border border-bark-500/10 overflow-hidden">
              <div className="h-40 overflow-hidden">
                <img src={photo('cattleGolden', { w: 900, q: 68 })} alt="" className="w-full h-full pf-photo" />
              </div>
              <EmptyState
                icon={Users}
                title="Your herd is empty"
                sub="Register your first animal to start tracking its health, weight and vaccinations — and to build the Health Passport buyers ask for."
                action={<Button icon={PlusCircle} onClick={() => setIsRegistering(true)}>Register first animal</Button>}
              />
            </div>
          ) : (
            <>
              {activeAnimals.length === 0 ? (
                <div className="bg-white rounded-2xl border border-bark-500/10">
                  {isFiltering ? (
                    <EmptyState
                      icon={Users}
                      title="No animals match those filters"
                      sub="Try a different search term, species or market status."
                      action={
                        <Button variant="secondary" onClick={() => { setQuery(''); setSpeciesFilt('All species'); setMarketFilt('All statuses'); }}>
                          Clear filters
                        </Button>
                      }
                    />
                  ) : (
                    <EmptyState
                      icon={Users}
                      title="Every registered animal has been sold"
                      sub="Register a new animal to keep growing your herd."
                      action={<Button icon={PlusCircle} onClick={() => setIsRegistering(true)}>Add animal</Button>}
                    />
                  )}
                </div>
              ) : (
                <>
                  {activeAnimals.slice(0, showing).map(a => renderAnimalCard(a))}
                  {activeAnimals.length > showing && (
                    <Button variant="secondary" className="w-full" onClick={() => setShowing(n => n + 60)}>Show more ({activeAnimals.length - showing} left)</Button>
                  )}
                </>
              )}

              {soldAnimals.length > 0 && (
                <div className="pt-4">
                  <div className="flex items-baseline gap-3 mb-4 flex-wrap">
                    <h3 className="pf-display text-base text-gray-900">
                      Sold — {soldAnimals.length} animal{soldAnimals.length !== 1 ? 's' : ''}
                    </h3>
                    <span className="text-xs text-gray-500 font-medium">Kept for record-keeping · cannot be listed again</span>
                  </div>
                  <div className="space-y-4">
                    {soldAnimals.map(a => renderAnimalCard(a, { sold: true }))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {/* Right sidebar */}
        {animals.length > 0 && (
          <div className="w-72 shrink-0 space-y-5 hidden xl:block">
            {/* Herd breakdown */}
            <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
              <div className="flex items-center gap-2 mb-4">
                <BarChart2 size={16} className="text-pfuma-green" />
                <h4 className="text-sm font-bold text-gray-800">Herd Breakdown</h4>
              </div>
              <p className="text-xs text-gray-400 font-medium mb-4">Species distribution across your registered animals.</p>
              <div className="space-y-3.5">
                {speciesCounts.map(({ s, n }) => {
                  const pct = animals.length > 0 ? (n / animals.length) * 100 : 0;
                  return (
                    <div key={s}>
                      <div className="flex justify-between items-center mb-1">
                        <span className="text-xs font-bold text-gray-600">{s}</span>
                        <span className="text-xs font-bold text-gray-800">{n}</span>
                      </div>
                      <div className="w-full h-2 bg-gray-100 rounded-full overflow-hidden">
                        <div className="bg-pfuma-green h-full rounded-full transition-all duration-500" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* How-to tips, folded away (were two always-open boxes) */}
            <Tips items={[
              'Health Passport: open any animal\'s profile and tap "Open Passport" to generate the certified health document needed for movement permits and sales.',
              ...(forSaleCount === 0 ? ['Marketplace: open an animal\'s profile and tap "Not Listed" under Market to start a listing. It stays hidden until Police clear the sale.'] : []),
            ]} />
          </div>
        )}
      </div>
    </div>
  );
};

export default AnimalProfile;
