"use client";
/**
 * dashboard/billing.jsx — argent du restaurant : paiement par carte des commandes et abonnement à l'application.
 *
 *   useBilling()            état lu sur /api/v1/billing/ et traitement des retours de Stripe (inscription, abonnement)
 *   <SubscriptionBanner/>   bandeau quand l'abonnement n'est plus à jour et que l'éditeur l'exige
 *   <PaymentsCard/>         Paramètres → « Paiement par carte » : compte Stripe du restaurant, choix proposés au client
 *   <SubscriptionCard/>     Paramètres → « Abonnement » : offre en cours, changement, résiliation, factures
 *
 * Deux circuits distincts : les clients paient le restaurant (sur son propre compte Stripe) ; le restaurant paie
 * l'éditeur (abonnement). Réservé au titulaire : l'équipe en mode caissier ne voit pas ces cartes.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { get, post, patch } from "./shared";
import { confirmDialog } from "../../lib/confirm";

const day = (v) => v ? new Date(String(v).length === 10 ? `${v}T12:00:00` : v).toLocaleDateString("fr-BE", { day: "numeric", month: "long", year: "numeric" }) : "";
const euro = (v) => `${parseFloat(v || 0).toLocaleString("fr-BE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;

export function useBilling(restaurant, showToast, openSettings) {
  const [state, setState] = useState(null);
  const id = restaurant?.id;
  const reload = useCallback(() => (id ? get(`/billing/?restaurant=${id}`).then(setState).catch(() => setState(null)) : Promise.resolve()), [id]);

  // Chargement. Au retour de Stripe (?stripe=retour|reprendre pour l'inscription du compte, ?abonnement=ok&session_id=…|annule),
  // c'est la vérification auprès de Stripe qui fournit l'état : pas de lecture en parallèle, qui pourrait l'écraser par un état périmé.
  const handled = useRef(false);
  useEffect(() => {
    if (!id) return;
    const q = new URLSearchParams(window.location.search);
    const stripe = q.get("stripe"), sub = q.get("abonnement");
    if (handled.current || (!stripe && !sub)) { reload(); return; }
    handled.current = true;
    window.history.replaceState(null, "", "/dashboard#settings");
    openSettings?.();
    (async () => {
      try {
        if (stripe) {
          const s = await post("/billing/payments/refresh/", { restaurant: id });
          setState(s);
          showToast(s.payments.account?.ready ? "Paiement par carte activé ✓" : "Inscription Stripe à terminer : reprenez-la quand vous voulez.", s.payments.account?.ready ? "success" : "error");
        } else if (sub === "ok" && q.get("session_id")) {
          const s = await post("/billing/subscription/confirm/", { restaurant: id, session_id: q.get("session_id") });
          setState(s);
          showToast(s.subscription.is_current ? "Abonnement activé ✓ Merci !" : "Paiement en cours de validation : l'abonnement s'activera automatiquement.");
        } else {
          await reload();
          showToast("Abonnement non finalisé : rien n'a été débité.", "error");
        }
      } catch (e) { showToast(e.message, "error"); reload(); }
    })();
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  return [state, setState, reload];
}

export function SubscriptionBanner({ state, onOpen }) {
  const s = state?.subscription;
  if (!s || !s.enforced || s.is_current) return null;
  const blocked = s.ordering_blocked;
  return (
    <div role="alert" data-sub-banner className="bill-banner" style={{ background: blocked ? "#FEF2F2" : "#FFFBEB", borderColor: blocked ? "#FECACA" : "#FDE68A", color: blocked ? "#991B1B" : "#92400E" }}>
      <span style={{ flex: "1 1 240px" }}>
        <strong>{blocked ? "Commandes en ligne suspendues : votre abonnement n'est pas à jour." : "Votre abonnement n'est plus à jour."}</strong>{" "}
        {blocked ? "Vos clients ne peuvent plus commander. La caisse et le tableau de bord restent utilisables." : `Sans régularisation, les commandes en ligne seront suspendues le ${day(s.grace_ends_at)}.`}
      </span>
      <button className="btn-primary" onClick={onOpen}>Régulariser</button>
    </div>
  );
}

function Status({ ok, warn, children }) {
  const c = ok ? ["#F0FDF4", "#BBF7D0", "#166534"] : warn ? ["#FFFBEB", "#FDE68A", "#92400E"] : ["#FEF2F2", "#FECACA", "#991B1B"];
  return <div className="bill-status" style={{ background: c[0], borderColor: c[1], color: c[2] }}>{children}</div>;
}

function Toggle({ checked, onChange, disabled, title, hint }) {
  return (
    <label className="bill-toggle">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={e => onChange(e.target.checked)} />
      <span><strong>{title}</strong><br /><span className="bill-hint">{hint}</span></span>
    </label>
  );
}

/** Paiement par carte : le restaurant ouvre son compte Stripe (une fois), puis choisit ce qu'il propose à ses clients. */
export function PaymentsCard({ restaurant, state, setState, showToast }) {
  const [busy, setBusy] = useState("");
  if (!state || !state.stripe.configured || !state.payments.allowed) return null;      // pas activé par l'éditeur : rien à montrer
  const account = state.payments.account;
  const test = state.stripe.mode === "test";

  const connect = async () => {
    setBusy("connect");
    try { const r = await post("/billing/payments/connect/", { restaurant: restaurant.id }); window.location.href = r.url; }
    catch (e) { showToast(e.message, "error"); setBusy(""); }
  };
  const refresh = async () => {
    setBusy("refresh");
    try { setState(await post("/billing/payments/refresh/", { restaurant: restaurant.id })); showToast("État relu auprès de Stripe"); }
    catch (e) { showToast(e.message, "error"); }
    finally { setBusy(""); }
  };
  const set = async (field, value) => {
    setBusy(field);
    try { setState(await patch("/billing/payments/settings/", { restaurant: restaurant.id, [field]: value })); showToast("Enregistré ✓"); }
    catch (e) { showToast(e.message, "error"); }
    finally { setBusy(""); }
  };

  return (
    <div className="card" data-payments-card>
      <div className="card-hd"><h3 className="card-title">💳 Paiement par carte</h3>{test && <span className="bill-chip">Mode test</span>}</div>
      {!account ? (
        <>
          <p className="bill-text">Vos clients paient leur commande par carte au moment de commander. L'argent arrive <strong>directement sur votre compte</strong>, puis votre banque le reçoit sous quelques jours.</p>
          <ul className="bill-list">
            <li>Le paiement passe par <strong>Stripe</strong>, qui vérifie votre identité et votre compte bancaire (une seule fois, environ 10 minutes).</li>
            <li>Les numéros de carte ne passent jamais par cette application.</li>
            <li>Une commande n'arrive en cuisine qu'une fois payée ; l'annuler rembourse automatiquement le client.</li>
            <li>Stripe retient ses frais sur chaque paiement. Munissez-vous de votre numéro d'entreprise et de votre IBAN.</li>
          </ul>
          <button className="btn-primary" disabled={!!busy} onClick={connect}>{busy === "connect" ? "Ouverture de Stripe…" : "Activer le paiement par carte"}</button>
        </>
      ) : !account.ready ? (
        <>
          <Status warn><strong>Inscription à terminer chez Stripe.</strong> Tant qu'elle n'est pas complète, vos clients paient au retrait, comme avant.</Status>
          <div className="bill-actions">
            <button className="btn-primary" disabled={!!busy} onClick={connect}>{busy === "connect" ? "Ouverture de Stripe…" : "Reprendre l'inscription"}</button>
            <button className="btn-secondary" disabled={!!busy} onClick={refresh}>{busy === "refresh" ? "Lecture…" : "J'ai terminé : vérifier"}</button>
          </div>
        </>
      ) : (
        <>
          <Status ok><strong>Paiement par carte actif.</strong> {account.payouts_enabled ? "Les versements vers votre compte bancaire sont actifs." : "Versements vers votre compte bancaire : en attente de validation par Stripe."}</Status>
          {account.requirements_due && <Status warn><strong>Stripe attend des informations complémentaires.</strong> Complétez-les pour ne pas interrompre les paiements. <button className="bill-link" disabled={!!busy} onClick={connect}>Compléter</button></Status>}
          {test && <p className="bill-hint" style={{ marginBottom: 12 }}>Mode test : aucun argent réel ne circule. Carte d'essai : 4242 4242 4242 4242, date future, code au choix.</p>}
          <Toggle checked={account.online_enabled} disabled={!!busy} onChange={v => set("online_enabled", v)}
            title="Proposer le paiement par carte à mes clients" hint="Décoché : les commandes se règlent au retrait ou à la livraison, comme avant." />
          <Toggle checked={account.online_required} disabled={!!busy || !account.online_enabled} onChange={v => set("online_required", v)}
            title="Paiement obligatoire à la commande" hint="Coché : pas de commande sans paiement (moins de commandes non retirées). Décoché : le client choisit entre payer maintenant et payer sur place." />
          <div className="bill-actions">
            <a className="btn-secondary" href="https://dashboard.stripe.com/" target="_blank" rel="noopener noreferrer">Ouvrir mon espace Stripe</a>
            <button className="btn-secondary" disabled={!!busy} onClick={refresh}>{busy === "refresh" ? "Lecture…" : "Actualiser"}</button>
          </div>
          <p className="bill-hint" style={{ marginTop: 10 }}>Versements, relevés et litiges se consultent dans votre espace Stripe.</p>
        </>
      )}
    </div>
  );
}

function subscriptionLine(s) {
  if (!s || s.status === "none") return ["Aucun abonnement en cours.", false];
  const plan = s.plan ? `offre ${s.plan.name}` : "sans offre précise";
  if (s.source === "manual") {
    if (!s.is_current) return [s.status === "canceled" ? "Abonnement suspendu par l'éditeur." : `Abonnement arrivé à échéance le ${day(s.manual_until)}.`, false];
    if (s.status === "trialing") return [`Période d'essai${s.manual_until ? ` jusqu'au ${day(s.manual_until)}` : ""}.`, true];
    return [`À jour, ${plan}${s.manual_until ? `, jusqu'au ${day(s.manual_until)}` : ", sans échéance"}. Géré par l'éditeur.`, true];
  }
  if (s.status === "active" || s.status === "trialing") {
    return [s.cancel_at_period_end ? `Résiliation programmée : ${plan}, actif jusqu'au ${day(s.current_period_end)}.` : `À jour, ${plan}. Prochain prélèvement le ${day(s.current_period_end)}.`, true];
  }
  if (s.status === "past_due") return ["Le dernier prélèvement a échoué. Mettez à jour votre moyen de paiement.", false];
  if (s.status === "incomplete") return ["Paiement à finaliser.", false];
  return ["Abonnement résilié.", false];
}

/** Abonnement à l'application : offres proposées par l'éditeur, payées par carte chaque mois. */
export function SubscriptionCard({ restaurant, state, setState, showToast }) {
  const [busy, setBusy] = useState("");
  if (!state) return null;
  const s = state.subscription, plans = state.plans || [];
  const canPay = state.stripe.configured;
  const [line, ok] = subscriptionLine(s);
  const managed = s.managed_by_stripe && s.status !== "canceled";

  const go = async (key, url, body, redirect, done) => {
    setBusy(key);
    try {
      const r = await post(url, { restaurant: restaurant.id, ...body });
      if (redirect) { window.location.href = r.url; return; }
      setState(r); showToast(done);
    } catch (e) { showToast(e.message, "error"); }
    setBusy("");
  };
  const choose = async (plan) => {
    if (managed) {
      if (!(await confirmDialog({ title: `Passer à l'offre ${plan.name} (${euro(plan.price)} par mois) ?`, message: "Le changement est immédiat ; la différence est calculée au prorata sur votre prochaine facture.", confirm: "Changer d'offre" }))) return;
      go(plan.id, "/billing/subscription/change/", { plan: plan.id }, false, `Offre ${plan.name} activée ✓`);
    } else {
      go(plan.id, "/billing/subscription/checkout/", { plan: plan.id }, true);
    }
  };
  const cancel = async () => {
    if (!(await confirmDialog({ title: "Résilier votre abonnement ?", message: `Il reste actif jusqu'au ${day(s.current_period_end)}, puis s'arrête. Aucun autre prélèvement n'aura lieu.`, confirm: "Résilier", cancel: "Garder mon abonnement", danger: true }))) return;
    go("cancel", "/billing/subscription/cancel/", {}, false, "Résiliation enregistrée");
  };

  return (
    <div className="card" data-subscription-card>
      <div className="card-hd"><h3 className="card-title">📦 Abonnement</h3>{state.stripe.mode === "test" && <span className="bill-chip">Mode test</span>}</div>
      <Status ok={ok} warn={!ok && !s.ordering_blocked}>
        <strong>{line}</strong>
        {s.enforced && !s.is_current && (s.ordering_blocked ? " Les commandes en ligne sont suspendues." : ` Les commandes en ligne seront suspendues le ${day(s.grace_ends_at)}.`)}
      </Status>

      {plans.length > 0 && (
        <div className="bill-plans">
          {plans.map(p => {
            const current = s.plan?.id === p.id && s.is_current;
            return (
              <div key={p.id} className={`bill-plan ${p.is_featured ? "featured" : ""} ${current ? "current" : ""}`}>
                {p.is_featured && <span className="bill-tag">La plus choisie</span>}
                <p className="bill-plan-name">{p.name}</p>
                <p className="bill-plan-price">{euro(p.price)}<span> / mois</span></p>
                {p.description && <p className="bill-hint">{p.description}</p>}
                <ul>{p.features.map((f, i) => <li key={i}>{f}</li>)}</ul>
                {current && managed ? <span className="bill-current">Votre offre actuelle</span>
                  : canPay ? <button className={p.is_featured ? "btn-primary" : "btn-secondary"} disabled={!!busy} onClick={() => choose(p)}>
                      {busy === p.id ? "Un instant…" : managed ? "Passer à cette offre" : current ? "Payer cette offre par carte" : "Choisir cette offre"}</button>
                  : current ? <span className="bill-current">Votre offre actuelle</span> : null}
              </div>
            );
          })}
        </div>
      )}
      {!canPay && <p className="bill-hint">Le paiement de l'abonnement par carte n'est pas encore disponible sur cette application : votre éditeur vous indique comment régler.</p>}

      {(managed || s.has_billing_portal) && (
        <div className="bill-actions">
          {s.has_billing_portal && <button className="btn-secondary" disabled={!!busy} onClick={() => go("portal", "/billing/subscription/portal/", {}, true)}>{busy === "portal" ? "Ouverture…" : "Factures et moyen de paiement"}</button>}
          {managed && !s.cancel_at_period_end && <button className="btn-secondary" style={{ color: "#DC2626" }} disabled={!!busy} onClick={cancel}>Résilier</button>}
          {managed && s.cancel_at_period_end && <button className="btn-secondary" disabled={!!busy} onClick={() => go("resume", "/billing/subscription/resume/", {}, false, "Résiliation annulée ✓")}>Annuler la résiliation</button>}
        </div>
      )}
    </div>
  );
}

export const BILLING_CSS = `
  .bill-banner{display:flex;gap:12px;align-items:center;flex-wrap:wrap;border:1px solid;border-radius:14px;padding:12px 16px;margin-bottom:16px;font-size:13px;line-height:1.5;}
  .bill-status{border:1px solid;border-radius:12px;padding:11px 14px;font-size:13px;line-height:1.5;margin-bottom:12px;overflow-wrap:anywhere;}
  .bill-text{font-size:14px;line-height:1.6;color:var(--text);margin-bottom:10px;}
  .bill-list{margin:0 0 16px 18px;font-size:13px;line-height:1.7;color:var(--text-soft);}
  .bill-hint{font-size:12px;color:var(--text-soft);line-height:1.5;font-weight:400;}
  .bill-chip{font-size:11px;font-weight:700;padding:3px 10px;border-radius:999px;background:#FEF3C7;color:#92400E;white-space:nowrap;}
  .bill-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;}
  .bill-actions a{text-decoration:none;display:inline-flex;align-items:center;color:var(--text);}
  .bill-link{background:none;border:none;padding:0;color:inherit;font:inherit;font-weight:700;text-decoration:underline;cursor:pointer;}
  .bill-toggle{display:flex;gap:10px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--border);font-size:13px;color:var(--text);cursor:pointer;}
  .bill-toggle input{width:20px;height:20px;margin-top:2px;flex-shrink:0;accent-color:var(--orange,#FF6B2C);}
  .bill-plans{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:14px 0 12px;}
  .bill-plan{position:relative;border:1.5px solid var(--border);border-radius:14px;padding:16px 14px 14px;display:flex;flex-direction:column;gap:6px;min-width:0;background:#fff;}
  .bill-plan.featured{border-color:var(--orange,#FF6B2C);}
  .bill-plan.current{background:#F0FDF4;border-color:#86EFAC;}
  .bill-plan ul{margin:4px 0 10px 16px;font-size:12.5px;line-height:1.6;color:var(--text-soft);flex:1;}
  .bill-plan button{width:100%;}
  .bill-plan-name{font-family:'Sora',sans-serif;font-size:16px;font-weight:800;color:var(--text);}
  .bill-plan-price{font-family:'Sora',sans-serif;font-size:24px;font-weight:800;color:var(--text);}
  .bill-plan-price span{font-size:12px;font-weight:600;color:var(--text-soft);font-family:'Instrument Sans',sans-serif;}
  .bill-tag{position:absolute;top:-10px;right:12px;background:var(--orange,#FF6B2C);color:#fff;font-size:10px;font-weight:800;padding:3px 9px;border-radius:999px;white-space:nowrap;}
  .bill-current{font-size:12px;font-weight:700;color:#166534;text-align:center;padding:9px 0;}
`;
