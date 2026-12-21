"use client";
/**
 * admin/instance.jsx — Fiche de l'instance (console éditeur, mode mono-restaurant).
 * Source : GET /api/v1/branding/instance/ (réservé au rôle administration).
 * Affiche : licencié, domaine, version déployée, date de mise en service, état des services
 * (base, Redis, Cloudinary, SMTP, clés push), activité et journal technique récent.
 */
import { useEffect, useState } from "react";

const fmtDate = (iso) => iso ? new Date(iso).toLocaleString("fr-BE", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
const fmtDay = (iso) => iso ? new Date(iso).toLocaleDateString("fr-BE", { day: "2-digit", month: "long", year: "numeric" }) : "—";

function Dot({ ok, label, detail }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "9px 12px", borderRadius: 10, background: ok ? "#F0FDF4" : "#FEF2F2", border: `1px solid ${ok ? "#BBF7D0" : "#FECACA"}` }}>
      <span style={{ width: 9, height: 9, borderRadius: "50%", background: ok ? "#16A34A" : "#DC2626", flexShrink: 0 }} />
      <span style={{ fontSize: 13, fontWeight: 700, color: "#1E293B" }}>{label}</span>
      <span style={{ fontSize: 12, color: "#64748B", marginLeft: "auto", textAlign: "right", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 220 }}>{detail}</span>
    </div>
  );
}

function Row({ k, v, mono = false }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, padding: "7px 0", borderBottom: "1px solid #F1F5F9", fontSize: 13 }}>
      <span style={{ color: "#64748B", fontWeight: 600, flexShrink: 0 }}>{k}</span>
      <span style={{ fontWeight: 600, color: "#1E293B", textAlign: "right", fontFamily: mono ? "ui-monospace, Menlo, monospace" : "inherit", fontSize: mono ? 12 : 13, overflowWrap: "anywhere" }}>{v || "—"}</span>
    </div>
  );
}

export function useInstanceInfo(enabled, get, refreshKey = 0) {
  const [info, setInfo] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    get("/branding/instance/").then((d) => { if (!cancelled) { setInfo(d); setError(null); } }).catch((e) => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; };
  }, [enabled, get, refreshKey]);
  return { info, error };
}

/**
 * E-mail de test : le serveur l'envoie tout de suite et répond par la cause et la correction en cas d'échec
 * (port bloqué par l'hébergeur, identifiants refusés, expéditeur non validé…).
 */
function EmailTest({ email, post }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const run = async () => {
    setBusy(true); setResult(null);
    try { setResult(await post("/branding/instance/test-email/", {})); }
    catch (e) { setResult({ ok: false, cause: e.message || "Le test n'a pas pu être lancé.", remedy: "" }); }
    finally { setBusy(false); }
  };
  return (
    <div style={{ marginTop: 8, padding: "10px 12px", border: "1px solid #E2E8F0", borderRadius: 10 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <span style={{ fontSize: 12, color: "#64748B", flex: "1 1 160px", minWidth: 0, overflowWrap: "anywhere" }}>
          {email?.configured ? `${email.host} · port ${email.port} · ${email.security}` : "Aucun serveur d'envoi configuré"}
        </span>
        <button onClick={run} disabled={busy} style={{ fontSize: 12, fontWeight: 700, padding: "8px 12px", minHeight: 36, borderRadius: 8, border: "1.5px solid #E2E8F0", background: "#fff", color: "#1E293B", cursor: busy ? "wait" : "pointer", fontFamily: "inherit", whiteSpace: "nowrap" }}>{busy ? "Envoi en cours…" : "✉️ Envoyer un e-mail de test"}</button>
      </div>
      {result && (
        <div role="status" style={{ marginTop: 10, padding: "10px 12px", borderRadius: 8, fontSize: 13, lineHeight: 1.5, background: result.ok ? "#F0FDF4" : "#FEF2F2", border: `1px solid ${result.ok ? "#BBF7D0" : "#FECACA"}`, color: "#1E293B" }}>
          <p style={{ fontWeight: 700, color: result.ok ? "#166534" : "#B91C1C" }}>{result.ok ? "✓ " : "✗ "}{result.cause}</p>
          {result.remedy && <p style={{ marginTop: 4 }}>{result.remedy}</p>}
          {!result.ok && result.error && <p style={{ marginTop: 6, fontFamily: "ui-monospace, Menlo, monospace", fontSize: 11, color: "#64748B", overflowWrap: "anywhere" }}>{result.error}</p>}
        </div>
      )}
    </div>
  );
}

export default function InstanceCard({ info, error, compact = false, post = null }) {
  if (error) return <div className="empty-sm">Fiche d'instance indisponible : {error}</div>;
  if (!info) return <div className="empty-sm">Chargement de la fiche d'instance…</div>;
  const { licensee, domain, version, services, activity, log } = info;
  const commit = version.commit ? version.commit.slice(0, 10) : "";
  return (
    <div>
      <div className="card-hd"><h3 className="card-title">🧾 Fiche de l'instance</h3><span style={{ fontSize: 12, color: "#64748B" }}>Mode {info.mode} · fuseau {info.timezone}{info.powered_by_badge ? " · mention « propulsé par » affichée" : " · mention « propulsé par » retirée"}</span></div>
      <div style={{ display: "grid", gridTemplateColumns: compact ? "1fr" : "repeat(auto-fit,minmax(260px,1fr))", gap: 18 }}>
        <div>
          <p className="kpi-label">Licencié</p>
          <Row k="Application" v={licensee.app_name} />
          <Row k="Restaurant" v={licensee.restaurant_name} />
          <Row k="Titulaire" v={licensee.owner_name ? `${licensee.owner_name} · ${licensee.owner_email}` : licensee.owner_email} />
          <Row k="Mise en service" v={fmtDay(licensee.since)} />
          <Row k="Identifiant" v={licensee.restaurant_id} mono />
        </div>
        <div>
          <p className="kpi-label">Domaine et version</p>
          <Row k="Domaine public" v={domain.frontend_url ? <a href={domain.frontend_url} target="_blank" rel="noopener noreferrer" style={{ color: "#6366F1" }}>{domain.frontend_url}</a> : "—"} />
          <Row k="API" v={domain.api_url} mono />
          <Row k="Version déployée" v={commit ? `${commit}${version.branch ? ` (${version.branch})` : ""}` : "inconnue (hors Render)"} mono />
          <Row k="Dernier démarrage" v={fmtDate(version.started_at)} />
          <Row k="Environnement" v={`${version.env}${version.debug ? " · DEBUG" : ""}${version.service ? ` · ${version.service}` : ""}`} />
        </div>
        <div>
          <p className="kpi-label">Services</p>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <Dot ok={!!services.database} label="Base de données" detail={services.database} />
            <Dot ok={services.redis} label="Redis (temps réel, cache)" detail={services.redis ? "configuré" : "mémoire locale (1 processus)"} />
            <Dot ok={services.cloudinary} label="Images Cloudinary" detail={services.cloudinary ? `dossier ${services.cloudinary_folder}` : "stockage local"} />
            <Dot ok={services.smtp} label="E-mails SMTP" detail={services.smtp ? services.email_from : "console (non envoyés)"} />
            {post && !compact && <EmailTest email={services.email} post={post} />}
            <Dot ok={services.push} label="Clés push VAPID" detail={services.push ? services.push_contact : "non configurées"} />
            {services.payments && <Dot ok={services.payments.configured && !(services.payments.central && !services.payments.central_ok)} label="Paiements (Stripe)" detail={!services.payments.configured ? "non configuré" : services.payments.central && !services.payments.central_ok ? (services.payments.central_error === "token" ? "service central : jeton refusé" : "service central injoignable")
              : `${services.payments.central ? "service central · " : ""}${services.payments.mode === "live" ? "réel" : "mode test"}${services.payments.webhook ? "" : " · notifications non configurées"} · ${services.payments.paid_orders} paiement(s)`} />}
            {services.bank && <Dot ok={services.bank.configured} label="Banque (Ponto)" detail={services.bank.configured ? `${services.bank.environment === "live" ? "réel" : "bac à sable"}${services.bank.signature ? " · requêtes signées" : ""} · ${services.bank.connections} connexion(s)` : "non activée"} />}
            {services.bank && !compact && (
              <p style={{ fontSize: 11, color: "#64748B", lineHeight: 1.5, overflowWrap: "anywhere" }}>
                {services.bank.configured ? "Adresse de retour déclarée chez Isabel : " : `Réglages manquants : ${services.bank.missing.join(", ")}. Adresse de retour à déclarer chez Isabel : `}
                <span style={{ fontFamily: "ui-monospace, Menlo, monospace" }}>{services.bank.redirect_uri}</span>
              </p>
            )}
            {services.bank && !compact && (services.bank.hints || []).length > 0 && (
              <ul style={{ fontSize: 11, color: "#991B1B", lineHeight: 1.5, overflowWrap: "anywhere", margin: "0 0 0 16px" }}>
                {services.bank.hints.map((h, i) => <li key={i}>{h}</li>)}
              </ul>
            )}
          </div>
        </div>
        <div>
          <p className="kpi-label">Activité</p>
          <Row k="Commandes (hors annulées)" v={activity.orders} />
          <Row k="Chiffre d'affaires traité" v={`${parseFloat(activity.revenue || 0).toFixed(2)} €`} />
          <Row k="Clients inscrits" v={activity.clients} />
          <Row k="Clients actifs (30 j)" v={activity.active_clients_30d} />
          <Row k="Dernière commande" v={fmtDate(activity.last_order_at)} />
        </div>
      </div>
      {!compact && (
        <div style={{ marginTop: 18 }}>
          <p className="kpi-label">Journal technique récent (avertissements et erreurs du processus)</p>
          {(!log || log.length === 0) ? <div className="empty-sm">Aucun avertissement depuis le dernier démarrage.</div> : (
            <div style={{ maxHeight: 260, overflowY: "auto", border: "1px solid #E2E8F0", borderRadius: 10, fontFamily: "ui-monospace, Menlo, monospace", fontSize: 11 }}>
              {log.map((l, i) => (
                <div key={i} style={{ display: "flex", flexWrap: "wrap", gap: "2px 10px", padding: "6px 10px", borderBottom: "1px solid #F1F5F9", color: l.level === "ERROR" || l.level === "CRITICAL" ? "#B91C1C" : "#92400E" }}>
                  <span style={{ color: "#94A3B8", flexShrink: 0 }}>{fmtDate(l.time)}</span>
                  <span style={{ fontWeight: 700, flexShrink: 0 }}>{l.level}</span>
                  <span style={{ color: "#64748B", flexShrink: 0 }}>{l.logger}</span>
                  <span style={{ overflowWrap: "anywhere", flex: "1 1 220px", minWidth: 0 }}>{l.message}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
