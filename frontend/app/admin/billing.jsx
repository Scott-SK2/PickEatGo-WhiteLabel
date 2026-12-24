"use client";
/**
 * admin/billing.jsx — back office de l'éditeur : abonnements et paiements.
 * Source : /api/v1/billing/admin/ (réservé au rôle administration).
 *
 *   État de Stripe          clé configurée ? mode test ou réel ? notifications reçues ?
 *   Réglages d'activation   paiement par carte autorisé, abonnement exigé, tolérance, période d'essai
 *   Restaurants             abonnement et compte de paiement de chacun ; déclarer à jour, suspendre, arrêter, relire
 *   Offres                  créer, modifier, désactiver, supprimer
 *   Paiements par carte     les derniers paiements de commande
 *
 * L'éditeur ne touche jamais l'argent des commandes : il règle ce qui est permis et suit l'état des comptes.
 */
import { useCallback, useEffect, useState } from "react";
import { confirmDialog } from "../../lib/confirm";

const day = (v) => v ? new Date(String(v).length === 10 ? `${v}T12:00:00` : v).toLocaleDateString("fr-BE", { day: "numeric", month: "long", year: "numeric" }) : "";
const stamp = (v) => v ? new Date(v).toLocaleString("fr-BE", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
const euro = (v) => `${parseFloat(v || 0).toLocaleString("fr-BE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;

function subLine(s) {
  if (!s || s.status === "none") return ["Aucun abonnement", "red"];
  const plan = s.plan ? `offre ${s.plan.name}` : "sans offre";
  if (s.source === "manual") {
    if (!s.is_current) return [s.status === "canceled" ? "Suspendu par vous" : `Échu le ${day(s.manual_until)}`, "red"];
    if (s.status === "trialing") return [`Période d'essai${s.manual_until ? ` jusqu'au ${day(s.manual_until)}` : ""}`, "yellow"];
    return [`À jour (${plan}) · accordé par vous${s.manual_until ? ` jusqu'au ${day(s.manual_until)}` : ", sans échéance"}`, "green"];
  }
  if (s.status === "active" || s.status === "trialing") return [s.cancel_at_period_end ? `Résilie le ${day(s.current_period_end)} (${plan})` : `À jour (${plan}) · par carte, prochain prélèvement le ${day(s.current_period_end)}`, s.cancel_at_period_end ? "yellow" : "green"];
  if (s.status === "past_due") return ["Prélèvement en échec", "red"];
  if (s.status === "incomplete") return ["Paiement à finaliser", "yellow"];
  return ["Résilié", "red"];
}

const Pill = ({ tone, children }) => <span className={`ba-pill ${tone}`}>{children}</span>;

function Switch({ checked, onChange, disabled, title, hint }) {
  return (
    <label className="ba-switch">
      <input type="checkbox" checked={!!checked} disabled={disabled} onChange={e => onChange(e.target.checked)} />
      <span><strong>{title}</strong><br /><span className="ba-hint">{hint}</span></span>
    </label>
  );
}

function PlanForm({ plan, onSave, onCancel, saving }) {
  const [f, setF] = useState({ name: plan?.name || "", price: plan ? String(plan.price) : "", description: plan?.description || "",
    features: (plan?.features || []).join("\n"), is_active: plan ? plan.is_active : true, is_featured: !!plan?.is_featured, sort_order: plan?.sort_order ?? 0 });
  const set = (k, v) => setF(p => ({ ...p, [k]: v }));
  return (
    <div className="ba-form" data-plan-form>
      <div className="ba-form-row">
        <div style={{ flex: "2 1 160px" }}><label className="fl">Nom de l'offre</label><input className="fi" value={f.name} maxLength={60} onChange={e => set("name", e.target.value)} /></div>
        <div style={{ flex: "1 1 110px" }}><label className="fl">Prix par mois (€)</label><input className="fi" inputMode="decimal" value={f.price} onChange={e => set("price", e.target.value)} /></div>
        <div style={{ flex: "0 1 90px" }}><label className="fl">Ordre</label><input className="fi" inputMode="numeric" value={f.sort_order} onChange={e => set("sort_order", e.target.value)} /></div>
      </div>
      <div><label className="fl">Phrase de présentation</label><input className="fi" value={f.description} maxLength={200} onChange={e => set("description", e.target.value)} /></div>
      <div><label className="fl">Ce que contient l'offre (une ligne par point)</label><textarea className="fi" rows={4} value={f.features} onChange={e => set("features", e.target.value)} /></div>
      <div className="ba-form-row">
        <label className="ba-check"><input type="checkbox" checked={f.is_active} onChange={e => set("is_active", e.target.checked)} /> Proposée aux restaurants</label>
        <label className="ba-check"><input type="checkbox" checked={f.is_featured} onChange={e => set("is_featured", e.target.checked)} /> Mise en avant</label>
      </div>
      <div className="ba-form-row">
        <button className="full-btn indigo sm" disabled={saving} onClick={() => onSave({ ...f, sort_order: parseInt(f.sort_order, 10) || 0 })}>{saving ? "Enregistrement…" : "Enregistrer l'offre"}</button>
        <button className="full-btn grey sm" disabled={saving} onClick={onCancel}>Annuler</button>
      </div>
    </div>
  );
}

function GrantForm({ plans, current, onSave, onCancel, saving }) {
  const [plan, setPlan] = useState(current?.plan?.id || plans.find(p => p.is_featured)?.id || plans[0]?.id || "");
  const [until, setUntil] = useState("");
  const [note, setNote] = useState("");
  return (
    <div className="ba-form" data-grant-form>
      <div className="ba-form-row">
        <div style={{ flex: "1 1 160px" }}><label className="fl">Offre</label>
          <select className="fi" value={plan} onChange={e => setPlan(e.target.value)}><option value="">Sans offre précise</option>{plans.map(p => <option key={p.id} value={p.id}>{p.name} · {euro(p.price)}</option>)}</select></div>
        <div style={{ flex: "1 1 160px" }}><label className="fl">À jour jusqu'au (vide : sans échéance)</label><input className="fi" type="date" value={until} onChange={e => setUntil(e.target.value)} /></div>
      </div>
      <div><label className="fl">Note interne</label><input className="fi" value={note} maxLength={500} placeholder="Ex. payé par virement le 3 janvier" onChange={e => setNote(e.target.value)} /></div>
      <div className="ba-form-row">
        <button className="full-btn indigo sm" disabled={saving} onClick={() => onSave({ plan, until, note })}>{saving ? "Enregistrement…" : "Déclarer à jour"}</button>
        <button className="full-btn grey sm" disabled={saving} onClick={onCancel}>Annuler</button>
      </div>
    </div>
  );
}

export default function BillingAdmin({ get, post, patch, del, showToast }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState(null);        // id d'une offre, ou "new"
  const [granting, setGranting] = useState(null);      // id d'un restaurant
  const [days, setDays] = useState({ grace_days: "", trial_days: "" });
  const [invoices, setInvoices] = useState(null);      // abonnements encaissés : lus chez Stripe, à part (plus lent que le reste)

  const apply = useCallback((d) => { setData(d); setDays({ grace_days: String(d.settings.grace_days), trial_days: String(d.settings.trial_days) }); }, []);
  useEffect(() => { get("/billing/admin/").then(apply).catch(e => setError(e.message || "Chargement impossible")); }, [get, apply]);
  const loadInvoices = useCallback(() => {
    setInvoices(null);
    get("/billing/admin/invoices/").then(setInvoices).catch(e => setInvoices({ invoices: [], paid_total: "0.00", errors: [e.message || "Lecture impossible"] }));
  }, [get]);
  useEffect(() => { loadInvoices(); }, [loadInvoices]);

  const run = async (key, fn, done) => {
    setBusy(key);
    try { apply(await fn()); if (done) showToast(done); return true; }
    catch (e) { showToast(e.message, "error"); return false; }
    finally { setBusy(""); }
  };
  const setting = (field, value) => run(field, () => patch("/billing/admin/settings/", { [field]: value }), "Réglage enregistré ✓");
  const saveDays = (field) => { if (String(data.settings[field]) !== days[field]) setting(field, days[field]); };
  const savePlan = async (plan, f) => { if (await run("plan", () => plan ? patch(`/billing/admin/plans/${plan.id}/`, f) : post("/billing/admin/plans/", f), "Offre enregistrée ✓")) setEditing(null); };
  const removePlan = async (plan) => { if (await confirmDialog({ title: `Supprimer l'offre « ${plan.name} » ?`, confirm: "Supprimer", danger: true })) run(`del-${plan.id}`, () => del(`/billing/admin/plans/${plan.id}/`), "Offre supprimée"); };
  const act = (r, action, body, done) => run(`${action}-${r.id}`, () => post(`/billing/admin/restaurants/${r.id}/subscription/`, { action, ...body }), done);
  const grant = async (r, f) => { if (await act(r, "grant", f, "Abonnement déclaré à jour ✓")) setGranting(null); };
  const suspend = async (r) => { if (await confirmDialog({ title: `Suspendre l'abonnement de ${r.name} ?`, message: `Il ne sera plus à jour dès maintenant.${data.settings.subscription_enforced ? " Ses commandes en ligne seront suspendues après le délai de tolérance." : ""}`, confirm: "Suspendre", danger: true })) act(r, "suspend", {}, "Abonnement suspendu"); };
  const stop = async (r) => { if (await confirmDialog({ title: `Arrêter tout de suite l'abonnement par carte de ${r.name} ?`, message: "Plus aucun prélèvement n'aura lieu.", confirm: "Arrêter l'abonnement", danger: true })) act(r, "cancel", {}, "Abonnement par carte arrêté"); };

  if (error) return <div className="card"><p style={{ color: "#DC2626", fontWeight: 600 }}>⚠️ {error}</p></div>;
  if (!data) return <div className="card"><p style={{ color: "#64748B" }}>Chargement…</p></div>;
  const { stripe, settings, plans, restaurants, payments } = data;

  return (
    <div className="ba" data-billing-admin>
      {/* ── Stripe ── */}
      <div className="card">
        <div className="card-hd"><h3 className="card-title">Stripe</h3>
          {!stripe.configured ? <Pill tone="red">Non configuré</Pill>
            : stripe.central && !stripe.central_ok ? <Pill tone="red">{stripe.central_error === "token" ? "Jeton refusé" : "Service central injoignable"}</Pill>
            : <Pill tone={stripe.mode === "live" ? "green" : "yellow"}>{stripe.mode === "live" ? "Réel" : "Mode test"}</Pill>}</div>
        {!stripe.configured ? (
          <p className="ba-text">Stripe n'est pas relié à cette application : ni le paiement par carte, ni l'abonnement par carte ne sont proposés. Vous pouvez déjà régler les offres et déclarer les abonnements à la main. Pour l'activer, reliez l'application au service de paiement central (variables <code>PAYMENT_HUB_URL</code> et <code>PAYMENT_HUB_TOKEN</code>, guide : docs/16-paiements-abonnements.md).</p>
        ) : stripe.central && !stripe.central_ok ? (
          stripe.central_error === "token" ? (
            <p className="ba-text" data-central-error="token"><strong style={{ color: "#B91C1C" }}>Le service de paiement central répond, mais refuse le jeton de cette application.</strong> Aucun paiement par carte ne peut démarrer. La variable <code>PAYMENT_HUB_TOKEN</code> de cette application doit être identique au jeton déclaré pour elle dans le service central (variable <code>HUB_INSTANCE_…</code>), et <code>PAYMENT_HUB_URL</code> doit désigner le bon service central (celui de test ou celui du réel).</p>
          ) : (
            <p className="ba-text" data-central-error="unreachable"><strong style={{ color: "#B91C1C" }}>Le service de paiement central n'a pas répondu.</strong> S'il est sur une offre gratuite, il s'endort après un moment sans activité et met environ une minute à se réveiller : <strong>rechargez cette page dans une minute</strong>. Si le message persiste, vérifiez dans Render que le service central est en ligne et que <code>PAYMENT_HUB_URL</code> est bien son adresse.</p>
          )
        ) : (
          <p className="ba-text" data-stripe-state>
            {stripe.central && <>Cette application passe par le <strong>service de paiement central</strong> : elle ne détient aucune clé Stripe. </>}
            {stripe.mode === "live" ? "Mode réel : les paiements débitent de vraies cartes." : "Mode test : aucun argent réel ne circule (carte d'essai 4242 4242 4242 4242)."}{" "}
            {stripe.webhook ? "Les notifications de Stripe sont configurées." : <strong style={{ color: "#B45309" }}>Les notifications de Stripe ne sont pas configurées{stripe.central ? " sur le service central" : ""} (STRIPE_WEBHOOK_SECRET) : un paiement dont le client ferme la page avant le retour n'est pris en compte qu'après quelques minutes.</strong>}
          </p>
        )}
      </div>

      {/* ── Réglages d'activation ── */}
      <div className="card">
        <div className="card-hd"><h3 className="card-title">Réglages d'activation</h3></div>
        <Switch checked={settings.card_payments_enabled} disabled={!!busy} onChange={v => setting("card_payments_enabled", v)}
          title="Paiement par carte autorisé" hint="Les restaurants peuvent ouvrir leur compte de paiement et proposer la carte à leurs clients. Décoché : toutes les commandes se règlent sur place." />
        <Switch checked={settings.subscription_enforced} disabled={!!busy} onChange={v => setting("subscription_enforced", v)}
          title="Abonnement obligatoire" hint="Coché : un restaurant dont l'abonnement n'est plus à jour voit ses commandes en ligne suspendues après le délai de tolérance. Décoché : l'abonnement est seulement suivi, rien n'est bloqué." />
        <div className="ba-form-row" style={{ marginTop: 12 }}>
          <div style={{ flex: "1 1 180px" }}><label className="fl">Tolérance avant suspension (jours)</label>
            <input className="fi" inputMode="numeric" value={days.grace_days} disabled={!!busy} onChange={e => setDays(p => ({ ...p, grace_days: e.target.value }))} onBlur={() => saveDays("grace_days")} /></div>
          <div style={{ flex: "1 1 180px" }}><label className="fl">Essai offert à un nouveau restaurant (jours)</label>
            <input className="fi" inputMode="numeric" value={days.trial_days} disabled={!!busy} onChange={e => setDays(p => ({ ...p, trial_days: e.target.value }))} onBlur={() => saveDays("trial_days")} /></div>
        </div>
      </div>

      {/* ── Restaurants ── */}
      <div className="card">
        <div className="card-hd"><h3 className="card-title">{restaurants.length > 1 ? "Restaurants" : "Restaurant"}</h3></div>
        {restaurants.length === 0 && <p className="ba-text">Aucun restaurant.</p>}
        {restaurants.map(r => {
          const [line, tone] = subLine(r.subscription);
          const acc = r.payment_account;
          return (
            <div key={r.id} className="ba-resto" data-resto-row>
              <div className="ba-resto-hd"><div style={{ minWidth: 0 }}><p className="ba-name">{r.name}</p><p className="ba-hint" style={{ overflowWrap: "anywhere" }}>{r.owner_email}</p></div></div>
              <div className="ba-lines">
                <div><span className="ba-k">Abonnement</span><Pill tone={tone}>{line}</Pill>
                  {r.subscription.ordering_blocked && <Pill tone="red">Commandes en ligne suspendues</Pill>}
                  {r.subscription.note && <span className="ba-hint">Note : {r.subscription.note}</span>}</div>
                <div><span className="ba-k">Paiement par carte</span>
                  {!acc ? <Pill tone="grey">Compte non ouvert</Pill> : !acc.ready ? <Pill tone="yellow">Inscription Stripe à terminer</Pill>
                    : !r.customer_view.enabled ? <Pill tone="grey">Compte prêt, non proposé aux clients</Pill>
                    : <Pill tone="green">{r.customer_view.required ? "Actif · obligatoire à la commande" : "Actif · au choix du client"}</Pill>}
                  {acc?.requirements_due && <Pill tone="yellow">Stripe attend des informations</Pill>}
                  <span className="ba-hint">{r.paid_orders} commande(s) payée(s) par carte · {euro(r.paid_total)}</span></div>
              </div>
              {granting === r.id ? <GrantForm plans={plans} current={r.subscription} saving={busy === `grant-${r.id}`} onSave={f => grant(r, f)} onCancel={() => setGranting(null)} /> : (
                <div className="ba-form-row">
                  <button className="full-btn indigo sm" disabled={!!busy} onClick={() => setGranting(r.id)}>Déclarer à jour…</button>
                  <button className="full-btn red sm" disabled={!!busy} onClick={() => suspend(r)}>Suspendre</button>
                  {r.subscription.managed_by_stripe && r.subscription.status !== "canceled" && <button className="full-btn yellow sm" disabled={!!busy} onClick={() => stop(r)}>Arrêter l'abonnement par carte</button>}
                  {stripe.configured && <button className="full-btn grey sm" disabled={!!busy} onClick={() => act(r, "sync", {}, "État relu auprès de Stripe")}>{busy === `sync-${r.id}` ? "Lecture…" : "Relire chez Stripe"}</button>}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* ── Offres ── */}
      <div className="card">
        <div className="card-hd"><h3 className="card-title">Offres d'abonnement</h3>{editing !== "new" && <button className="link-btn" onClick={() => setEditing("new")}>+ Nouvelle offre</button>}</div>
        <p className="ba-hint" style={{ marginBottom: 12 }}>Les offres décrivent ce que vous vendez et à quel prix. Elles ne brident pas encore les fonctions de l'application : un restaurant à jour a accès à tout.</p>
        {editing === "new" && <PlanForm saving={busy === "plan"} onSave={f => savePlan(null, f)} onCancel={() => setEditing(null)} />}
        <div className="ba-plans">
          {plans.map(p => editing === p.id ? <PlanForm key={p.id} plan={p} saving={busy === "plan"} onSave={f => savePlan(p, f)} onCancel={() => setEditing(null)} /> : (
            <div key={p.id} className="ba-plan" data-plan-row style={{ opacity: p.is_active ? 1 : .55 }}>
              <div style={{ minWidth: 0, flex: 1 }}>
                <p className="ba-name">{p.name} · {euro(p.price)} <span className="ba-hint">/ mois</span> {p.is_featured && <Pill tone="indigo">Mise en avant</Pill>} {!p.is_active && <Pill tone="grey">Non proposée</Pill>}</p>
                {p.description && <p className="ba-hint">{p.description}</p>}
                <p className="ba-hint">{p.features.join(" · ") || "Aucun détail"}</p>
                <p className="ba-hint">{p.subscribers} restaurant(s) sur cette offre</p>
              </div>
              <div className="ba-plan-actions">
                <button className="full-btn grey sm" disabled={!!busy} onClick={() => setEditing(p.id)}>Modifier</button>
                <button className="full-btn red sm" disabled={!!busy} onClick={() => removePlan(p)}>Supprimer</button>
              </div>
            </div>
          ))}
          {plans.length === 0 && editing !== "new" && <p className="ba-text">Aucune offre. Créez-en une pour que les restaurants puissent s'abonner.</p>}
        </div>
      </div>

      {/* ── Abonnements encaissés ── */}
      {stripe.configured && (
        <div className="card" data-invoices-card>
          <div className="card-hd"><h3 className="card-title">Abonnements encaissés</h3><button className="link-btn" onClick={loadInvoices}>Actualiser</button></div>
          {invoices === null ? <p className="ba-text">Lecture des factures chez Stripe…</p> : (
            <>
              {invoices.errors.map((e, i) => <p key={i} className="ba-text" style={{ color: "#B91C1C", fontWeight: 600 }}>⚠️ {e}</p>)}
              {invoices.invoices.length === 0 ? (invoices.errors.length === 0 && <p className="ba-text">Aucun abonnement payé par carte pour l'instant. Les abonnements que vous déclarez à jour à la main n'apparaissent pas ici.</p>) : (
                <>
                  <p className="ba-text" style={{ marginBottom: 10 }}>Encaissé sur les factures ci-dessous : <strong data-invoices-total>{euro(invoices.paid_total)}</strong></p>
                  <div className="ba-table-wrap"><table className="ba-table">
                    <thead><tr><th>Date</th>{restaurants.length > 1 && <th>Restaurant</th>}<th>Facture</th><th>Libellé</th><th style={{ textAlign: "right" }}>Montant</th><th>État</th></tr></thead>
                    <tbody>{invoices.invoices.map(inv => (
                      <tr key={inv.id} data-invoice-row>
                        <td style={{ whiteSpace: "nowrap" }}>{stamp(inv.created_at)}</td>
                        {restaurants.length > 1 && <td>{inv.restaurant}</td>}
                        <td style={{ whiteSpace: "nowrap" }}>{inv.url ? <a href={inv.url} target="_blank" rel="noopener noreferrer" className="ba-link">{inv.number || "Voir"}</a> : (inv.number || "—")}</td>
                        <td style={{ minWidth: 160, overflowWrap: "anywhere" }}>{inv.description || "—"}</td>
                        <td style={{ textAlign: "right", fontWeight: 700, whiteSpace: "nowrap" }}>{euro(inv.total)}</td>
                        <td><Pill tone={inv.status === "paid" ? "green" : inv.status === "open" ? "yellow" : "grey"}>{inv.status_display}</Pill></td>
                      </tr>
                    ))}</tbody>
                  </table></div>
                </>
              )}
            </>
          )}
          <p className="ba-hint" style={{ marginTop: 10 }}>C'est l'argent que les restaurants vous versent pour leur abonnement, sur votre compte Stripe. Les douze dernières factures de chaque restaurant sont affichées ; le détail complet est dans Stripe.</p>
        </div>
      )}

      {/* ── Paiements ── */}
      <div className="card">
        <div className="card-hd"><h3 className="card-title">Derniers paiements des commandes par carte</h3></div>
        {payments.some(p => p.status === "pending" || p.status === "cancelled") && <p className="ba-hint" style={{ marginBottom: 10 }}>« Paiement en cours » : le client est sur la page de paiement. S'il la quitte sans payer, la ligne passe à « Abandonné par le client » (au plus tard après 30 minutes) : rien n'est débité et le restaurant ne voit jamais la commande.</p>}
        {payments.length === 0 ? <p className="ba-text">Aucun paiement par carte pour l'instant.</p> : (
          <div className="ba-table-wrap"><table className="ba-table">
            <thead><tr><th>Date</th><th>Commande</th>{restaurants.length > 1 && <th>Restaurant</th>}<th style={{ textAlign: "right" }}>Montant</th><th>État</th></tr></thead>
            <tbody>{payments.map(p => (
              <tr key={p.id}><td>{stamp(p.paid_at || p.created_at)}</td><td>#{p.order_number}</td>{restaurants.length > 1 && <td>{p.restaurant}</td>}
                <td style={{ textAlign: "right", fontWeight: 700 }}>{euro(p.amount)}</td>
                <td><Pill tone={p.status === "paid" ? "green" : p.status === "pending" ? "yellow" : "grey"}>{p.status_display}</Pill>{!p.livemode && <span className="ba-hint"> test</span>}</td></tr>
            ))}</tbody>
          </table></div>
        )}
        <p className="ba-hint" style={{ marginTop: 10 }}>L'argent des commandes arrive directement sur le compte Stripe de chaque restaurant : il ne passe pas par vous. Le détail (versements, frais, litiges) se consulte dans Stripe.</p>
      </div>
    </div>
  );
}

export const BILLING_ADMIN_CSS = `
  .ba{display:flex;flex-direction:column;gap:20px;}
  .ba code{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:#F1F5F9;padding:1px 5px;border-radius:5px;overflow-wrap:anywhere;}
  .ba-text{font-size:13.5px;line-height:1.6;color:var(--text);}
  .ba-hint{font-size:12px;color:var(--text-soft);line-height:1.5;font-weight:400;}
  .ba-name{font-size:14px;font-weight:700;color:var(--text);overflow-wrap:anywhere;}
  .ba-k{font-size:11px;font-weight:700;color:var(--text-soft);text-transform:uppercase;letter-spacing:.5px;flex:0 0 150px;}
  .ba-pill{display:inline-block;font-size:12px;font-weight:700;padding:4px 10px;border-radius:999px;line-height:1.35;max-width:100%;overflow-wrap:anywhere;}
  .ba-pill.green{background:#DCFCE7;color:#166534;}.ba-pill.yellow{background:#FEF3C7;color:#92400E;}.ba-pill.red{background:#FEE2E2;color:#B91C1C;}
  .ba-pill.grey{background:#F1F5F9;color:#475569;}.ba-pill.indigo{background:#EEF2FF;color:#4338CA;}
  .ba-switch{display:flex;gap:10px;align-items:flex-start;padding:11px 0;border-top:1px solid var(--border);font-size:13.5px;color:var(--text);cursor:pointer;}
  .ba-switch:first-of-type{border-top:none;padding-top:0;}
  .ba-switch input,.ba-check input{width:20px;height:20px;flex-shrink:0;accent-color:var(--primary);}
  .ba-switch input{margin-top:2px;}
  .ba-check{display:flex;gap:8px;align-items:center;font-size:13px;font-weight:600;color:var(--text);cursor:pointer;min-height:36px;}
  .ba-form{display:flex;flex-direction:column;gap:12px;background:var(--bg);border:1px solid var(--border);border-radius:12px;padding:14px;margin:10px 0;}
  .ba-form-row{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;}
  .ba-form textarea.fi{resize:vertical;min-height:90px;}
  .ba-resto{border-top:1px solid var(--border);padding:14px 0;}.ba-resto:first-of-type{border-top:none;padding-top:0;}
  .ba-resto-hd{display:flex;justify-content:space-between;gap:12px;margin-bottom:10px;}
  .ba-lines{display:flex;flex-direction:column;gap:8px;margin-bottom:12px;}
  .ba-lines>div{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
  .ba-plans{display:flex;flex-direction:column;}
  .ba-plan{display:flex;gap:12px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;border-top:1px solid var(--border);padding:12px 0;}
  .ba-plan:first-child{border-top:none;}
  .ba-plan-actions{display:flex;gap:8px;flex-wrap:wrap;}
  .ba-table-wrap{overflow-x:auto;}
  .ba-link{color:var(--primary);font-weight:700;text-decoration:underline;}
  .ba-table{width:100%;border-collapse:collapse;font-size:13px;}
  .ba-table th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--text-soft);padding:8px 10px;border-bottom:2px solid var(--border);white-space:nowrap;}
  .ba-table td{padding:10px;border-bottom:1px solid var(--border);vertical-align:middle;}
  @media(max-width:600px){.ba-k{flex-basis:100%;}.ba-table td,.ba-table th{padding:8px 6px;}}
`;
