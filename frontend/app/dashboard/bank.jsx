"use client";
/**
 * dashboard/bank.jsx — rubrique « Banque » du tableau de bord (Ventes & clôture → Banque).
 *
 * Le restaurateur relie son compte professionnel par Ponto (Isabel) : lecture seule, accord donné chez sa banque.
 * L'application affiche ensuite soldes et mouvements, et produit un relevé PDF pour la comptabilité.
 * Source : /api/v1/banking/ (réservé au titulaire du restaurant). Sans réglages Ponto côté serveur, la rubrique
 * n'apparaît pas.
 *
 *   <SalesWithBank/>  onglets Ventes | Banque — rend <SalesPage/> seul quand la banque n'est pas disponible
 */
import { useCallback, useEffect, useState } from "react";
import { get, post, downloadFile, fmtDate, fmtDateTime, todayISO, Ic } from "./shared";
import { SalesPage } from "./management";
import { confirmDialog } from "../../lib/confirm";

export const BANK_OPEN_KEY = "pickeatgo_bank_open";        // posé par la page de retour de Ponto : ouvrir l'onglet Banque
export const BANK_NOTICE_KEY = "pickeatgo_bank_notice";    // message à afficher une fois au retour

const euro = (v, currency = "EUR") => {
  const n = parseFloat(v || 0);
  return `${n.toLocaleString("fr-BE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency === "EUR" ? "€" : currency}`;
};
const iban = (ref) => /^[A-Z]{2}\d{2}[A-Z0-9]+$/.test(ref || "") ? ref.replace(/(.{4})/g, "$1 ").trim() : (ref || "");
const monthStart = (shift = 0) => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() + shift, 1); };
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const PERIODS = [
  ["month", "Ce mois", () => [iso(monthStart()), todayISO()]],
  ["previous", "Mois dernier", () => { const a = monthStart(-1), b = monthStart(); b.setDate(0); return [iso(a), iso(b)]; }],
  ["90", "90 jours", () => { const a = new Date(); a.setDate(a.getDate() - 89); return [iso(a), todayISO()]; }],
  ["custom", "Personnalisé", null],
];
const longDate = (v) => new Date(`${String(v).slice(0, 10)}T12:00:00`).toLocaleDateString("fr-BE", { day: "numeric", month: "long", year: "numeric" });   // dans une phrase : pas d'abréviation
const daysUntil = (isoDate) => isoDate ? Math.ceil((new Date(isoDate) - new Date()) / 86400000) : null;

export function useBankState(restaurant) {
  const [state, setState] = useState(null);
  const reload = useCallback(() => get(`/banking/?restaurant=${restaurant.id}`).then(setState).catch(() => setState({ available: false, connected: false })), [restaurant.id]);
  useEffect(() => { reload(); }, [reload]);
  return [state, setState, reload];
}

/** Onglets Ventes | Banque. Sans banque disponible sur l'instance, seules les ventes s'affichent, comme avant. */
export function SalesWithBank({ restaurant, showToast, refreshKey = 0 }) {
  const [state, setState] = useBankState(restaurant);
  const [section, setSection] = useState("sales");
  useEffect(() => {
    try {
      if (sessionStorage.getItem(BANK_OPEN_KEY)) { sessionStorage.removeItem(BANK_OPEN_KEY); setSection("bank"); }
      const notice = sessionStorage.getItem(BANK_NOTICE_KEY);
      if (notice) { sessionStorage.removeItem(BANK_NOTICE_KEY); const n = JSON.parse(notice); showToast(n.text, n.ok ? "success" : "error"); }
    } catch {}
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const enabled = !!state && (state.available || state.connected);
  if (!enabled) return <SalesPage restaurant={restaurant} showToast={showToast} refreshKey={refreshKey} />;
  const alert = state.connection?.needs_reconnect;
  return (
    <div>
      <div style={{ display: "flex", gap: 4, background: "#fff", border: "1.5px solid var(--border)", borderRadius: 12, padding: 4, marginBottom: 16, width: "fit-content", maxWidth: "100%" }}>
        {[["sales", "Ventes", "sales"], ["bank", "Banque", "cash"]].map(([k, l, icon]) => (
          <button key={k} className={`mini-tab ${section === k ? "active" : ""}`} style={{ padding: "8px 14px", fontSize: 13, display: "flex", alignItems: "center", gap: 6 }} onClick={() => setSection(k)}>
            <Ic n={icon} s={14} />{l}{k === "bank" && alert && <span className="sb-badge" style={{ position: "static", marginLeft: 2 }}>!</span>}
          </button>
        ))}
      </div>
      {section === "sales"
        ? <SalesPage restaurant={restaurant} showToast={showToast} refreshKey={refreshKey} />
        : <BankPage restaurant={restaurant} state={state} setState={setState} showToast={showToast} />}
    </div>
  );
}

function Notice({ tone = "info", children }) {
  const c = { info: ["#EFF6FF", "#BFDBFE", "#1E3A8A"], warn: ["#FFFBEB", "#FDE68A", "#92400E"], danger: ["#FEF2F2", "#FECACA", "#991B1B"] }[tone];
  return <div role="note" style={{ background: c[0], border: `1px solid ${c[1]}`, color: c[2], borderRadius: 12, padding: "12px 14px", fontSize: 13, lineHeight: 1.5, marginBottom: 16, display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>{children}</div>;
}

function ConnectCard({ restaurant, sandbox, showToast, label = "Connecter ma banque" }) {
  const [busy, setBusy] = useState(false);
  const start = async () => {
    setBusy(true);
    try { const r = await post("/banking/connect/", { restaurant: restaurant.id }); window.location.href = r.authorization_url; }
    catch (e) { showToast(e.message, "error"); setBusy(false); }
  };
  return (
    <div className="card" style={{ maxWidth: 640 }}>
      <div className="card-hd"><h3 className="card-title">🏦 Relier votre compte bancaire professionnel</h3></div>
      <p style={{ fontSize: 14, lineHeight: 1.6, color: "var(--text)", marginBottom: 12 }}>
        Retrouvez ici vos entrées et sorties d'argent, à côté de vos ventes, et exportez-les en PDF pour votre comptable.
      </p>
      <ul style={{ margin: "0 0 16px 18px", fontSize: 13, lineHeight: 1.7, color: "var(--text-soft)" }}>
        <li><strong style={{ color: "var(--text)" }}>Lecture seule</strong> : l'application consulte soldes et mouvements, elle ne peut faire aucun paiement.</li>
        <li>La connexion passe par <strong style={{ color: "var(--text)" }}>Ponto</strong>, un service d'Isabel. Vous y créez ou ouvrez votre compte Ponto, puis vous donnez votre accord chez votre banque. Vos codes bancaires ne passent jamais par cette application.</li>
        <li>Vous choisissez les comptes partagés et pouvez tout déconnecter à tout moment : vos données bancaires sont alors effacées d'ici.</li>
      </ul>
      {sandbox && <Notice tone="warn">Mode démonstration : la connexion utilise le bac à sable de Ponto, avec des comptes et des mouvements fictifs.</Notice>}
      <button className="btn-primary" onClick={start} disabled={busy}>{busy ? "Ouverture de Ponto…" : label}</button>
    </div>
  );
}

function BankPage({ restaurant, state, setState, showToast }) {
  const conn = state.connection;
  const sandbox = state.environment === "sandbox";
  const [period, setPeriod] = useState("month");
  const [[from, to], setRange] = useState(PERIODS[0][2]());
  const [account, setAccount] = useState("");
  const [direction, setDirection] = useState("");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");          // valeur appliquée (après une courte pause de saisie)
  const [data, setData] = useState(null);
  const [rows, setRows] = useState([]);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [working, setWorking] = useState(false);

  useEffect(() => { const t = setTimeout(() => setSearch(query.trim()), 350); return () => clearTimeout(t); }, [query]);
  const base = `restaurant=${restaurant.id}&from=${from}&to=${to}${account ? `&account=${account}` : ""}`;
  const load = useCallback(async (p = 1) => {
    if (!conn) return;
    setLoading(true);
    try {
      const d = await get(`/banking/transactions/?${base}${direction ? `&direction=${direction}` : ""}${search ? `&q=${encodeURIComponent(search)}` : ""}&page=${p}`);
      setData(d); setPage(p); setRows(prev => (p === 1 ? d.results : [...prev, ...d.results]));
    } catch (e) { showToast(e.message, "error"); }
    finally { setLoading(false); }
  }, [base, direction, search, !!conn]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(1); }, [load]);

  if (!conn) return <ConnectCard restaurant={restaurant} sandbox={sandbox} showToast={showToast} />;

  const pickPeriod = (key) => { setPeriod(key); const p = PERIODS.find(x => x[0] === key); if (p[2]) setRange(p[2]()); };
  const sync = async () => {
    setSyncing(true);
    try {
      const r = await post("/banking/sync/", { restaurant: restaurant.id });
      setState(r); showToast(r.result.new_transactions ? `${r.result.new_transactions} nouveau(x) mouvement(s) importé(s)` : "Aucun nouveau mouvement pour l'instant. Une relecture de votre banque est demandée : réessayez dans une minute."); load(1);
    } catch (e) { showToast(e.message, "error"); get(`/banking/?restaurant=${restaurant.id}`).then(setState).catch(() => {}); }
    finally { setSyncing(false); }
  };
  const exportPdf = async () => {
    setExporting(true);
    try { await downloadFile(`/banking/statement/?${base}&type=pdf`, `mouvements-bancaires-${from}-${to}.pdf`); }
    catch (e) { showToast(e.message, "error"); }
    finally { setExporting(false); }
  };
  const reauthorize = async (acc) => {
    setWorking(true);
    try { const r = await post("/banking/reauthorize/", { restaurant: restaurant.id, account: acc.id }); try { sessionStorage.setItem("pickeatgo_bank_reauth", "1"); } catch {} window.location.href = r.redirect_url; }
    catch (e) { showToast(e.message, "error"); setWorking(false); }
  };
  const disconnect = async () => {
    if (!(await confirmDialog({ title: "Déconnecter votre banque ?", message: "L'application n'aura plus accès à vos comptes, et les soldes et mouvements déjà importés seront effacés d'ici.\n\nVous pourrez la reconnecter plus tard.", confirm: "Déconnecter", danger: true }))) return;
    setWorking(true);
    try { const r = await post("/banking/disconnect/", { restaurant: restaurant.id }); setState(r); showToast(r.detail, r.confirmed ? "success" : "error"); }
    catch (e) { showToast(e.message, "error"); }
    finally { setWorking(false); }
  };

  const accounts = conn.accounts || [];
  const active = accounts.filter(a => a.is_active);
  const expiring = active.filter(a => { const d = daysUntil(a.authorization_expires_at); return d !== null && d <= 14; });
  const t = data?.totals;
  const more = data && rows.length < data.count;

  return (
    <div className="fade-in">
      {sandbox && <Notice tone="warn">Mode démonstration : comptes et mouvements fictifs du bac à sable Ponto.</Notice>}
      {conn.needs_reconnect && (
        <Notice tone="danger">
          <span style={{ flex: "1 1 240px" }}><strong>La connexion à votre banque doit être refaite.</strong> L'autorisation a expiré ou a été retirée dans Ponto. Vos mouvements déjà importés restent affichés.</span>
          <ReconnectButton restaurant={restaurant} showToast={showToast} />
        </Notice>
      )}
      {!conn.needs_reconnect && expiring.map(a => (
        <Notice key={a.id} tone="warn">
          <span style={{ flex: "1 1 240px" }}><strong>{a.name}</strong> : votre banque redemandera votre accord {daysUntil(a.authorization_expires_at) <= 0 ? "dès maintenant" : `le ${longDate(a.authorization_expires_at)}`}. Renouvelez-le pour ne pas interrompre l'import.</span>
          <button className="btn-secondary" disabled={working} onClick={() => reauthorize(a)}>Renouveler l'accord</button>
        </Notice>
      ))}

      <div className="bank-accounts">
        {accounts.map(a => (
          <div key={a.id} className="card bank-account" style={{ opacity: a.is_active ? 1 : .6 }}>
            <p className="kpi-label">{a.institution || "Compte bancaire"}{!a.is_active && " · retiré de l'autorisation"}</p>
            <p className="bank-balance">{a.current_balance !== null ? euro(a.current_balance, a.currency) : "—"}</p>
            <p style={{ fontSize: 13, fontWeight: 700, color: "var(--text)", overflowWrap: "anywhere" }}>{a.name}</p>
            <p style={{ fontSize: 12, color: "var(--text-soft)", fontFamily: "ui-monospace, Menlo, monospace", overflowWrap: "anywhere" }}>{iban(a.reference)}</p>
            <p style={{ fontSize: 11, color: "#94A3B8", marginTop: 6 }}>{a.synchronized_at ? `Lu auprès de la banque le ${fmtDateTime(a.synchronized_at)}` : "Pas encore lu auprès de la banque"}</p>
          </div>
        ))}
        {accounts.length === 0 && <div className="card"><p style={{ fontSize: 13, color: "var(--text-soft)" }}>Aucun compte n'est partagé pour l'instant. Ajoutez un compte bancaire dans votre espace Ponto, puis touchez « Actualiser ».</p></div>}
      </div>

      <div className="filter-row" style={{ alignItems: "center" }}>
        {PERIODS.map(([k, l]) => <button key={k} className={`filter-chip ${period === k ? "active" : ""}`} onClick={() => pickPeriod(k)}>{l}</button>)}
        {period === "custom" && (
          <>
            <input type="date" className="fi" style={{ width: "auto" }} value={from} max={to} onChange={e => setRange([e.target.value, to])} aria-label="Du" />
            <span style={{ color: "var(--text-soft)" }}>→</span>
            <input type="date" className="fi" style={{ width: "auto" }} value={to} min={from} max={todayISO()} onChange={e => setRange([from, e.target.value])} aria-label="Au" />
          </>
        )}
      </div>
      <div className="filter-row" style={{ alignItems: "center" }}>
        {accounts.length > 1 && (
          <select className="fi" style={{ width: "auto" }} value={account} onChange={e => setAccount(e.target.value)} aria-label="Compte">
            <option value="">Tous les comptes</option>
            {accounts.map(a => <option key={a.id} value={a.id}>{a.name}{a.reference ? ` · ${a.reference.slice(-4)}` : ""}</option>)}
          </select>
        )}
        {[["", "Tout"], ["in", "Entrées"], ["out", "Sorties"]].map(([k, l]) => <button key={k} className={`filter-chip ${direction === k ? "active" : ""}`} onClick={() => setDirection(k)}>{l}</button>)}
        <div style={{ display: "flex", alignItems: "center", gap: 6, background: "#fff", border: "1.5px solid var(--border)", borderRadius: 10, padding: "6px 10px", flex: "1 1 160px", maxWidth: 280 }}>
          <Ic n="search" s={14} c="#94A3B8" /><input className="bare-input" value={query} onChange={e => setQuery(e.target.value)} placeholder="Rechercher…" style={{ border: "none", outline: "none", fontSize: 13, fontFamily: "inherit", width: "100%", minWidth: 0, background: "transparent" }} />
        </div>
        <div style={{ display: "flex", gap: 8, marginLeft: "auto", flexWrap: "wrap" }}>
          <button className="pill-btn" onClick={sync} disabled={syncing || conn.needs_reconnect}><Ic n="refresh" s={13} /> {syncing ? "Lecture…" : "Actualiser"}</button>
          <button className="pill-btn" onClick={exportPdf} disabled={exporting}><Ic n="download" s={13} /> {exporting ? "Préparation…" : "PDF"}</button>
        </div>
      </div>

      <div className="kpi-row">
        <div className="kpi-card"><p className="kpi-label">Entrées</p><p className="kpi-val" style={{ color: "#15803D" }}>{t ? euro(t.in) : "…"}</p></div>
        <div className="kpi-card"><p className="kpi-label">Sorties</p><p className="kpi-val" style={{ color: "#B91C1C" }}>{t ? euro(t.out) : "…"}</p></div>
        <div className="kpi-card"><p className="kpi-label">Solde de la période</p><p className="kpi-val">{t ? euro(t.net) : "…"}</p><p className="kpi-sub">{data ? `${data.count} mouvement(s)` : ""}</p></div>
      </div>

      <div className="card">
        <div className="card-hd"><h3 className="card-title">Mouvements</h3><span style={{ fontSize: 12, color: "var(--text-soft)" }}>{conn.last_sync_at ? `Dernier import : ${fmtDateTime(conn.last_sync_at)}` : ""}</span></div>
        {rows.length === 0 ? <div className="empty-msg">{loading ? "Chargement…" : "Aucun mouvement sur cette période."}</div> : (
          <div className="tbl-wrap"><table className="tbl tbl-cards">
            <thead><tr><th>Date</th><th>Libellé</th><th style={{ textAlign: "right" }}>Montant</th></tr></thead>
            <tbody>{rows.map(r => {
              const n = parseFloat(r.amount);
              return (
                <tr key={r.id}>
                  <td data-label="Date" style={{ whiteSpace: "nowrap" }}>{r.date ? fmtDate(r.date) : "—"}</td>
                  <td data-label="Libellé" style={{ overflowWrap: "anywhere" }}>{r.label}</td>
                  <td data-label="Montant" style={{ textAlign: "right", fontWeight: 700, whiteSpace: "nowrap", color: n < 0 ? "#B91C1C" : "#15803D" }}>{n > 0 ? "+" : ""}{euro(r.amount, r.currency)}</td>
                </tr>
              );
            })}</tbody>
          </table></div>
        )}
        {more && <button className="btn-secondary" style={{ marginTop: 12, width: "100%" }} disabled={loading} onClick={() => load(page + 1)}>{loading ? "Chargement…" : `Afficher la suite (${data.count - rows.length} restant(s))`}</button>}
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-hd"><h3 className="card-title">Connexion</h3></div>
        <p style={{ fontSize: 13, color: "var(--text-soft)", lineHeight: 1.6, marginBottom: 12 }}>
          {conn.organization_name ? <>Reliée à <strong style={{ color: "var(--text)" }}>{conn.organization_name}</strong> dans Ponto</> : "Reliée à Ponto"} depuis le {longDate(conn.connected_at)}. Lecture seule. Les comptes partagés se gèrent dans votre espace Ponto ; Ponto relit votre banque plusieurs fois par jour.
        </p>
        <button className="btn-secondary" style={{ color: "#DC2626" }} disabled={working} onClick={disconnect}>Déconnecter ma banque</button>
      </div>
    </div>
  );
}

function ReconnectButton({ restaurant, showToast }) {
  const [busy, setBusy] = useState(false);
  const start = async () => {
    setBusy(true);
    try { const r = await post("/banking/connect/", { restaurant: restaurant.id }); window.location.href = r.authorization_url; }
    catch (e) { showToast(e.message, "error"); setBusy(false); }
  };
  return <button className="btn-primary" onClick={start} disabled={busy}>{busy ? "Ouverture de Ponto…" : "Reconnecter ma banque"}</button>;
}

export const BANK_CSS = `
  .bank-accounts{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px;margin-bottom:16px;}
  .bank-account{min-width:0;}
  .bank-balance{font-family:'Sora',sans-serif;font-size:24px;font-weight:800;color:var(--text);margin:4px 0 6px;overflow-wrap:anywhere;}
`;
