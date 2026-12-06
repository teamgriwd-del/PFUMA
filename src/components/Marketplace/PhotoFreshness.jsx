// How fresh a listing's photos are (backend/listing_photos.py): buyers see the
// photo date and a warning after 30 days; the seller gets "Update photos" and
// is told when the listing will be, or has been, hidden (45 days).
import React, { useRef, useState } from 'react';
import { Camera, AlertTriangle } from 'lucide-react';
import { API } from '../../config';

const LIVE = ['available', 'pending_clearance'];
const ago = (d) => (d === 0 ? 'today' : d === 1 ? 'yesterday' : `${d} days ago`);

export default function PhotoFreshness({ listing, currentUser, onUpdated }) {
  const input = useRef(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  if (listing.photo_age_days == null) return null;
  const mine = listing.user_id === currentUser?.id;
  const live = LIVE.includes(listing.status);
  const age = listing.photo_age_days;

  const upload = async (files) => {
    if (!files?.length) return;
    setBusy(true); setMsg('');
    try {
      const fd = new FormData();
      [...files].slice(0, 6).forEach(f => fd.append('photos', f));
      const r = await fetch(`${API}/listings/${listing.id}/photos`, {
        method: 'POST', headers: { Authorization: `Bearer ${currentUser.token}` }, body: fd,
      });
      const d = await r.json().catch(() => ({}));
      setMsg(r.ok ? d.message : (d.error || 'Could not upload the photos'));
      if (r.ok && onUpdated) onUpdated();
    } catch { setMsg('Could not reach PFUMA'); } finally { setBusy(false); if (input.current) input.current.value = ''; }
  };

  if (!mine) {
    return listing.photos_stale ? (
      <p className="mt-3 flex items-center gap-1.5 text-xs font-semibold text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5" data-testid="photo-age">
        <AlertTriangle size={12} className="shrink-0" />Photos are over a month old ({age} days). Ask the seller for a new one.
      </p>
    ) : (
      <p className="mt-3 flex items-center gap-1.5 text-xs text-gray-500" data-testid="photo-age"><Camera size={11} className="shrink-0" />Photos updated {ago(age)}</p>
    );
  }
  if (!live) return null;
  const tone = listing.photos_hidden ? 'bg-red-50 border-red-200 text-red-800'
    : listing.photos_stale ? 'bg-amber-50 border-amber-200 text-amber-900' : 'bg-gray-50 border-gray-200 text-gray-600';
  return (
    <div className={`mt-3 rounded-lg border px-2.5 py-2 text-xs ${tone}`} data-testid="photo-freshness">
      <p className="font-semibold">
        {listing.photos_hidden ? `Hidden from buyers: photos are ${age} days old. Add a new photo to show it again.`
          : listing.photos_stale ? `Photos are ${age} days old. Buyers see a warning; add a new photo within ${listing.photo_days_left} days or it's hidden.`
            : `Photos updated ${ago(age)}. Add new ones at least once a month.`}
      </p>
      <input ref={input} type="file" accept="image/*" multiple className="hidden" onChange={e => upload(e.target.files)} aria-label="New listing photos" />
      <button onClick={() => input.current?.click()} disabled={busy}
        className="mt-1.5 inline-flex items-center gap-1.5 px-3 py-1.5 bg-gray-800 text-white rounded-lg font-bold uppercase disabled:opacity-50">
        <Camera size={12} />{busy ? 'Uploading…' : 'Update photos'}</button>
      {msg && <p className="mt-1 font-semibold">{msg}</p>}
    </div>
  );
}
