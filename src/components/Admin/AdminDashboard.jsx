import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  ShieldCheck, Users, TrendingUp, Activity, LogOut, Search,
  CheckCircle, XCircle, ShoppingCart, AlertTriangle, Handshake, Package,
  Ban, RotateCcw, Satellite, Navigation, Crosshair, Thermometer, Heart,
  BatteryMedium, Play, Pause, RadioTower, Target, Save, Trash2,
  Upload, Database, FileSpreadsheet, UserPlus, Eye, X, MapPin, Calendar, Shield, DollarSign, Tag, RefreshCw, Key, Crown, Star, EyeOff,
  LayoutDashboard, Store, BarChart3, Wrench, ChevronRight, Clock, Info, Inbox, Menu,
} from 'lucide-react';
import { ResponsiveContainer, AreaChart, Area, BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts';

import { Tips } from '../ui';
import { API } from '../../config';
import CollarsAdminTab from './CollarsAdminTab';
import UserDetailModal, { DetailRow } from '../UserDetailModal';
import { Badge, RowMenu, ActionButton, SearchBox, Select, TableFrame, Th, Td, MobileRow, fmtDate, fmtDateTime } from './adminTable';

const StatCard = ({ label, value, icon: Icon, color }) => (
  <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
    <div className="flex justify-between items-start mb-2">
      <p className="text-xs font-bold text-gray-400 uppercase tracking-wide">{label}</p>
      <Icon size={16} className={color} />
    </div>
    <p className="text-2xl font-bold text-gray-900">{value}</p>
  </div>
);

const UsersTab = ({ currentUser, initialFilter = {} }) => {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [roleFilter, setRoleFilter] = useState(initialFilter.role || '');
  const [verFilter, setVerFilter] = useState(initialFilter.verification || '');
  const [busyId, setBusyId] = useState(null);
  const [viewingUser, setViewingUser] = useState(null);
  const [loadError, setLoadError] = useState(false);
  // Police nominations whose details the admin has opened this session.
  const [reviewed, setReviewed] = useState(() => new Set());

  const load = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams();
    if (search) params.set('q', search);
    if (roleFilter) params.set('role', roleFilter);
    if (verFilter) params.set('verification_status', verFilter);
    try {
      const res = await fetch(`${API}/admin/users?${params}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (!res.ok) throw new Error();
      setUsers(await res.json());
      setLoadError(false);
    } catch { setLoadError(true); }
    setLoading(false);
  }, [currentUser.token, search, roleFilter, verFilter]);

  useEffect(() => { load(); }, [load]);

  const resolve = async (id, verification_status) => {
    setBusyId(id);
    try {
      await fetch(`${API}/verifications/${id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ verification_status }),
      });
      await load();
    } catch { /* offline */ }
    setBusyId(null);
  };

  const setAccountStatus = async (id, status) => {
    let reason;
    if (status === 'suspended') {
      reason = window.prompt('Reason for suspension (shown to the user, optional):') || '';
    }
    setBusyId(id);
    try {
      await fetch(`${API}/admin/users/${id}/status`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ status, reason }),
      });
      await load();
    } catch { /* offline */ }
    setBusyId(null);
  };

  const verifyNextOfKin = async (id) => {
    setBusyId(id);
    try {
      await fetch(`${API}/admin/users/${id}/next-of-kin-verify`, {
        method: 'PATCH', headers: { Authorization: `Bearer ${currentUser.token}` },
      });
      await load();
    } catch { /* offline */ }
    setBusyId(null);
  };

  const deleteUser = async (u) => {
    // Permanent and cascading (their animals, listings, health records —
    // everything) — suspend is the reversible option for a scammer/abuse
    // case where the record still has value. This is only for junk/
    // duplicate/test signups, so make sure that's actually what's happening.
    const confirmed = window.confirm(
      `Permanently delete ${u.full_name}'s ${u.role} account?\n\nThis cannot be undone — it also deletes everything tied to it: animals, marketplace listings, health records, messages, and more.\n\nOnly do this for a junk, duplicate, or test signup. For a scammer or abusive user, Suspend instead so the record is preserved.`
    );
    if (!confirmed) return;
    setBusyId(u.id);
    try {
      const res = await fetch(`${API}/admin/users/${u.id}`, {
        method: 'DELETE', headers: { Authorization: `Bearer ${currentUser.token}` },
      });
      if (res.ok) await load();
      else { const data = await res.json().catch(() => ({})); window.alert(data.error || 'Could not delete this account.'); }
    } catch { /* offline */ }
    setBusyId(null);
  };

  // No email/SMS sending is wired up, so there's no self-service "forgot
  // password" — this is how a locked-out user actually gets back in:
  // Admin sets a new password and relays it out of band. Leaving the
  // prompt blank auto-generates one so nobody has to invent a "secure
  // enough" password by hand.
  const resetPassword = async (u) => {
    const custom = window.prompt(`New password for ${u.full_name} (8+ characters, or leave blank to auto-generate one):`);
    if (custom === null) return;
    setBusyId(u.id);
    try {
      const res = await fetch(`${API}/admin/users/${u.id}/password`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ new_password: custom }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { window.alert(data.error || 'Could not reset this password.'); return; }
      window.alert(data.new_password
        ? `New password for ${u.full_name}: ${data.new_password}\n\nShare this with them directly — it won't be shown again.`
        : `Password updated for ${u.full_name}.`);
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  // Promotes/demotes a Vet or Police account between region-scoped
  // ('field') and nationwide ('national') read access — a real chief/DVS
  // head/senior ZRP command, who is also who verifies an outbreak report
  // before it broadcasts to farmers. Deliberately Admin-only.
  const setOfficerTier = async (u, tier) => {
    setBusyId(u.id);
    try {
      const res = await fetch(`${API}/admin/users/${u.id}/officer-tier`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ officer_tier: tier }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { window.alert(data.error || 'Could not update this officer\'s tier.'); return; }
      await load();
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  const ROLE_OPTIONS = [['', 'All roles'], ...['Farmer', 'Veterinarian', 'Supplier', 'Buyer', 'Police'].map(r => [r, r])];
  const VER_OPTIONS = [['', 'Any verification'], ['pending', 'Pending'], ['verified', 'Verified'], ['rejected', 'Rejected']];
  const activeFilters = [
    search && `Search: "${search}"`,
    roleFilter && `Role: ${roleFilter}`,
    verFilter && `Verification: ${VER_OPTIONS.find(o => o[0] === verFilter)[1]}`,
  ].filter(Boolean);
  const clearFilters = () => { setSearch(''); setRoleFilter(''); setVerFilter(''); };

  const isOfficer = u => u.role === 'Veterinarian' || u.role === 'Police';
  const isPolicePending = u => u.role === 'Police' && u.verification_status === 'pending';
  const openReview = u => { setViewingUser(u); setReviewed(prev => new Set(prev).add(u.id)); };

  const verBadge = u => u.verification_status === 'verified' ? <Badge tone="green">Verified</Badge>
    : u.verification_status === 'rejected' ? <Badge tone="red">Rejected</Badge>
    : <Badge tone="amber">Pending</Badge>;
  const accBadge = u => u.account_status === 'suspended'
    ? <Badge tone="red" title={u.suspension_reason || ''}>Suspended</Badge>
    : <Badge tone="gray">Active</Badge>;
  const roleCell = u => (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-sm text-gray-800">{u.role}</span>
      {isOfficer(u) && u.officer_tier === 'national' && <Badge tone="purple">National</Badge>}
    </div>
  );
  const location = u => [u.district, u.province].filter(Boolean).join(', ') || '—';

  const menuItems = u => {
    const self = u.id === currentUser.id;
    const manageable = u.role !== 'Admin' && !self;
    return [
      u.next_of_kin_name && u.next_of_kin_verification_status === 'pending' &&
        { label: `Verify next of kin (${u.next_of_kin_name})`, icon: UserPlus, onClick: () => verifyNextOfKin(u.id) },
      isOfficer(u) && (u.officer_tier === 'national'
        ? { label: 'Change to field officer', icon: Crown, onClick: () => setOfficerTier(u, 'field') }
        : { label: 'Promote to national officer', icon: Crown, onClick: () => setOfficerTier(u, 'national') }),
      !self && { label: 'Reset password', icon: Key, onClick: () => resetPassword(u) },
      manageable && (u.account_status === 'suspended'
        ? { label: 'Reactivate account', icon: RotateCcw, onClick: () => setAccountStatus(u.id, 'active') }
        : { label: 'Suspend account', icon: Ban, onClick: () => setAccountStatus(u.id, 'suspended') }),
      manageable && 'divider',
      manageable && { label: 'Delete permanently', icon: Trash2, danger: true, onClick: () => deleteUser(u) },
    ];
  };

  // Primary actions: Review is always there; a pending account also gets
  // Verify/Reject. A police nomination can't be approved until its details
  // have been opened at least once (Codex phase 2 note).
  const actions = u => {
    const busy = busyId === u.id;
    const pending = u.verification_status === 'pending';
    const mustReview = isPolicePending(u) && !reviewed.has(u.id);
    return (
      <>
        <ActionButton onClick={() => openReview(u)}>{isPolicePending(u) ? 'Review nomination' : 'Review'}</ActionButton>
        {pending && (
          <>
            <ActionButton tone="success" disabled={busy || mustReview}
              title={mustReview ? 'Open "Review nomination" first' : undefined}
              onClick={() => resolve(u.id, 'verified')}>{u.role === 'Police' ? 'Approve officer' : 'Verify'}</ActionButton>
            <ActionButton tone="danger" disabled={busy} onClick={() => resolve(u.id, 'rejected')}>Reject</ActionButton>
          </>
        )}
        <RowMenu label={`More actions for ${u.full_name}`} items={menuItems(u)} />
      </>
    );
  };

  const nomination = u => isPolicePending(u) && u.requested_by_name && (
    <p className="text-xs text-amber-700 font-medium mt-1">
      Nominated by Officer {u.requested_by_name}{u.requested_by_badge ? ` (${u.requested_by_badge})` : ''}. Check it's a legitimate request.
    </p>
  );

  return (
    <div>
      <TableFrame
        filters={<>
          <SearchBox value={search} onChange={setSearch} placeholder="Search name, phone, organisation…" />
          <Select label="Role" value={roleFilter} onChange={setRoleFilter} options={ROLE_OPTIONS} />
          <Select label="Verification" value={verFilter} onChange={setVerFilter} options={VER_OPTIONS} />
        </>}
        count={users.length} noun="user" activeFilters={activeFilters} onClear={clearFilters}
        loading={loading} error={loadError} onRetry={load} emptyText="No users yet">
        <div className="hidden md:block overflow-x-auto max-h-[70vh] overflow-y-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-gray-200/70">
                <Th className="min-w-[13rem]">User</Th><Th>Role</Th><Th>Location</Th><Th>Verification</Th><Th>Account</Th><Th>Joined</Th><Th align="right">Actions</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {users.map(u => (
                <tr key={u.id} className="hover:bg-ivory/60 transition-colors">
                  <Td>
                    <p className="font-semibold text-gray-900">{u.full_name}</p>
                    <p className="text-xs text-gray-500 mt-0.5">{u.phone}{u.org_name ? ` · ${u.org_name}` : ''}</p>
                    {nomination(u)}
                  </Td>
                  <Td>{roleCell(u)}</Td>
                  <Td className="min-w-[8rem]">{location(u)}</Td>
                  <Td>{verBadge(u)}</Td>
                  <Td>{accBadge(u)}</Td>
                  <Td className="whitespace-nowrap tabular-nums"><span title={fmtDateTime(u.created_at)}>{fmtDate(u.created_at)}</span></Td>
                  <Td align="right"><div className="flex flex-wrap justify-end items-center gap-1.5 ml-auto max-w-[17rem]">{actions(u)}</div></Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="md:hidden divide-y divide-gray-100">
          {users.map(u => (
            <MobileRow key={u.id} title={u.full_name}
              subtitle={<>{u.phone}{u.org_name ? ` · ${u.org_name}` : ''}{nomination(u)}</>}
              fields={[['Role', roleCell(u)], ['Location', location(u)], ['Verification', verBadge(u)], ['Account', accBadge(u)], ['Joined', fmtDate(u.created_at)]]}
              actions={actions(u)} />
          ))}
        </div>
      </TableFrame>

      {viewingUser && <UserDetailModal user={viewingUser} currentUser={currentUser} onClose={() => setViewingUser(null)} />}
    </div>
  );
};

const TrendsTab = ({ currentUser }) => {
  const [trends, setTrends] = useState(null);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API}/admin/trends`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok) setTrends(await res.json());
      } catch { /* offline — leave null, no fake fallback */ }
    })();
  }, [currentUser.token]);

  if (!trends) return <p className="text-xs text-gray-400 font-medium italic text-center py-10">Loading…</p>;

  const totalUsers = trends.users_by_role.reduce((a, r) => a + r.total, 0);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard label="Total Users" value={totalUsers} icon={Users} color="text-pfuma-green" />
        <StatCard label="Total Animals" value={trends.total_animals} icon={ShieldCheck} color="text-blue-500" />
        <StatCard label="Cooperatives" value={trends.total_cooperatives} icon={Handshake} color="text-pfuma-gold" />
        <StatCard label="Active Outbreaks" value={trends.outbreaks_by_status.find(o => o.status === 'active')?.total || 0} icon={AlertTriangle} color="text-red-500" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-bold text-gray-800 mb-1">Signups (8 Weeks)</h3>
          <p className="text-xs text-gray-400 font-medium mb-4">New accounts per week, platform-wide</p>
          {trends.signups_per_week.length === 0 ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">No signups in this window yet.</p>
          ) : (
            <div className="h-40">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trends.signups_per_week} margin={{ top: 0, right: 0, bottom: 0, left: -20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                  <XAxis dataKey="week" fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                  <YAxis allowDecimals={false} fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                  <Tooltip contentStyle={{ borderRadius: 10, border: 'none', boxShadow: '0 4px 15px rgba(0,0,0,0.1)', fontSize: 11 }} />
                  <Area type="monotone" dataKey="signups" stroke="#7A3F0B" fill="#7A3F0B22" strokeWidth={2.5} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-bold text-gray-800 mb-1">Users by Role</h3>
          <p className="text-xs text-gray-400 font-medium mb-4">Platform composition</p>
          <div className="h-40">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={trends.users_by_role} margin={{ top: 0, right: 0, bottom: 0, left: -20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                <XAxis dataKey="role" fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                <YAxis allowDecimals={false} fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={{ borderRadius: 10, border: 'none', boxShadow: '0 4px 15px rgba(0,0,0,0.1)', fontSize: 11 }} />
                <Bar dataKey="total" fill="#C99A4A" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-bold text-gray-800 mb-1">Animals Registered (8 Weeks)</h3>
          {trends.animals_per_week.length === 0 ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">No new animals in this window yet.</p>
          ) : (
            <div className="h-40 mt-3">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trends.animals_per_week} margin={{ top: 0, right: 0, bottom: 0, left: -20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                  <XAxis dataKey="week" fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                  <YAxis allowDecimals={false} fontSize={9} tick={{ fill: '#B0A496' }} tickLine={false} axisLine={false} />
                  <Tooltip contentStyle={{ borderRadius: 10, border: 'none', boxShadow: '0 4px 15px rgba(0,0,0,0.1)', fontSize: 11 }} />
                  <Area type="monotone" dataKey="animals" stroke="#41586C" fill="#41586C22" strokeWidth={2.5} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="bg-white border border-gray-100 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-bold text-gray-800 mb-3">Listings by Category</h3>
          {trends.listings_by_category.length === 0 ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">No listings yet.</p>
          ) : (
            <div className="space-y-2">
              {trends.listings_by_category.map(l => (
                <div key={l.category} className="flex items-center justify-between text-xs font-bold text-gray-600">
                  <span className="capitalize">{l.category}</span><span className="text-gray-900">{l.total}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

// Full picture of one listing — the listing itself, the seller, and (for
// livestock) the linked animal and its sale-clearance status — everything
// admin_get_listing already assembles server-side in one call, matching the
// "click for full detail" pattern the Users tab already has.
const resolveImg = (url) => (url && url.startsWith('/uploads/')) ? `${API}${url}` : url;

const ListingDetailModal = ({ listingId, currentUser, onClose }) => {
  const [data, setData] = useState(undefined); // undefined = loading

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API}/admin/listings/${listingId}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok && !cancelled) setData(await res.json());
      } catch { if (!cancelled) setData(null); }
    })();
    return () => { cancelled = true; };
  }, [listingId, currentUser.token]);

  return (
    <div className="fixed inset-0 z-[3000] flex items-center justify-center p-4 bg-gray-900/80 backdrop-blur-sm" onClick={onClose}>
      <div className="bg-white w-full max-w-2xl max-h-[85vh] overflow-y-auto overflow-x-hidden rounded-2xl shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="sticky top-0 bg-white border-b border-gray-100 px-4 sm:px-6 py-4 flex items-center justify-between gap-2 z-10">
          <div className="min-w-0">
            <h3 className="text-sm font-bold text-gray-900 truncate">{data?.listing?.product_name || 'Listing'}</h3>
            <p className="text-xs text-gray-400 font-bold uppercase truncate">Listing #{listingId}{data?.listing ? ` · ${data.listing.status}` : ''}</p>
          </div>
          <button onClick={onClose} className="p-2 text-gray-400 hover:text-gray-700 transition shrink-0"><X size={18} /></button>
        </div>

        <div className="p-4 sm:p-6 space-y-6 min-w-0">
          {data === undefined ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">Loading…</p>
          ) : data === null || !data.listing ? (
            <p className="text-xs text-red-500 font-bold text-center py-10">Could not load this listing.</p>
          ) : (
            <>
              {data.listing.photos?.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {data.listing.photos.map((p, i) => (
                    <a key={i} href={resolveImg(p)} target="_blank" rel="noreferrer" className="w-20 h-20 rounded-xl overflow-hidden bg-gray-100 shrink-0">
                      <img src={resolveImg(p)} alt="" className="w-full h-full object-cover" />
                    </a>
                  ))}
                </div>
              )}

              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Listing</h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                  <DetailRow icon={Tag} label="Category" value={data.listing.category} />
                  <DetailRow icon={DollarSign} label="Price" value={`$${Number(data.listing.price).toLocaleString()} / ${data.listing.unit}`} />
                  <DetailRow label="Quantity" value={data.listing.quantity} />
                  <DetailRow icon={MapPin} label="Location" value={data.listing.location} />
                  <DetailRow label="Description" value={data.listing.description} />
                  <DetailRow icon={Calendar} label="Posted" value={data.listing.created_at ? new Date(data.listing.created_at).toLocaleString() : null} />
                  <DetailRow icon={Calendar} label="Sold" value={data.listing.sold_at ? new Date(data.listing.sold_at).toLocaleString() : null} />
                </div>
              </section>

              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Seller</h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                  <DetailRow label="Name" value={data.listing.seller_name} />
                  <DetailRow label="Phone" value={data.listing.seller_phone} />
                  <DetailRow label="National ID" value={data.listing.seller_national_id} />
                  <DetailRow icon={MapPin} label="Province / District" value={[data.listing.seller_province, data.listing.seller_district].filter(Boolean).join(', ')} />
                  <DetailRow icon={Shield} label="Seller Verification" value={data.listing.seller_verification_status} />
                </div>
              </section>

              {data.animal && (
                <section>
                  <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Linked Animal</h4>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                    <DetailRow label="Name" value={data.animal.name} />
                    <DetailRow label="Species / Breed" value={[data.animal.species, data.animal.breed].filter(Boolean).join(' — ')} />
                    <DetailRow label="Ear Tag" value={data.animal.tag_id} />
                    <DetailRow label="Brand" value={data.animal.brand_id} />
                    <DetailRow label="Current Weight" value={data.animal.current_weight ? `${data.animal.current_weight} kg` : null} />
                  </div>
                </section>
              )}

              {data.clearance && (
                <section>
                  <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Sale Clearance (ZRP Form 392)</h4>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                    <DetailRow icon={Shield} label="Status" value={data.clearance.status} />
                    <DetailRow label="Traditional Authority" value={data.clearance.leader_clearance === 'attested' ? `${data.clearance.leader_type} — ${data.clearance.leader_name}` : data.clearance.leader_clearance === 'not_applicable' ? `N/A — ${data.clearance.leader_na_reason}` : 'Not recorded'} />
                    <DetailRow label="Buyer" value={data.clearance.buyer_name} />
                    <DetailRow label="Vet Witness" value={data.clearance.vet_officer_name ? `${data.clearance.vet_officer_name} (signed)` : 'Not yet signed'} />
                    <DetailRow label="Police Officer" value={data.clearance.police_officer_name} />
                    <DetailRow label="Clearance Register No." value={data.clearance.clearance_register_no} />
                    <DetailRow label="Movement Permit No." value={data.clearance.movement_permit_number} />
                    <DetailRow icon={Shield} label="Not-Stolen Certified" value={data.clearance.not_stolen_certified ? 'Yes' : 'No'} />
                    <DetailRow icon={Calendar} label="Resolved" value={data.clearance.resolved_at ? new Date(data.clearance.resolved_at).toLocaleString() : null} />
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const LISTING_STATUS = {
  available: { label: 'Live', tone: 'green' },
  pending_clearance: { label: 'Awaiting police clearance', tone: 'amber' },
  sold: { label: 'Sold', tone: 'gray' },
  withdrawn: { label: 'Withdrawn', tone: 'red' },
};

const ListingsTab = ({ currentUser, initialFilter = {} }) => {
  const [listings, setListings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState(initialFilter.status || '');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [busyId, setBusyId] = useState(null);
  const [viewingListingId, setViewingListingId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams();
    if (search) params.set('q', search);
    if (statusFilter) params.set('status', statusFilter);
    if (categoryFilter) params.set('category', categoryFilter);
    try {
      const res = await fetch(`${API}/admin/listings?${params}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (!res.ok) throw new Error();
      setListings(await res.json());
      setLoadError(false);
    } catch { setLoadError(true); }
    setLoading(false);
  }, [currentUser.token, search, statusFilter, categoryFilter]);

  useEffect(() => { load(); }, [load]);

  const takeDown = async (l) => {
    if (!window.confirm(`Take down "${l.product_name}" by ${l.seller_name}?\n\nIt will be withdrawn from the marketplace and buyers will no longer see it.`)) return;
    setBusyId(l.id);
    try {
      const res = await fetch(`${API}/admin/listings/${l.id}/status`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ status: 'withdrawn' }),
      });
      if (!res.ok) { const d = await res.json().catch(() => ({})); window.alert(d.error || 'Could not take this listing down.'); }
      await load();
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  // The backend decides: livestock only comes back if police cleared this
  // exact listing (plus ownership / trade-lock / not-resold checks).
  const restore = async (l) => {
    if (!window.confirm(`Put "${l.product_name}" by ${l.seller_name} back on the marketplace?`)) return;
    setBusyId(l.id);
    try {
      const res = await fetch(`${API}/admin/listings/${l.id}/status`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ status: 'available' }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) window.alert(`Can't restore this listing.

${d.error || 'Unknown error.'}`);
      await load();
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  const STATUS_OPTIONS = [['', 'Any status'], ...Object.entries(LISTING_STATUS).map(([v, s]) => [v, s.label])];
  const CATEGORY_OPTIONS = [['', 'All categories'], ...['livestock', 'feed', 'produce', 'medicine', 'equipment'].map(c => [c, c[0].toUpperCase() + c.slice(1)])];
  const activeFilters = [
    search && `Search: "${search}"`,
    statusFilter && `Status: ${LISTING_STATUS[statusFilter].label}`,
    categoryFilter && `Category: ${categoryFilter}`,
  ].filter(Boolean);
  const clearFilters = () => { setSearch(''); setStatusFilter(''); setCategoryFilter(''); };

  const secondary = l => [l.category && l.category[0].toUpperCase() + l.category.slice(1), l.animal_species, l.animal_breed].filter(Boolean).join(' · ');
  const price = l => `$${Number(l.price).toLocaleString(undefined, { maximumFractionDigits: 2 })}${l.unit ? ` / ${l.unit}` : ''}`;
  const where = l => [l.seller_district, l.seller_province].filter(Boolean).join(', ') || l.location || '—';
  const badge = l => { const s = LISTING_STATUS[l.status] || { label: l.status, tone: 'gray' }; return <Badge tone={s.tone}>{s.label}</Badge>; };
  const canTakeDown = l => l.status === 'available' || l.status === 'pending_clearance';
  const actions = l => (
    <>
      <ActionButton onClick={() => setViewingListingId(l.id)}>View details</ActionButton>
      <RowMenu label={`More actions for ${l.product_name}`} items={[
        l.status === 'withdrawn' && { label: 'Restore to marketplace', icon: RotateCcw, onClick: () => restore(l), disabled: busyId === l.id },
        canTakeDown(l) && { label: 'Take down listing', icon: Ban, danger: true, onClick: () => takeDown(l), disabled: busyId === l.id },
      ]} />
    </>
  );

  return (
    <div>
      <TableFrame
        filters={<>
          <SearchBox value={search} onChange={setSearch} placeholder="Search product or seller…" />
          <Select label="Status" value={statusFilter} onChange={setStatusFilter} options={STATUS_OPTIONS} />
          <Select label="Category" value={categoryFilter} onChange={setCategoryFilter} options={CATEGORY_OPTIONS} />
        </>}
        help="Police clearance is handled by officers; listings awaiting it are shown here for reference only."
        count={listings.length} noun="listing" activeFilters={activeFilters} onClear={clearFilters}
        loading={loading} error={loadError} onRetry={load} emptyText="No listings yet">
        <div className="hidden md:block overflow-x-auto max-h-[70vh] overflow-y-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-gray-200/70">
                <Th>Listing</Th><Th>Seller</Th><Th align="right">Price</Th><Th>Location</Th><Th>Status</Th><Th>Created</Th><Th align="right">Actions</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {listings.map(l => (
                <tr key={l.id} className="hover:bg-ivory/60 transition-colors">
                  <Td>
                    <button type="button" onClick={() => setViewingListingId(l.id)} className="text-left font-semibold text-gray-900 hover:text-bark-500">{l.product_name}</button>
                    <p className="text-xs text-gray-500 mt-0.5">{secondary(l)}</p>
                  </Td>
                  <Td>
                    <p className="text-gray-800">{l.seller_name}</p>
                    <p className="text-xs text-gray-500 mt-0.5">{l.seller_phone}</p>
                  </Td>
                  <Td align="right" className="whitespace-nowrap tabular-nums font-medium text-gray-900">{price(l)}</Td>
                  <Td className="whitespace-nowrap">{where(l)}</Td>
                  <Td>{badge(l)}</Td>
                  <Td className="whitespace-nowrap tabular-nums"><span title={fmtDateTime(l.created_at)}>{fmtDate(l.created_at)}</span></Td>
                  <Td align="right"><div className="flex justify-end items-center gap-1.5">{actions(l)}</div></Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="md:hidden divide-y divide-gray-100">
          {listings.map(l => (
            <MobileRow key={l.id} title={l.product_name} subtitle={secondary(l)}
              fields={[['Seller', <>{l.seller_name}<br /><span className="text-xs text-gray-500">{l.seller_phone}</span></>], ['Price', price(l)], ['Location', where(l)], ['Status', badge(l)], ['Created', fmtDate(l.created_at)]]}
              actions={actions(l)} />
          ))}
        </div>
      </TableFrame>

      {viewingListingId && <ListingDetailModal listingId={viewingListingId} currentUser={currentUser} onClose={() => setViewingListingId(null)} />}
    </div>
  );
};

const OutbreakDetailModal = ({ outbreakId, currentUser, onClose }) => {
  const [data, setData] = useState(undefined); // undefined = loading

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API}/admin/outbreaks/${outbreakId}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok && !cancelled) setData(await res.json());
        else if (!cancelled) setData(null);
      } catch { if (!cancelled) setData(null); }
    })();
    return () => { cancelled = true; };
  }, [outbreakId, currentUser.token]);

  return (
    <div className="fixed inset-0 z-[3000] flex items-center justify-center p-4 bg-gray-900/80 backdrop-blur-sm" onClick={onClose}>
      <div className="bg-white w-full max-w-lg max-h-[85vh] overflow-y-auto overflow-x-hidden rounded-2xl shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="sticky top-0 bg-white border-b border-gray-100 px-4 sm:px-6 py-4 flex items-center justify-between gap-2 z-10">
          <div className="min-w-0">
            <h3 className="text-sm font-bold text-gray-900 truncate">{data?.disease_name || 'Outbreak Report'}</h3>
            <p className="text-xs text-gray-400 font-bold uppercase truncate">Outbreak #{outbreakId}{data ? ` · ${data.status}` : ''}</p>
          </div>
          <button onClick={onClose} className="p-2 text-gray-400 hover:text-gray-700 transition shrink-0"><X size={18} /></button>
        </div>
        <div className="p-4 sm:p-6 space-y-6 min-w-0">
          {data === undefined ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">Loading…</p>
          ) : data === null ? (
            <p className="text-xs text-red-500 font-bold text-center py-10">Could not load this outbreak report.</p>
          ) : (
            <>
              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Report</h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                  <DetailRow icon={Shield} label="Status" value={data.status} />
                  <DetailRow icon={MapPin} label="Location" value={[data.district, data.province].filter(Boolean).join(', ')} />
                  <DetailRow label="Affected Farms" value={data.affected_farms} />
                  <DetailRow label="Animals at Risk" value={data.animals_at_risk} />
                  <DetailRow label="Details" value={data.details} />
                  <DetailRow icon={Calendar} label="Reported" value={data.created_at ? new Date(data.created_at).toLocaleString() : null} />
                  <DetailRow icon={Calendar} label="Resolved" value={data.resolved_at ? new Date(data.resolved_at).toLocaleString() : null} />
                </div>
              </section>
              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Reported By</h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                  <DetailRow label="Name" value={data.reported_by_name} />
                  <DetailRow label="Role" value={data.reported_by_role} />
                  <DetailRow label="Phone" value={data.reported_by_phone} />
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const CooperativeDetailModal = ({ coopId, currentUser, onClose }) => {
  const [data, setData] = useState(undefined); // undefined = loading

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API}/admin/cooperatives/${coopId}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok && !cancelled) setData(await res.json());
        else if (!cancelled) setData(null);
      } catch { if (!cancelled) setData(null); }
    })();
    return () => { cancelled = true; };
  }, [coopId, currentUser.token]);

  return (
    <div className="fixed inset-0 z-[3000] flex items-center justify-center p-4 bg-gray-900/80 backdrop-blur-sm" onClick={onClose}>
      <div className="bg-white w-full max-w-lg max-h-[85vh] overflow-y-auto overflow-x-hidden rounded-2xl shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="sticky top-0 bg-white border-b border-gray-100 px-4 sm:px-6 py-4 flex items-center justify-between gap-2 z-10">
          <div className="min-w-0">
            <h3 className="text-sm font-bold text-gray-900 truncate">{data?.cooperative?.name || 'Cooperative'}</h3>
            <p className="text-xs text-gray-400 font-bold uppercase truncate">Cooperative #{coopId}{data?.members ? ` · ${data.members.length} member${data.members.length !== 1 ? 's' : ''}` : ''}</p>
          </div>
          <button onClick={onClose} className="p-2 text-gray-400 hover:text-gray-700 transition shrink-0"><X size={18} /></button>
        </div>
        <div className="p-4 sm:p-6 space-y-6 min-w-0">
          {data === undefined ? (
            <p className="text-xs text-gray-400 font-medium italic text-center py-10">Loading…</p>
          ) : data === null || !data.cooperative ? (
            <p className="text-xs text-red-500 font-bold text-center py-10">Could not load this cooperative.</p>
          ) : (
            <>
              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Cooperative</h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 min-w-0">
                  <DetailRow icon={MapPin} label="Location" value={[data.cooperative.district, data.cooperative.province].filter(Boolean).join(', ')} />
                  <DetailRow label="Dip Tank" value={data.cooperative.dip_tank_location} />
                  <DetailRow label="Description" value={data.cooperative.description} />
                  <DetailRow icon={Calendar} label="Founded" value={data.cooperative.created_at ? new Date(data.cooperative.created_at).toLocaleString() : null} />
                  <DetailRow label="Founder" value={data.cooperative.created_by_name} />
                  <DetailRow label="Founder Phone" value={data.cooperative.created_by_phone} />
                </div>
              </section>
              <section>
                <h4 className="text-xs font-bold text-pfuma-green uppercase tracking-wide mb-1 pb-1 border-b border-gray-100">Members ({data.members.length})</h4>
                {data.members.length === 0 ? (
                  <p className="text-xs text-gray-400 italic font-medium py-2">No members.</p>
                ) : (
                  <div className="space-y-1.5">
                    {data.members.map(m => (
                      <div key={m.user_id} className="flex items-center justify-between gap-2 py-1.5 border-b border-gray-50 last:border-0">
                        <div className="min-w-0">
                          <p className="text-xs font-bold text-gray-800 truncate">{m.full_name}</p>
                          <p className="text-xs text-gray-400 font-medium">{m.phone}</p>
                        </div>
                        <span className={`shrink-0 text-xs font-bold px-2 py-0.5 rounded-full uppercase ${m.role === 'admin' ? 'bg-pfuma-green/10 text-pfuma-green' : 'bg-gray-100 text-gray-500'}`}>{m.role}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const ACTIVITY_ICON = { signup: Users, listing: ShoppingCart, outbreak: AlertTriangle, cooperative: Handshake };

// Every activity type now opens a real detail view.
const ACTIVITY_CLICKABLE = { signup: true, listing: true, outbreak: true, cooperative: true };

const ActivityTab = ({ currentUser }) => {
  const [feed, setFeed] = useState([]);
  const [loading, setLoading] = useState(true);
  const [viewingUser, setViewingUser] = useState(null);
  const [viewingListingId, setViewingListingId] = useState(null);
  const [viewingOutbreakId, setViewingOutbreakId] = useState(null);
  const [viewingCoopId, setViewingCoopId] = useState(null);
  const [openingId, setOpeningId] = useState(null);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API}/admin/activity`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok) setFeed(await res.json());
      } catch { /* offline — leave empty, no fake fallback */ }
      setLoading(false);
    })();
  }, [currentUser.token]);

  const openItem = async (item) => {
    if (!item.id || !ACTIVITY_CLICKABLE[item.type]) return;
    if (item.type === 'listing') { setViewingListingId(item.id); return; }
    if (item.type === 'outbreak') { setViewingOutbreakId(item.id); return; }
    if (item.type === 'cooperative') { setViewingCoopId(item.id); return; }
    // signup — fetch the full user record, same one the Users tab shows
    setOpeningId(item.id);
    try {
      const res = await fetch(`${API}/admin/users/${item.id}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (res.ok) setViewingUser(await res.json());
    } catch { /* offline */ }
    setOpeningId(null);
  };

  return (
    <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5">
      <h3 className="text-sm font-bold text-gray-800 mb-1">Recent Activity — Platform-Wide</h3>
      <Tips className="mb-4">Everything happening across every account, most recent first. Click any entry to open its full details.</Tips>
      {loading ? (
        <p className="text-xs text-gray-400 font-medium italic text-center py-10">Loading…</p>
      ) : feed.length === 0 ? (
        <p className="text-xs text-gray-400 font-medium italic text-center py-10">Nothing yet.</p>
      ) : (
        <div className="space-y-2.5">
          {feed.map((item, i) => {
            const Icon = ACTIVITY_ICON[item.type] || Activity;
            const clickable = item.id && ACTIVITY_CLICKABLE[item.type];
            const Row = clickable ? 'button' : 'div';
            return (
              <Row key={i} onClick={clickable ? () => openItem(item) : undefined}
                className={`w-full flex items-center gap-3 p-2.5 bg-gray-50 rounded-xl text-left ${clickable ? 'hover:bg-gray-100 transition cursor-pointer' : ''}`}>
                <div className="w-8 h-8 rounded-lg bg-white border border-gray-200 flex items-center justify-center shrink-0">
                  {openingId === item.id ? <RefreshCw size={13} className="text-gray-400 animate-spin" /> : <Icon size={13} className="text-gray-500" />}
                </div>
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-bold text-gray-800">{item.text}</p>
                  <p className="text-xs text-gray-400 font-medium">{new Date(item.at).toLocaleString()}</p>
                </div>
                {clickable && <Eye size={13} className="text-gray-300 shrink-0" />}
              </Row>
            );
          })}
        </div>
      )}

      {viewingUser && <UserDetailModal user={viewingUser} currentUser={currentUser} onClose={() => setViewingUser(null)} />}
      {viewingListingId && <ListingDetailModal listingId={viewingListingId} currentUser={currentUser} onClose={() => setViewingListingId(null)} />}
      {viewingOutbreakId && <OutbreakDetailModal outbreakId={viewingOutbreakId} currentUser={currentUser} onClose={() => setViewingOutbreakId(null)} />}
      {viewingCoopId && <CooperativeDetailModal coopId={viewingCoopId} currentUser={currentUser} onClose={() => setViewingCoopId(null)} />}
    </div>
  );
};

// ── IoT Demo Control ─────────────────────────────────────────────
// Show-floor backup plan: the real CN-01/BS-01 hardware isn't ready, so an
// admin drives an animal's position and vitals by hand from here. Every
// push writes a normal iot_readings row against a dedicated "SIM-<id>"
// virtual collar (see backend /admin/iot/simulate) — so the ordinary
// Farmer/Vet/Police IoT tab shows it exactly like a real live collar,
// including geofence breach detection, with zero special-casing there.
const COMPASS = [
  { dir: 'NW', row: 1, col: 1 }, { dir: 'N', row: 1, col: 2 }, { dir: 'NE', row: 1, col: 3 },
  { dir: 'W',  row: 2, col: 1 },                               { dir: 'E',  row: 2, col: 3 },
  { dir: 'SW', row: 3, col: 1 }, { dir: 'S', row: 3, col: 2 }, { dir: 'SE', row: 3, col: 3 },
];

const IoTControlTab = ({ currentUser }) => {
  const authHeaders = { Authorization: `Bearer ${currentUser.token}`, 'Content-Type': 'application/json' };

  const [farmers, setFarmers] = useState([]);
  const [ownerId, setOwnerId] = useState('');
  const [animalId, setAnimalId] = useState('');
  const [geofence, setGeofence] = useState(null);
  const [lastPush, setLastPush] = useState(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [autoWalk, setAutoWalk] = useState(false);
  const [stepM, setStepM] = useState(20);

  const [vitals, setVitals] = useState({ temp_c: 38.5, heart_rate: 72, battery_pct: 88 });
  const [zoneForm, setZoneForm] = useState({ name: 'Show Floor Demo Zone', radius_m: 60 });

  const autoWalkRef = useRef(null);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API}/admin/iot/targets`, { headers: authHeaders });
        if (res.ok) {
          const data = await res.json();
          setFarmers(data);
          if (data.length > 0) {
            setOwnerId(String(data[0].owner_id));
            if (data[0].animals.length > 0) setAnimalId(String(data[0].animals[0].id));
          }
        }
      } catch { /* offline */ }
      // eslint-disable-next-line react-hooks/exhaustive-deps
    })();
  }, []);

  const loadGeofence = useCallback(async (oid) => {
    if (!oid) return;
    try {
      const res = await fetch(`${API}/admin/iot/geofence/${oid}`, { headers: authHeaders });
      if (res.ok) setGeofence(await res.json());
    } catch { /* offline */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUser.token]);

  useEffect(() => { if (ownerId) loadGeofence(ownerId); }, [ownerId, loadGeofence]);

  const currentFarmer = farmers.find(f => String(f.owner_id) === String(ownerId));

  const push = useCallback(async (payload) => {
    if (!animalId) return;
    setBusy(true);
    try {
      const res = await fetch(`${API}/admin/iot/simulate`, {
        method: 'POST', headers: authHeaders,
        body: JSON.stringify({ animal_id: Number(animalId), step_m: stepM, ...payload }),
      });
      const data = await res.json();
      if (res.ok) {
        setLastPush(data);
        setVitals({ temp_c: data.temp_c, heart_rate: data.heart_rate, battery_pct: data.battery_pct });
        setFeedback(null);
      } else {
        setFeedback(data.error || 'Push failed');
      }
    } catch {
      setFeedback('Offline — could not reach the PFUMA/INOTHO API');
    } finally {
      setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [animalId, stepM, currentUser.token]);

  useEffect(() => {
    if (autoWalk) {
      autoWalkRef.current = setInterval(() => push({ direction: 'random' }), 3000);
    } else if (autoWalkRef.current) {
      clearInterval(autoWalkRef.current);
    }
    return () => { if (autoWalkRef.current) clearInterval(autoWalkRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoWalk, push]);

  const saveGeofence = async () => {
    if (!ownerId) return;
    const center = lastPush ? { center_lat: lastPush.latitude, center_lon: lastPush.longitude }
      : geofence ? { center_lat: geofence.center_lat, center_lon: geofence.center_lon }
      : {};
    setBusy(true);
    try {
      const res = await fetch(`${API}/admin/iot/geofence`, {
        method: 'POST', headers: authHeaders,
        body: JSON.stringify({ owner_id: Number(ownerId), name: zoneForm.name, radius_m: Number(zoneForm.radius_m), ...center }),
      });
      const data = await res.json();
      if (res.ok) { setFeedback('Geofence saved'); loadGeofence(ownerId); }
      else setFeedback(data.error || 'Could not save geofence');
    } catch {
      setFeedback('Offline — could not reach the PFUMA/INOTHO API');
    } finally {
      setBusy(false);
      setTimeout(() => setFeedback(null), 3000);
    }
  };

  return (
    <div className="space-y-5">
      <div className="bg-gray-900 rounded-2xl p-5 flex items-start gap-3">
        <Satellite size={18} className="text-yellow-400 shrink-0 mt-0.5" />
        <div>
          <h3 className="text-sm font-bold text-white">IoT Demo Control</h3>
          <p className="text-xs text-gray-400 font-medium mt-0.5 leading-relaxed">
            Drive an animal's collar position and vitals by hand. Every push shows up live on that farmer's own IoT tab — same as a real collar would — for exhibit demos while the physical hardware isn't wired up yet.
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Target selector */}
        <div className="bg-white border border-gray-100 rounded-2xl p-5 lg:col-span-3 flex flex-wrap items-end gap-3">
          <div className="flex-1 min-w-[180px]">
            <label className="text-xs font-bold text-gray-400 uppercase tracking-wide block mb-1">Farmer</label>
            <select value={ownerId} onChange={e => { setOwnerId(e.target.value); const f = farmers.find(x => String(x.owner_id) === e.target.value); setAnimalId(f?.animals[0] ? String(f.animals[0].id) : ''); }}
              className="w-full px-3 py-2.5 bg-gray-50 rounded-xl border border-gray-200 text-xs font-bold">
              {farmers.length === 0 && <option value="">No farmers with animals yet</option>}
              {farmers.map(f => <option key={f.owner_id} value={f.owner_id}>{f.owner_name}</option>)}
            </select>
          </div>
          <div className="flex-1 min-w-[180px]">
            <label className="text-xs font-bold text-gray-400 uppercase tracking-wide block mb-1">Animal</label>
            <select value={animalId} onChange={e => setAnimalId(e.target.value)}
              className="w-full px-3 py-2.5 bg-gray-50 rounded-xl border border-gray-200 text-xs font-bold">
              {(currentFarmer?.animals || []).map(a => <option key={a.id} value={a.id}>{a.name} ({a.species})</option>)}
            </select>
          </div>
          {feedback && <span className="text-xs font-bold text-pfuma-green">{feedback}</span>}
        </div>

        {/* Movement */}
        <div className="bg-white border border-gray-100 rounded-2xl p-5">
          <div className="flex items-center gap-2 mb-1">
            <Navigation size={15} className="text-pfuma-green" />
            <h4 className="text-sm font-bold text-gray-800">Move Collar</h4>
          </div>
          <p className="text-xs text-gray-400 font-medium mb-4">Nudge the animal's GPS position — watch it move live on the farmer's dashboard.</p>

          <div className="grid grid-cols-3 gap-2 w-40 mx-auto mb-4">
            {COMPASS.map(({ dir, row, col }) => (
              <button key={dir} disabled={busy} onClick={() => push({ direction: dir })}
                style={{ gridRow: row, gridColumn: col }}
                className="aspect-square flex items-center justify-center bg-gray-50 hover:bg-pfuma-green hover:text-white text-gray-500 rounded-xl text-xs font-bold uppercase transition disabled:opacity-50">
                {dir}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2 mb-3">
            <label className="text-xs font-bold text-gray-400 uppercase tracking-wide shrink-0">Step (m)</label>
            <input type="number" min="5" max="200" value={stepM} onChange={e => setStepM(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 bg-gray-50 rounded-lg border border-gray-200 text-xs font-bold" />
          </div>

          <div className="flex gap-2">
            <button disabled={busy} onClick={() => push({ direction: 'reset' })}
              className="flex-1 flex items-center justify-center gap-1.5 py-2 bg-gray-50 hover:bg-gray-100 text-gray-600 rounded-xl text-xs font-bold uppercase transition">
              <Crosshair size={12} /> Center
            </button>
            <button disabled={busy} onClick={() => setAutoWalk(p => !p)}
              className={`flex-1 flex items-center justify-center gap-1.5 py-2 rounded-xl text-xs font-bold uppercase transition ${autoWalk ? 'bg-pfuma-green text-white' : 'bg-gray-50 hover:bg-gray-100 text-gray-600'}`}>
              {autoWalk ? <Pause size={12} /> : <Play size={12} />} {autoWalk ? 'Stop Walk' : 'Auto-Walk'}
            </button>
          </div>

          {lastPush && (
            <div className={`mt-3 p-2.5 rounded-xl text-xs font-bold ${lastPush.in_zone ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'}`}>
              {lastPush.in_zone ? 'Inside geofence' : 'OUTSIDE geofence'} · {lastPush.distance_from_center_m}m from center
            </div>
          )}
        </div>

        {/* Vitals */}
        <div className="bg-white border border-gray-100 rounded-2xl p-5">
          <div className="flex items-center gap-2 mb-1">
            <Heart size={15} className="text-pfuma-green" />
            <h4 className="text-sm font-bold text-gray-800">Vitals</h4>
          </div>
          <p className="text-xs text-gray-400 font-medium mb-4">Push a health reading — trigger a fever or theft alert on demand.</p>

          <div className="space-y-2.5 mb-3">
            <div className="flex items-center gap-2">
              <Thermometer size={13} className="text-gray-400 shrink-0" />
              <input type="number" step="0.1" value={vitals.temp_c} onChange={e => setVitals(v => ({ ...v, temp_c: e.target.value }))}
                className="w-full px-2.5 py-1.5 bg-gray-50 rounded-lg border border-gray-200 text-xs font-bold" />
              <span className="text-xs text-gray-400 font-bold shrink-0">°C</span>
            </div>
            <div className="flex items-center gap-2">
              <Heart size={13} className="text-gray-400 shrink-0" />
              <input type="number" value={vitals.heart_rate} onChange={e => setVitals(v => ({ ...v, heart_rate: e.target.value }))}
                className="w-full px-2.5 py-1.5 bg-gray-50 rounded-lg border border-gray-200 text-xs font-bold" />
              <span className="text-xs text-gray-400 font-bold shrink-0">BPM</span>
            </div>
            <div className="flex items-center gap-2">
              <BatteryMedium size={13} className="text-gray-400 shrink-0" />
              <input type="number" min="0" max="100" value={vitals.battery_pct} onChange={e => setVitals(v => ({ ...v, battery_pct: e.target.value }))}
                className="w-full px-2.5 py-1.5 bg-gray-50 rounded-lg border border-gray-200 text-xs font-bold" />
              <span className="text-xs text-gray-400 font-bold shrink-0">%</span>
            </div>
          </div>

          <button disabled={busy} onClick={() => push({ temp_c: Number(vitals.temp_c), heart_rate: Number(vitals.heart_rate), battery_pct: Number(vitals.battery_pct) })}
            className="w-full py-2 bg-pfuma-green text-white rounded-xl text-xs font-bold uppercase mb-2 hover:bg-green-700 transition disabled:opacity-50">
            Push Vitals
          </button>
          <div className="grid grid-cols-2 gap-2">
            <button disabled={busy} onClick={() => push({ temp_c: 38.5, heart_rate: 72, fever: false, theft: false })}
              className="py-2 bg-gray-50 hover:bg-gray-100 text-gray-600 rounded-xl text-xs font-bold uppercase transition">Normal</button>
            <button disabled={busy} onClick={() => push({ temp_c: 41.0, fever: true })}
              className="py-2 bg-orange-50 hover:bg-orange-100 text-orange-600 rounded-xl text-xs font-bold uppercase transition">Fever</button>
            <button disabled={busy} onClick={() => push({ battery_pct: 8 })}
              className="py-2 bg-red-50 hover:bg-red-100 text-red-600 rounded-xl text-xs font-bold uppercase transition">Low Battery</button>
            <button disabled={busy} onClick={() => push({ theft: true, direction: 'random', step_m: 300 })}
              className="py-2 bg-red-50 hover:bg-red-100 text-red-600 rounded-xl text-xs font-bold uppercase transition">Theft / Breach</button>
          </div>
        </div>

        {/* Geofence */}
        <div className="bg-gray-900 rounded-2xl p-5">
          <div className="flex items-center gap-2 mb-1">
            <RadioTower size={15} className="text-pfuma-green" />
            <h4 className="text-sm font-bold text-white">Geofence</h4>
          </div>
          <p className="text-xs text-gray-500 font-medium mb-4">The safe-zone boundary shown on this farmer's IoT tab.</p>

          {geofence && (
            <div className="bg-white/5 rounded-xl p-3 mb-4 space-y-1">
              <p className="text-xs font-bold text-white">{geofence.name}{geofence.is_default && <span className="text-gray-500 font-medium"> (default)</span>}</p>
              <p className="text-xs text-gray-400 font-medium">{geofence.center_lat.toFixed(5)}, {geofence.center_lon.toFixed(5)} · {geofence.radius_m}m radius</p>
            </div>
          )}

          <div className="space-y-2.5 mb-3">
            <input value={zoneForm.name} onChange={e => setZoneForm(z => ({ ...z, name: e.target.value }))} placeholder="Zone name"
              className="w-full px-2.5 py-1.5 bg-white/5 text-white placeholder-gray-500 rounded-lg border border-white/10 text-xs font-bold outline-none" />
            <div className="flex items-center gap-2">
              <Target size={13} className="text-gray-400 shrink-0" />
              <input type="number" min="10" value={zoneForm.radius_m} onChange={e => setZoneForm(z => ({ ...z, radius_m: e.target.value }))}
                className="w-full px-2.5 py-1.5 bg-white/5 text-white rounded-lg border border-white/10 text-xs font-bold outline-none" />
              <span className="text-xs text-gray-400 font-bold shrink-0">m radius</span>
            </div>
          </div>
          <p className="text-xs text-gray-500 font-medium mb-3 leading-relaxed">
            Centers on the animal's last pushed position{!lastPush && ' (or the current zone center if it hasn\'t moved yet)'}. Move the collar to where you want the center first, then save.
          </p>
          <button disabled={busy || !ownerId} onClick={saveGeofence}
            className="w-full flex items-center justify-center gap-1.5 py-2.5 bg-pfuma-green text-white rounded-xl text-xs font-bold uppercase hover:bg-green-600 transition disabled:opacity-50">
            <Save size={12} /> Save New Geofence
          </button>
        </div>
      </div>
    </div>
  );
};

// ── DATA IMPORT & FUSION ─────────────────────────────────────────────
// Lets an Admin (not a developer) bulk-fuse an external registry export —
// a DVS/CVSZ vet list, a ZRP roster — into existing accounts, matched by
// national_id_number. Every write goes through POST /admin/import, which
// is audit-logged server-side; this tab is a thin UI over that one endpoint.
// Every livestock valuation shown anywhere in PFUMA/INOTHO (Estimated
// Market Value, Jinda's answers, the bank/insurer-facing certificates)
// reads from the same market_rates table this tab manages. It's refreshed
// automatically twice a month from AMA Zimbabwe's real weekly market
// bulletin (ama.co.zw/bulletins/) — Cattle from the Mount Hampden live
// auction, Goat/Sheep/Pig from AMA's carcass producer-price tables
// converted to a live-weight estimate. "Scan Now" runs that same scan on
// demand instead of waiting for the next scheduled one.
const SPECIES_ORDER = ['Cattle', 'Goat', 'Sheep', 'Pig'];

const MarketRatesTab = ({ currentUser }) => {
  const [rates, setRates] = useState([]);
  const [scanLog, setScanLog] = useState([]);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState(null);
  const [editing, setEditing] = useState(null); // species being edited, or null
  const [editValue, setEditValue] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API}/admin/market-rates`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (res.ok) {
        const data = await res.json();
        setRates(data.rates || []);
        setScanLog(data.scan_log || []);
      }
    } catch { /* offline — leave empty, no fake fallback */ }
    setLoading(false);
  }, [currentUser.token]);

  useEffect(() => { load(); }, [load]);

  const runScan = async () => {
    setScanning(true); setScanResult(null);
    try {
      const res = await fetch(`${API}/admin/market-rates/scan`, {
        method: 'POST', headers: { Authorization: `Bearer ${currentUser.token}` },
      });
      const data = await res.json();
      setScanResult(data);
      await load();
    } catch {
      setScanResult({ success: false, details: ['Could not reach the PFUMA/INOTHO API.'] });
    }
    setScanning(false);
  };

  const startEdit = (species, current) => { setEditing(species); setEditValue(String(current)); };

  const saveEdit = async (species) => {
    const price = parseFloat(editValue);
    if (!(price > 0)) return;
    setSavingEdit(true);
    try {
      const res = await fetch(`${API}/admin/market-rates/${species}`, {
        method: 'PATCH',
        headers: { Authorization: `Bearer ${currentUser.token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ price_per_kg_usd: price }),
      });
      if (res.ok) { setEditing(null); await load(); }
    } catch { /* offline */ }
    setSavingEdit(false);
  };

  const byspecies = Object.fromEntries(rates.map(r => [r.species, r]));

  return (
    <div className="space-y-4">
      <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <h3 className="text-sm font-bold text-gray-800">Livestock Market Rates</h3>
            <p className="text-xs text-gray-400 font-medium mt-0.5 max-w-xl">
              Per-kg live-weight rate used for every "Estimated Market Value" in the app, sourced from AMA Zimbabwe's
              real weekly market bulletin — not a certified appraisal, refreshed automatically roughly twice a month.
            </p>
          </div>
          <button onClick={runScan} disabled={scanning}
            className="flex items-center gap-2 px-4 py-2.5 bg-pfuma-green text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-green-700 transition disabled:opacity-50 shrink-0">
            <RefreshCw size={14} className={scanning ? 'animate-spin' : ''} />
            {scanning ? 'Scanning…' : 'Scan Market Now'}
          </button>
        </div>

        {scanResult && (
          <div className={`mt-4 rounded-xl border p-3.5 text-xs font-medium ${scanResult.success ? 'bg-pfuma-green/5 border-pfuma-green/20 text-gray-700' : 'bg-red-50 border-red-200 text-red-700'}`}>
            <p className="font-bold">{scanResult.success ? 'Scan complete' : 'Scan did not apply any changes'}</p>
            {scanResult.details?.map((d, i) => <p key={i} className="mt-0.5">{d}</p>)}
          </div>
        )}

        {loading ? (
          <p className="text-xs text-gray-400 font-medium italic text-center py-8">Loading…</p>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mt-4">
            {SPECIES_ORDER.map(species => {
              const r = byspecies[species];
              const isEditing = editing === species;
              return (
                <div key={species} className="border border-gray-100 rounded-xl p-4">
                  <p className="text-xs font-bold text-gray-400 uppercase tracking-wide">{species}</p>
                  {isEditing ? (
                    <div className="mt-1.5 flex items-center gap-1.5">
                      <span className="text-xs font-bold text-gray-400">$</span>
                      <input autoFocus type="number" step="0.01" value={editValue} onChange={e => setEditValue(e.target.value)}
                        className="w-20 px-2 py-1 bg-gray-50 rounded-lg border border-gray-200 text-sm font-bold outline-none focus:ring-2 focus:ring-pfuma-green/30" />
                      <span className="text-xs text-gray-400 font-medium">/kg</span>
                    </div>
                  ) : (
                    <p className="text-2xl font-bold text-gray-900 mt-1">${r ? Number(r.price_per_kg_usd).toFixed(2) : '—'}<span className="text-xs text-gray-400 font-medium">/kg</span></p>
                  )}
                  <p className="text-[0.6875rem] text-gray-400 font-medium mt-1.5 leading-relaxed line-clamp-2" title={r?.source}>
                    {r ? `${r.updated_by} · ${new Date(r.updated_at).toLocaleDateString()}` : 'Not set yet'}
                  </p>
                  <div className="mt-2">
                    {isEditing ? (
                      <div className="flex gap-2">
                        <button onClick={() => saveEdit(species)} disabled={savingEdit}
                          className="text-[0.6875rem] font-bold text-pfuma-green uppercase hover:underline disabled:opacity-50">Save</button>
                        <button onClick={() => setEditing(null)} className="text-[0.6875rem] font-bold text-gray-400 uppercase hover:underline">Cancel</button>
                      </div>
                    ) : (
                      <button onClick={() => startEdit(species, r?.price_per_kg_usd ?? '')} className="text-[0.6875rem] font-bold text-gray-400 uppercase hover:text-pfuma-green hover:underline">Edit manually</button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="bg-white border border-gray-100 rounded-2xl shadow-sm overflow-hidden">
        <div className="p-4 border-b border-gray-50">
          <h3 className="text-sm font-bold text-gray-800 flex items-center gap-2"><RefreshCw size={14} className="text-gray-400" /> Scan History</h3>
        </div>
        {scanLog.length === 0 ? (
          <p className="text-xs text-gray-400 font-medium italic text-center py-8">No scans yet — click "Scan Market Now" above to run the first one.</p>
        ) : (
          <div className="divide-y divide-gray-50">
            {scanLog.map(l => (
              <div key={l.id} className="flex items-start gap-3 p-4">
                {l.success ? <CheckCircle size={16} className="text-pfuma-green shrink-0 mt-0.5" /> : <XCircle size={16} className="text-red-400 shrink-0 mt-0.5" />}
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-bold text-gray-800">{new Date(l.scanned_at).toLocaleString()} <span className="text-gray-400 font-medium">— {l.triggered_by}</span></p>
                  <p className="text-xs text-gray-500 font-medium mt-0.5 break-words">{l.details}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

const DataImportTab = ({ currentUser }) => {
  const [sourceLabel, setSourceLabel] = useState('');
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [logs, setLogs] = useState([]);
  const [logsLoading, setLogsLoading] = useState(true);

  const loadLogs = useCallback(async () => {
    setLogsLoading(true);
    try {
      const res = await fetch(`${API}/admin/import-logs`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (res.ok) setLogs(await res.json());
    } catch { /* offline — leave empty, no fake fallback */ }
    setLogsLoading(false);
  }, [currentUser.token]);

  useEffect(() => { loadLogs(); }, [loadLogs]);

  const runImport = async (commit) => {
    if (!file || !sourceLabel.trim()) return;
    setBusy(true); setError('');
    try {
      const fd = new FormData();
      fd.append('csv_file', file);
      fd.append('source_label', sourceLabel);
      fd.append('commit', commit ? 'true' : 'false');
      const res = await fetch(`${API}/admin/import`, {
        method: 'POST', headers: { Authorization: `Bearer ${currentUser.token}` }, body: fd,
      });
      const data = await res.json();
      if (!res.ok) { setError(data.error || 'Import failed.'); setBusy(false); return; }
      setPreview(data);
      if (commit) await loadLogs();
    } catch { setError('Could not reach the PFUMA/INOTHO API.'); }
    setBusy(false);
  };

  return (
    <div className="space-y-4">
      <div className="bg-white border border-gray-100 rounded-2xl shadow-sm p-5 space-y-4">
        <div>
          <h3 className="text-sm font-bold text-gray-800">Import & Fuse External Data</h3>
          <p className="text-xs text-gray-400 font-medium mt-0.5">
            Upload a CSV (e.g. a DVS vet registry export, a ZRP roster) to verify and update matching accounts.
            Rows are matched to existing users by their <code className="bg-gray-100 px-1 rounded">national_id_number</code> column —
            every CSV must include one. Optional columns: <code className="bg-gray-100 px-1 rounded">license_number</code>,{' '}
            <code className="bg-gray-100 px-1 rounded">badge_number</code>, <code className="bg-gray-100 px-1 rounded">station</code>.
          </p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <input value={sourceLabel} onChange={e => setSourceLabel(e.target.value)} placeholder="Source name, e.g. DVS Vet Registry"
            className="px-3.5 py-2.5 bg-gray-50 rounded-xl border border-gray-200 text-sm font-medium outline-none focus:ring-2 focus:ring-pfuma-green/30" />
          <label className="flex items-center gap-2.5 px-3.5 py-2.5 bg-gray-50 rounded-xl border border-gray-200 text-sm font-medium cursor-pointer">
            <Upload size={15} className="text-gray-400 shrink-0" />
            <span className="truncate">{file ? file.name : 'Choose a .csv file…'}</span>
            <input type="file" accept=".csv" className="hidden" onChange={e => { setFile(e.target.files?.[0] || null); setPreview(null); setError(''); }} />
          </label>
        </div>
        {error && <p className="text-xs text-red-500 font-bold">{error}</p>}
        <div className="flex gap-3">
          <button onClick={() => runImport(false)} disabled={busy || !file || !sourceLabel.trim()}
            className="px-5 py-2.5 bg-white border-2 border-gray-200 rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-gray-50 transition disabled:opacity-50">
            {busy ? 'Working…' : 'Preview (Dry Run)'}
          </button>
          <button onClick={() => runImport(true)} disabled={busy || !preview || preview.committed}
            className="px-5 py-2.5 bg-pfuma-green text-white rounded-xl font-bold text-xs uppercase tracking-wide hover:bg-green-700 transition disabled:opacity-50">
            {busy ? 'Working…' : 'Confirm & Import'}
          </button>
        </div>

        {preview && (
          <div className={`rounded-xl border p-4 ${preview.committed ? 'bg-pfuma-green/5 border-pfuma-green/20' : 'bg-gray-50 border-gray-200'}`}>
            <p className="text-xs font-bold text-gray-800">
              {preview.committed ? 'Imported' : 'Preview — nothing written yet'}
            </p>
            <p className="text-xs text-gray-500 font-medium mt-1">
              {preview.row_count} row{preview.row_count !== 1 ? 's' : ''} · {preview.matched_count} matched to existing accounts · {preview.unmatched_count} unmatched
            </p>
            {preview.preview?.length > 0 && (
              <div className="mt-3 space-y-1.5">
                {preview.preview.map(m => (
                  <p key={m.id} className="text-xs text-gray-600 font-medium">— {m.full_name} ({m.role})</p>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="bg-white border border-gray-100 rounded-2xl shadow-sm overflow-hidden">
        <div className="p-4 border-b border-gray-50">
          <h3 className="text-sm font-bold text-gray-800 flex items-center gap-2"><Database size={14} className="text-gray-400" /> Import History</h3>
        </div>
        {logsLoading ? (
          <p className="text-xs text-gray-400 font-medium italic text-center py-8">Loading…</p>
        ) : logs.length === 0 ? (
          <p className="text-xs text-gray-400 font-medium italic text-center py-8">No imports yet.</p>
        ) : (
          <div className="divide-y divide-gray-50">
            {logs.map(l => (
              <div key={l.id} className="flex items-center gap-3 p-4">
                <FileSpreadsheet size={16} className="text-gray-300 shrink-0" />
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-bold text-gray-800">{l.source_label} <span className="text-gray-400 font-medium">— {l.filename}</span></p>
                  <p className="text-xs text-gray-500 font-medium">{l.matched_count}/{l.row_count} matched · by {l.admin_name} · {new Date(l.created_at).toLocaleString()}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

// Ratings moderation. Two distinct views (Codex phase 2): individual
// ratings (hide/restore one abusive or fake rating) and flagged USERS,
// whose visible average has fallen to 2.0 or below across 3+ ratings. A flag
// is a lead for a human to look at, never an automatic hide or suspension.
const RatingsTab = ({ currentUser, initialFilter = {} }) => {
  const [data, setData] = useState({ ratings: [], flagged_users: [] });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [view, setView] = useState(initialFilter.view === 'flagged' ? 'flagged' : 'ratings');
  const [statusFilter, setStatusFilter] = useState('');
  const [userFilter, setUserFilter] = useState(null); // { id, name }
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams();
    if (statusFilter) params.set('status', statusFilter);
    if (userFilter) params.set('user_id', userFilter.id);
    try {
      const res = await fetch(`${API}/admin/ratings?${params}`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (!res.ok) throw new Error();
      setData(await res.json());
      setLoadError(false);
    } catch { setLoadError(true); }
    setLoading(false);
  }, [currentUser.token, statusFilter, userFilter]);

  useEffect(() => { load(); }, [load]);

  const setStatus = async (r, status) => {
    let reason = '';
    if (status === 'hidden') {
      reason = window.prompt('Reason for hiding this rating (abusive, fake, off-topic…):', '');
      if (reason === null) return;
    }
    setBusyId(r.id);
    try {
      await fetch(`${API}/admin/ratings/${r.id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ status, reason }),
      });
      await load();
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  const flaggedCount = data.flagged_users.length;
  const activeFilters = [
    statusFilter && `Visibility: ${statusFilter === 'visible' ? 'Visible' : 'Hidden'}`,
    userFilter && `User: ${userFilter.name}`,
  ].filter(Boolean);
  const clearFilters = () => { setStatusFilter(''); setUserFilter(null); };

  const Stars = ({ n }) => (
    <span className="whitespace-nowrap">
      <span className="font-semibold text-gray-900 tabular-nums">{n} / 5</span>{' '}
      <span className="text-amber-500" aria-hidden="true">{'★'.repeat(n)}<span className="text-gray-300">{'★'.repeat(5 - n)}</span></span>
    </span>
  );
  const person = (name, role) => <><p className="text-gray-800">{name}</p><p className="text-xs text-gray-500 mt-0.5">{role}</p></>;
  const comment = r => (
    <div className="max-w-xs">
      {r.comment ? <p className="text-sm text-gray-700 line-clamp-2" title={r.comment}>“{r.comment}”</p> : <p className="text-xs text-gray-400">No comment</p>}
      {r.reply && <p className="text-xs text-gray-500 mt-1 line-clamp-1" title={r.reply}>Reply: {r.reply}</p>}
    </div>
  );
  const context = r => <span className="text-xs text-gray-600 whitespace-nowrap capitalize">{String(r.context_type || '').replace(/_/g, ' ')} #{r.context_id}</span>;
  const visibility = r => r.status === 'hidden'
    ? <Badge tone="red" title={r.hidden_reason || ''}>Hidden</Badge>
    : <Badge tone="green">Visible</Badge>;
  const action = r => r.status === 'visible'
    ? <ActionButton tone="danger" disabled={busyId === r.id} onClick={() => setStatus(r, 'hidden')}>Hide</ActionButton>
    : <ActionButton disabled={busyId === r.id} onClick={() => setStatus(r, 'visible')}>Restore</ActionButton>;

  const viewTabs = (
    <div role="tablist" className="inline-flex gap-1 p-1 rounded-xl bg-white border border-gray-200">
      {[['ratings', 'All ratings'], ['flagged', 'Flagged users']].map(([v, label]) => (
        <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)}
          className={`flex items-center gap-2 px-3.5 py-1.5 rounded-lg text-sm font-semibold transition ${view === v ? 'bg-bark-500 text-white' : 'text-gray-600 hover:text-gray-900'}`}>
          {label}
          {v === 'flagged' && flaggedCount > 0 && (
            <span className={`min-w-[1.25rem] h-5 px-1.5 rounded-full text-[0.6875rem] font-bold flex items-center justify-center ${view === v ? 'bg-white/20 text-white' : 'bg-red-100 text-red-700'}`}>{flaggedCount}</span>
          )}
        </button>
      ))}
    </div>
  );

  if (view === 'flagged') return (
    <TableFrame
      filters={viewTabs}
      help="A user is flagged when their visible average is 2.0 or below across at least 3 ratings. It's a lead to look into, not a decision: nothing is hidden or suspended automatically."
      count={flaggedCount} noun="flagged user" loading={loading} error={loadError} onRetry={load}
      emptyText="No users are flagged right now">
      <div className="hidden md:block overflow-x-auto">
        <table className="w-full">
          <thead><tr className="border-b border-gray-200/70">
            <Th>User</Th><Th>Role</Th><Th align="right">Average</Th><Th align="right">Ratings</Th><Th>Account</Th><Th align="right">Actions</Th>
          </tr></thead>
          <tbody className="divide-y divide-gray-100">
            {data.flagged_users.map(u => (
              <tr key={u.id} className="hover:bg-ivory/60">
                <Td><p className="font-semibold text-gray-900">{u.full_name}</p><p className="text-xs text-gray-500 mt-0.5">{u.phone}</p></Td>
                <Td>{u.role}</Td>
                <Td align="right" className="tabular-nums font-semibold text-red-700">{u.average.toFixed(1)} / 5</Td>
                <Td align="right" className="tabular-nums">{u.rating_count}</Td>
                <Td>{u.account_status === 'suspended' ? <Badge tone="red">Suspended</Badge> : <Badge tone="gray">Active</Badge>}</Td>
                <Td align="right">
                  <ActionButton onClick={() => { setUserFilter({ id: u.id, name: u.full_name }); setStatusFilter(''); setView('ratings'); }}>See their ratings</ActionButton>
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="md:hidden divide-y divide-gray-100">
        {data.flagged_users.map(u => (
          <MobileRow key={u.id} title={u.full_name} subtitle={u.phone}
            fields={[['Role', u.role], ['Average', `${u.average.toFixed(1)} / 5`], ['Ratings', u.rating_count], ['Account', u.account_status === 'suspended' ? 'Suspended' : 'Active']]}
            actions={<ActionButton onClick={() => { setUserFilter({ id: u.id, name: u.full_name }); setView('ratings'); }}>See their ratings</ActionButton>} />
        ))}
      </div>
    </TableFrame>
  );

  return (
    <TableFrame
      filters={<>
        {viewTabs}
        <Select label="Visibility" value={statusFilter} onChange={setStatusFilter}
          options={[['', 'Visible and hidden'], ['visible', 'Visible'], ['hidden', 'Hidden']]} />
      </>}
      count={data.ratings.length} noun="rating" activeFilters={activeFilters} onClear={clearFilters}
      loading={loading} error={loadError} onRetry={load} emptyText="No ratings yet">
      <div className="hidden md:block overflow-x-auto max-h-[70vh] overflow-y-auto">
        <table className="w-full">
          <thead><tr className="border-b border-gray-200/70">
            <Th>Date</Th><Th>Reviewer</Th><Th>Rated user</Th><Th>Score</Th><Th>Comment</Th><Th>Context</Th><Th>Visibility</Th><Th align="right">Actions</Th>
          </tr></thead>
          <tbody className="divide-y divide-gray-100">
            {data.ratings.map(r => (
              <tr key={r.id} className={`hover:bg-ivory/60 ${r.status === 'hidden' ? 'bg-gray-50/60' : ''}`}>
                <Td className="whitespace-nowrap tabular-nums"><span title={fmtDateTime(r.created_at)}>{fmtDate(r.created_at)}</span></Td>
                <Td>{person(r.rater_name, r.rater_role)}</Td>
                <Td>{person(r.ratee_name, r.ratee_role)}</Td>
                <Td><Stars n={r.stars} /></Td>
                <Td>{comment(r)}</Td>
                <Td>{context(r)}</Td>
                <Td>{visibility(r)}</Td>
                <Td align="right">{action(r)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="md:hidden divide-y divide-gray-100">
        {data.ratings.map(r => (
          <MobileRow key={r.id} title={<Stars n={r.stars} />} subtitle={`${r.rater_name} → ${r.ratee_name}`}
            fields={[['Date', fmtDate(r.created_at)], ['Context', context(r)], ['Visibility', visibility(r)], r.comment && ['Comment', r.comment]]}
            actions={action(r)} />
        ))}
      </div>
    </TableFrame>
  );
};

// ── OVERVIEW (landing page) ────────────────────────────────────────────────
// Built from Codex's design review (see HANDOFF.md): headline KPIs, then a
// "needs attention" queue where every row routes straight to the place the
// admin acts on it, then the three charts worth a glance. Counts come from
// GET /admin/summary; if that call fails we say "unavailable" rather than
// showing a reassuring-but-false zero.
const fmtNum = n => (n === null || n === undefined ? '—' : Number(n).toLocaleString());
const timeAgo = iso => {
  const d = new Date(iso.replace(' ', 'T'));
  if (isNaN(d)) return '';
  const h = Math.round((Date.now() - d.getTime()) / 36e5);
  if (h < 1) return 'just now';
  if (h < 24) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
};

const KpiCard = ({ label, value, icon: Icon, hint, tone = 'neutral', onClick }) => {
  const Tag = onClick ? 'button' : 'div';
  const alert = tone === 'alert' && Number(value) > 0;
  return (
    <Tag onClick={onClick}
      className={`group text-left rounded-2xl p-4 border transition-colors ${alert ? 'bg-red-50 border-red-200' : 'bg-white border-gray-200/70'} ${onClick ? 'hover:border-bark-500/40 cursor-pointer' : ''}`}>
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-gray-500">{label}</p>
        <span className={`w-7 h-7 rounded-lg flex items-center justify-center ${alert ? 'bg-red-100 text-red-600' : 'bg-bark-50 text-bark-500'}`}>
          <Icon size={14} aria-hidden="true" />
        </span>
      </div>
      <p className={`mt-2 text-[1.75rem] leading-none font-bold tabular-nums ${alert ? 'text-red-700' : 'text-gray-900'}`}>{fmtNum(value)}</p>
      {hint && <p className="mt-1.5 text-xs text-gray-400 font-medium">{hint}</p>}
    </Tag>
  );
};

const AttentionRow = ({ icon: Icon, count, title, sub, tone, actionLabel, onAction }) => {
  const zero = !count;
  const tones = {
    amber: 'bg-amber-50 text-amber-700',
    red: 'bg-red-50 text-red-600',
    bark: 'bg-bark-50 text-bark-500',
  };
  return (
    <div className="flex items-center gap-4 px-5 py-4">
      <span className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ${zero ? 'bg-gray-100 text-gray-400' : tones[tone]}`}>
        <Icon size={18} aria-hidden="true" />
      </span>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-semibold text-gray-900">
          <span className="tabular-nums">{fmtNum(count)}</span> {title}
        </p>
        <p className="text-xs text-gray-500 font-medium mt-0.5 sm:truncate">{zero ? 'Nothing waiting. All clear.' : sub}</p>
      </div>
      {!zero && onAction && (
        <button onClick={onAction}
          className="flex items-center gap-1 px-3.5 py-2 rounded-xl bg-bark-500 hover:bg-bark-600 text-white text-xs font-semibold transition shrink-0">
          {actionLabel} <ChevronRight size={14} aria-hidden="true" />
        </button>
      )}
      {zero && <CheckCircle size={18} className="text-green-600 shrink-0" aria-label="All clear" />}
    </div>
  );
};

const ChartCard = ({ title, sub, empty, children }) => (
  <div className="bg-white border border-gray-200/70 rounded-2xl p-5">
    <h3 className="text-sm font-semibold text-gray-900">{title}</h3>
    <p className="text-xs text-gray-500 font-medium mb-4">{sub}</p>
    {empty
      ? <p className="text-xs text-gray-400 font-medium italic text-center py-12">No data in this window yet.</p>
      : <div className="h-44">{children}</div>}
  </div>
);

const AXIS = { fontSize: 10, tick: { fill: '#968C82' }, tickLine: false, axisLine: false };
const TIP = { contentStyle: { borderRadius: 10, border: 'none', boxShadow: '0 4px 15px rgba(0,0,0,0.1)', fontSize: 12 } };

const OverviewTab = ({ currentUser, summary, summaryError, reloadSummary, navigate }) => {
  const [trends, setTrends] = useState(null);
  const [busyId, setBusyId] = useState(null);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API}/admin/trends`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
        if (res.ok) setTrends(await res.json());
      } catch { /* charts just stay in their loading state */ }
    })();
  }, [currentUser.token]);

  const verifyOutbreak = async (o, action) => {
    const msg = action === 'verify'
      ? `Confirm the ${o.disease_name} outbreak in ${o.province}? Every active farmer in ${o.province} will be alerted.`
      : `Reject this ${o.disease_name} report? It will NOT be broadcast, but the record stays for audit.`;
    if (!window.confirm(msg)) return;
    setBusyId(o.id);
    try {
      const res = await fetch(`${API}/outbreaks/${o.id}/verify`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${currentUser.token}` },
        body: JSON.stringify({ action }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) window.alert(data.error || 'Could not update this report.');
      await reloadSummary();
    } catch { window.alert('Could not reach the PFUMA/INOTHO API.'); }
    setBusyId(null);
  };

  if (summaryError && !summary) return (
    <div className="bg-white border border-gray-200/70 rounded-2xl p-10 text-center">
      <AlertTriangle size={26} className="mx-auto text-amber-500 mb-3" />
      <p className="text-sm font-semibold text-gray-900">Overview unavailable</p>
      <p className="text-xs text-gray-500 font-medium mt-1 mb-4">Couldn't load the platform summary. The numbers aren't zero; we just can't see them right now.</p>
      <button onClick={reloadSummary} className="px-4 py-2 rounded-xl bg-bark-500 text-white text-xs font-semibold">Try again</button>
    </div>
  );
  if (!summary) return <p className="text-xs text-gray-400 font-medium italic text-center py-16">Loading overview…</p>;

  const { kpis, needs_attention: na } = summary;
  const byRole = na.pending_verifications_by_role || {};
  const roleBreakdown = Object.entries(byRole).map(([r, n]) => `${n} ${r}`).join(' · ');

  return (
    <div className="space-y-8">
      {/* KPIs */}
      <section aria-label="Key numbers" className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        <KpiCard label="Active users" value={kpis.active_users} icon={Users} hint="Not suspended" onClick={() => navigate('people', 'users')} />
        <KpiCard label="Registered animals" value={kpis.total_animals} icon={ShieldCheck} hint="Digital passports" />
        <KpiCard label="Active listings" value={kpis.active_listings} icon={Package} hint="For sale now" onClick={() => navigate('marketplace', 'listings', { status: 'available' })} />
        <KpiCard label="Open orders" value={kpis.open_orders} icon={ShoppingCart} hint="Pending or dispatched" />
        <KpiCard label="Active outbreaks" value={kpis.active_outbreaks} icon={AlertTriangle} hint="Confirmed, not resolved" tone="alert" />
        <KpiCard label="Cooperatives" value={kpis.total_cooperatives} icon={Handshake} hint="Farmer groups" />
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
        {/* Needs attention */}
        <section className="xl:col-span-3 bg-white border border-gray-200/70 rounded-2xl overflow-hidden">
          <div className="px-5 pt-5 pb-3 flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-gray-900">Needs attention</h2>
              <p className="text-xs text-gray-500 font-medium">Work only an admin can do, oldest first</p>
            </div>
          </div>
          <div className="divide-y divide-gray-100">
            <AttentionRow icon={UserPlus} tone="amber" count={na.pending_verifications}
              title={na.pending_verifications === 1 ? 'account awaiting verification' : 'accounts awaiting verification'}
              sub={roleBreakdown || 'New signups waiting for an ID check'}
              actionLabel="Review" onAction={() => navigate('people', 'users', { verification: 'pending' })} />
            <AttentionRow icon={Shield} tone="amber" count={na.pending_police_nominations}
              title={na.pending_police_nominations === 1 ? 'police nomination' : 'police nominations'}
              sub="Only Admin can approve an officer account"
              actionLabel="Review" onAction={() => navigate('people', 'users', { verification: 'pending', role: 'Police' })} />
            <AttentionRow icon={Star} tone="red" count={na.flagged_users}
              title={na.flagged_users === 1 ? 'user with a low rating' : 'users with low ratings'}
              sub="Average of 2.0 or below. Look before acting; nothing is automatic"
              actionLabel="Check" onAction={() => navigate('marketplace', 'ratings', { view: 'flagged' })} />
          </div>

          {/* Outbreak reports awaiting verification: act inline */}
          <div className="border-t border-gray-100">
            <div className="px-5 pt-4 pb-2 flex items-center gap-2">
              <AlertTriangle size={15} className={na.pending_outbreaks ? 'text-red-600' : 'text-gray-400'} aria-hidden="true" />
              <h3 className="text-sm font-semibold text-gray-900">
                <span className="tabular-nums">{na.pending_outbreaks}</span> outbreak {na.pending_outbreaks === 1 ? 'report' : 'reports'} awaiting verification
              </h3>
            </div>
            {na.pending_outbreaks === 0 ? (
              <p className="px-5 pb-5 text-xs text-gray-500 font-medium">No unconfirmed reports. Confirming one alerts every farmer in that province.</p>
            ) : (
              <ul className="px-5 pb-5 space-y-2">
                {na.pending_outbreaks_list.map(o => (
                  <li key={o.id} className="rounded-xl border border-red-100 bg-red-50/40 p-3.5 flex flex-col sm:flex-row sm:items-center gap-3">
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-semibold text-gray-900">{o.disease_name} <span className="font-medium text-gray-500">· {o.district ? `${o.district}, ` : ''}{o.province}</span></p>
                      <p className="text-xs text-gray-500 font-medium mt-0.5">
                        Reported by {o.reported_by_name} ({o.reported_by_role}) · {timeAgo(o.created_at)}
                        {o.affected_farms ? ` · ${o.affected_farms} ${o.affected_farms === 1 ? 'farm' : 'farms'} affected` : ''}
                      </p>
                      {o.details && <p className="text-xs text-gray-600 mt-1 line-clamp-2">{o.details}</p>}
                    </div>
                    <div className="flex gap-2 shrink-0">
                      <button onClick={() => verifyOutbreak(o, 'reject')} disabled={busyId === o.id}
                        className="px-3 py-2 rounded-xl border border-gray-200 bg-white text-xs font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50">Reject</button>
                      <button onClick={() => verifyOutbreak(o, 'verify')} disabled={busyId === o.id}
                        className="px-3 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white text-xs font-semibold disabled:opacity-50">Confirm &amp; alert</button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        {/* For information */}
        <section className="xl:col-span-2 space-y-3">
          <div className="bg-white border border-gray-200/70 rounded-2xl p-5">
            <h2 className="text-base font-semibold text-gray-900">For your information</h2>
            <p className="text-xs text-gray-500 font-medium mb-3">Handled by others; no action needed from you</p>
            <dl className="divide-y divide-gray-100">
              <div className="flex items-center justify-between py-2.5">
                <dt className="text-sm text-gray-600 flex items-center gap-2"><Clock size={14} className="text-gray-400" aria-hidden="true" /> Listings awaiting police clearance</dt>
                <dd className="text-sm font-semibold tabular-nums text-gray-900">{fmtNum(na.listings_awaiting_clearance)}</dd>
              </div>
              <div className="flex items-center justify-between py-2.5">
                <dt className="text-sm text-gray-600 flex items-center gap-2"><Ban size={14} className="text-gray-400" aria-hidden="true" /> Suspended accounts</dt>
                <dd className="text-sm font-semibold tabular-nums text-gray-900">{fmtNum(na.suspended_users)}</dd>
              </div>
            </dl>
          </div>
          <div className="rounded-2xl bg-bark-50 border border-bark-100 p-4 flex gap-3">
            <Info size={16} className="text-bark-500 shrink-0 mt-0.5" aria-hidden="true" />
            <p className="text-xs text-bark-700 font-medium leading-relaxed">
              Counts match the pages they link to. Click a row to land on exactly those records, already filtered.
            </p>
          </div>
        </section>
      </div>

      {/* Charts */}
      <section aria-label="Trends" className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {!trends ? (
          <p className="lg:col-span-3 text-xs text-gray-400 font-medium italic text-center py-10">Loading charts…</p>
        ) : (<>
          <ChartCard title="New signups" sub="Accounts per week · last 8 weeks" empty={!trends.signups_per_week.length}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={trends.signups_per_week} margin={{ top: 4, right: 4, bottom: 0, left: -24 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                <XAxis dataKey="week" {...AXIS} />
                <YAxis allowDecimals={false} {...AXIS} />
                <Tooltip {...TIP} />
                <Area type="monotone" dataKey="signups" name="Signups" stroke="#7A3F0B" fill="#7A3F0B22" strokeWidth={2.5} />
              </AreaChart>
            </ResponsiveContainer>
          </ChartCard>
          <ChartCard title="Animals registered" sub="New passports per week · last 8 weeks" empty={!trends.animals_per_week.length}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={trends.animals_per_week} margin={{ top: 4, right: 4, bottom: 0, left: -24 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                <XAxis dataKey="week" {...AXIS} />
                <YAxis allowDecimals={false} {...AXIS} />
                <Tooltip {...TIP} />
                <Area type="monotone" dataKey="animals" name="Animals" stroke="#A65312" fill="#A6531222" strokeWidth={2.5} />
              </AreaChart>
            </ResponsiveContainer>
          </ChartCard>
          <ChartCard title="Listings by category" sub="All marketplace listings" empty={!trends.listings_by_category.length}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={trends.listings_by_category} margin={{ top: 4, right: 4, bottom: 0, left: -24 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#EFE8DD" vertical={false} />
                <XAxis dataKey="category" {...AXIS} />
                <YAxis allowDecimals={false} {...AXIS} />
                <Tooltip {...TIP} cursor={{ fill: '#F7F3ED' }} />
                <Bar dataKey="total" name="Listings" fill="#7A3F0B" radius={[6, 6, 0, 0]} maxBarSize={42} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>
        </>)}
      </section>
    </div>
  );
};

// ── NAVIGATION: five job-based sections (Codex IA, HANDOFF.md) ─────────────
const SECTIONS = [
  { id: 'overview',    label: 'Overview',    icon: LayoutDashboard, title: 'Overview',    sub: 'Platform health and the work waiting for you' },
  { id: 'people',      label: 'People',      icon: Users,           title: 'People',      sub: 'Accounts, verification and moderation',
    subs: [{ id: 'users', label: 'Users' }] },
  { id: 'marketplace', label: 'Marketplace', icon: Store,           title: 'Marketplace', sub: 'Listings and trust between traders',
    subs: [{ id: 'listings', label: 'Listings' }, { id: 'ratings', label: 'Ratings' }] },
  { id: 'insights',    label: 'Insights',    icon: BarChart3,       title: 'Insights',    sub: 'Growth and activity across the platform',
    subs: [{ id: 'trends', label: 'Trends' }] },
  { id: 'collars',     label: 'Collars',     icon: RadioTower,      title: 'GPS collars', sub: 'Register GA5067 collars, connect them and print stickers',
    subs: [{ id: 'collars', label: 'Collars' }] },
  { id: 'operations',  label: 'Operations',  icon: Wrench,          title: 'Operations',  sub: 'Recent events, data import and market prices',
    subs: [{ id: 'activity', label: 'Activity' }, { id: 'import', label: 'Data Import' }, { id: 'market-rates', label: 'Market Rates' }] },
];

const AdminDashboard = ({ currentUser, onLogout }) => {
  const [section, setSection] = useState('overview');
  const [sub, setSub] = useState(null);
  const [filter, setFilter] = useState({});
  // Bumping this remounts the target tab so a deep link's filter applies
  // even when the admin is already on that tab.
  const [navKey, setNavKey] = useState(0);
  const [summary, setSummary] = useState(null);
  const [summaryError, setSummaryError] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const res = await fetch(`${API}/admin/summary`, { headers: { Authorization: `Bearer ${currentUser.token}` } });
      if (!res.ok) throw new Error();
      setSummary(await res.json());
      setSummaryError(false);
    } catch { setSummaryError(true); }
  }, [currentUser.token]);

  useEffect(() => { loadSummary(); }, [loadSummary]);

  const navigate = (sectionId, subId = null, f = {}) => {
    const s = SECTIONS.find(x => x.id === sectionId);
    setSection(sectionId);
    setSub(subId || s?.subs?.[0]?.id || null);
    setFilter(f);
    setNavKey(k => k + 1);
    setMenuOpen(false);
    if (sectionId === 'overview') loadSummary();
  };

  const current = SECTIONS.find(s => s.id === section);
  const activeSub = sub || current.subs?.[0]?.id;
  const na = summary?.needs_attention;
  const badges = na ? {
    people: na.pending_verifications,
    marketplace: na.flagged_users,
    overview: na.pending_outbreaks,
  } : {};
  const BADGE_MEANING = {
    people: 'accounts awaiting verification',
    marketplace: 'flagged users (low ratings)',
    overview: 'outbreak reports awaiting verification',
  };
  // Same counts on the sub-tabs, so it's clear what a sidebar badge refers to.
  const subBadges = na ? { users: na.pending_verifications, ratings: na.flagged_users } : {};

  const NavList = () => (
    <nav aria-label="Admin sections" className="space-y-1">
      {SECTIONS.map(s => {
        const active = s.id === section;
        const badge = badges[s.id];
        return (
          <button key={s.id} onClick={() => navigate(s.id)}
            aria-current={active ? 'page' : undefined}
            className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition ${active ? 'bg-white/[0.09] text-white' : 'text-white/60 hover:text-white hover:bg-white/[0.05]'}`}>
            <s.icon size={17} aria-hidden="true" className={active ? 'text-amber-300' : ''} />
            <span className="flex-1 text-left">{s.label}</span>
            {badge > 0 && (
              <span className="min-w-[1.375rem] h-[1.375rem] px-1.5 rounded-full bg-amber-400 text-bark-900 text-[0.6875rem] font-bold flex items-center justify-center tabular-nums"
                title={`${badge} ${BADGE_MEANING[s.id]}`} aria-label={`${badge} ${BADGE_MEANING[s.id]}`}>{badge}</span>
            )}
          </button>
        );
      })}
    </nav>
  );

  return (
    <div className="flex h-screen bg-ivory font-sans">
      {/* Sidebar (desktop) */}
      <aside className="hidden lg:flex w-60 shrink-0 flex-col bg-bark-900 px-3 py-5">
        <div className="flex items-center gap-3 px-2 mb-7">
          <div className="w-9 h-9 bg-bark-500 rounded-xl flex items-center justify-center">
            <ShieldCheck size={18} className="text-amber-300" aria-hidden="true" />
          </div>
          <div>
            <p className="text-white font-extrabold text-[0.9375rem] leading-none tracking-tight">PFUMA/INOTHO</p>
            <p className="text-white/45 text-xs font-medium mt-1">Admin console</p>
          </div>
        </div>
        <NavList />
        <div className="mt-auto pt-4 border-t border-white/10">
          <p className="px-3 text-white/70 text-xs font-semibold truncate">{currentUser?.name || currentUser?.full_name || 'Admin'}</p>
          <button onClick={onLogout} className="mt-2 w-full flex items-center gap-2 px-3 py-2 rounded-xl text-white/60 hover:text-white hover:bg-red-600/25 text-xs font-semibold transition">
            <LogOut size={14} aria-hidden="true" /> Sign out
          </button>
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        {/* Top bar (mobile) */}
        <div className="lg:hidden bg-bark-900 px-4 py-3 flex items-center justify-between shrink-0">
          <button onClick={() => setMenuOpen(o => !o)} aria-expanded={menuOpen} aria-label={menuOpen ? 'Close menu' : 'Open menu'}
            className="p-2 -ml-2 text-white/80">{menuOpen ? <X size={20} /> : <Menu size={20} />}</button>
          <p className="text-white font-extrabold text-sm tracking-tight">PFUMA/INOTHO Admin</p>
          <button onClick={onLogout} className="flex items-center gap-1.5 px-2.5 py-1.5 -mr-1 rounded-lg text-white/75 hover:text-white text-xs font-semibold">
            <LogOut size={15} aria-hidden="true" /> Sign out
          </button>
        </div>
        {menuOpen && <div className="lg:hidden bg-bark-900 px-3 pb-3 border-t border-white/10"><NavList /></div>}

        <main className="flex-1 overflow-y-auto">
          <div className="max-w-[1400px] mx-auto px-4 sm:px-6 lg:px-8 py-6 lg:py-8">
            <header className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-6">
              <div>
                <h1 className="text-2xl lg:text-[1.75rem] font-bold text-gray-900 tracking-tight">{current.title}</h1>
                <p className="text-sm text-gray-500 font-medium mt-1">{current.sub}</p>
              </div>
              {section === 'overview' && (
                <div className="flex items-center gap-3 text-xs text-gray-500 font-medium">
                  {summary?.as_of && <span>Updated {new Date(summary.as_of).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>}
                  <button onClick={loadSummary} className="flex items-center gap-1.5 px-3 py-2 rounded-xl border border-gray-200 bg-white hover:bg-gray-50 text-gray-700 font-semibold">
                    <RefreshCw size={13} aria-hidden="true" /> Refresh
                  </button>
                </div>
              )}
            </header>

            {current.subs && current.subs.length > 1 && (
              <div role="tablist" className="inline-flex gap-1 p-1 mb-6 rounded-xl bg-cream">
                {current.subs.map(s => (
                  <button key={s.id} role="tab" aria-selected={activeSub === s.id}
                    onClick={() => { setSub(s.id); setFilter({}); }}
                    className={`px-4 py-2 rounded-lg text-sm font-semibold transition ${activeSub === s.id ? 'bg-white text-gray-900 shadow-sm' : 'text-gray-500 hover:text-gray-800'}`}>
                    {s.label}
                    {subBadges[s.id] > 0 && (
                      <span className="ml-2 min-w-[1.25rem] h-5 px-1.5 inline-flex items-center justify-center rounded-full bg-amber-400 text-bark-900 text-[0.6875rem] font-bold tabular-nums"
                        title={`${subBadges[s.id]} ${s.id === 'users' ? 'awaiting verification' : 'flagged users'}`}>{subBadges[s.id]}</span>
                    )}
                  </button>
                ))}
              </div>
            )}

            <div key={navKey}>
              {section === 'overview' && (
                <OverviewTab currentUser={currentUser} summary={summary} summaryError={summaryError}
                  reloadSummary={loadSummary} navigate={navigate} />
              )}
              {activeSub === 'users' && <UsersTab currentUser={currentUser} initialFilter={filter} />}
              {activeSub === 'listings' && <ListingsTab currentUser={currentUser} initialFilter={filter} />}
              {activeSub === 'ratings' && <RatingsTab currentUser={currentUser} initialFilter={filter} />}
              {activeSub === 'trends' && <TrendsTab currentUser={currentUser} />}
              {activeSub === 'activity' && <ActivityTab currentUser={currentUser} />}
              {activeSub === 'import' && <DataImportTab currentUser={currentUser} />}
              {activeSub === 'market-rates' && <MarketRatesTab currentUser={currentUser} />}
              {activeSub === 'collars' && <CollarsAdminTab currentUser={currentUser} />}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
};

export default AdminDashboard;
