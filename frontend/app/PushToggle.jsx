"use client";
/**
 * PushToggle — active / désactive les notifications push sur cet appareil.
 *   variant "banner" : encart discret (page de suivi de commande)
 *   variant "row"    : ligne avec interrupteur (profil client, paramètres restaurateur)
 *
 * La ligne « row » est TOUJOURS affichée, avec son état en clair (Activées / Désactivées / Bloquées /
 * Indisponibles) : quand l'appareil ne peut pas recevoir de notifications, on dit pourquoi et quoi faire
 * (iPhone : installer l'application d'abord) au lieu de faire disparaître le réglage.
 */
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { getPushState, enablePush, disablePush, sendTestPush } from "../lib/push";
import { installPlatform, isStandalone } from "../lib/install";
import { InstallHelp, INSTALL_CSS } from "./single";

const PILLS = {
  on:      { text: "Activées",      bg: "#DCFCE7", fg: "#166534" },
  off:     { text: "Désactivées",   bg: "#F1F5F9", fg: "#475569" },
  blocked: { text: "Bloquées",      bg: "#FEF3C7", fg: "#92400E" },
  none:    { text: "Indisponibles", bg: "#F1F5F9", fg: "#64748B" },
  wait:    { text: "Vérification…", bg: "#F1F5F9", fg: "#64748B" },
};

/** Où réautoriser les notifications une fois qu'elles ont été refusées (le navigateur ne redemande plus). */
function unblockHelp(platform, standalone, appName) {
  if (platform === "ios") return `Pour les réautoriser : Réglages de l'iPhone → Notifications → ${appName} → « Autoriser les notifications ».`;
  if (platform === "desktop") return "Pour les réautoriser : cliquez sur l'icône à gauche de l'adresse du site → Notifications → Autoriser, puis rechargez la page.";
  if (standalone) return "Pour les réautoriser : appui long sur l'icône de l'application → « Infos sur l'appli » → Notifications → Autoriser.";
  return "Pour les réautoriser : touchez l'icône à gauche de l'adresse du site → Autorisations → Notifications → Autoriser.";
}

export default function PushToggle({ variant = "row", label = "Notifications sur cet appareil", hint, withTest = false, staff = false, appName = "cette application", onMessage }) {
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [device, setDevice] = useState({ platform: "desktop", standalone: false });
  const [help, setHelp] = useState(false);
  const refresh = () => getPushState().then(setState).catch(() => setState({ supported: false }));
  useEffect(() => {
    setDevice({ platform: installPlatform(), standalone: isStandalone() });
    refresh();
    // Au retour des réglages du téléphone (autorisation rendue ou retirée), l'état affiché se met à jour.
    const onVisible = () => { if (document.visibilityState === "visible") refresh(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, []);

  const say = (text, ok = true) => { setMsg(text); onMessage && onMessage(text, ok); };
  const toggle = async () => {
    if (!state) return;
    setBusy(true); setMsg("");
    try {
      if (state.subscribed) { await disablePush(); say("Notifications désactivées sur cet appareil."); }
      else { await enablePush(); say("Notifications activées ✓"); }
      await refresh();
    } catch (e) { say(e.message, false); }
    finally { setBusy(false); }
  };
  const test = async () => {
    setBusy(true);
    try { const n = await sendTestPush(); say(n ? "Notification de test envoyée." : "Aucun appareil abonné.", !!n); }
    catch (e) { say(e.message, false); }
    finally { setBusy(false); }
  };

  const denied = !!state && state.permission === "denied";

  if (variant === "banner") {
    // Rien à proposer ici (appareil ou serveur non prêt, déjà abonné) : le réglage complet est dans le profil.
    if (!state || !state.supported || !state.enabled || state.subscribed) return null;
    return (
      <div style={{ margin: "14px 0", background: "#EFF6FF", border: "1px solid #BFDBFE", borderRadius: 12, padding: "12px 14px", display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <span style={{ fontSize: 13, color: "#1E3A8A", flex: 1, minWidth: 180 }}>🔔 Recevez une notification dès que votre commande est prête, même si l'application est fermée.</span>
        {denied
          ? <span style={{ fontSize: 12, color: "#B45309" }}>Notifications bloquées dans le navigateur.</span>
          : <button onClick={toggle} disabled={busy} style={{ background: "#1D4ED8", color: "#fff", border: "none", borderRadius: 10, padding: "8px 14px", fontWeight: 700, fontSize: 13, cursor: "pointer", fontFamily: "inherit" }}>{busy ? "…" : "Activer"}</button>}
        {msg && <span style={{ fontSize: 12, width: "100%", color: "#475569" }}>{msg}</span>}
      </div>
    );
  }

  // ── Ligne de réglage : toujours visible ──
  const { platform, standalone } = device;
  const needsInstall = !!state && !state.supported && platform === "ios" && !standalone;
  const status = !state ? "wait" : !state.supported || !state.enabled ? "none" : denied ? "blocked" : state.subscribed ? "on" : "off";
  const pill = PILLS[status];
  const usable = status === "on" || status === "off";
  let detail = hint || (status === "on" ? "Cet appareil reçoit les notifications." : "Activez l'interrupteur pour être prévenu sur cet appareil.");
  if (status === "none" && state.supported) detail = staff ? "Pas encore disponible sur ce serveur (clés VAPID absentes)." : "Le restaurant n'a pas encore activé les notifications.";
  else if (needsInstall) detail = "Sur iPhone et iPad, les notifications fonctionnent une fois l'application installée sur l'écran d'accueil. Installez-la, ouvrez-la depuis son icône, puis revenez ici.";
  else if (status === "none" && platform === "ios") detail = "Les notifications demandent iOS 16.4 ou plus récent : mettez votre appareil à jour.";
  else if (status === "none") detail = "Ce navigateur ne prend pas en charge les notifications. Ouvrez l'application dans Chrome, Edge, Firefox ou Safari.";
  else if (status === "blocked") detail = `Vous les avez refusées sur cet appareil. ${unblockHelp(platform, standalone, appName)}`;
  const small = { background: "none", border: "1.5px solid #E2E8F0", borderRadius: 8, padding: "6px 10px", fontSize: 12, fontWeight: 700, cursor: "pointer", fontFamily: "inherit", color: "inherit" };

  return (
    <div style={{ padding: "10px 0" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <p style={{ fontWeight: 700, fontSize: 14, display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span>🔔 {label}</span>
            <span data-push-status={status} style={{ fontSize: 11, fontWeight: 700, padding: "2px 8px", borderRadius: 999, background: pill.bg, color: pill.fg, whiteSpace: "nowrap" }}>{pill.text}</span>
          </p>
          <p style={{ fontSize: 12, color: "#64748B", marginTop: 3, lineHeight: 1.5 }}>{detail}</p>
        </div>
        {usable && (
          <button onClick={toggle} disabled={busy} role="switch" aria-checked={state.subscribed} aria-label={label}
            style={{ flexShrink: 0, width: 54, height: 32, borderRadius: 16, border: "none", cursor: "pointer", position: "relative", background: state.subscribed ? "#16A34A" : "#CBD5E1", opacity: busy ? .6 : 1, transition: "background .2s" }}>
            <span style={{ position: "absolute", top: 3, left: state.subscribed ? 25 : 3, width: 26, height: 26, borderRadius: "50%", background: "#fff", transition: "left .2s", boxShadow: "0 1px 3px rgba(0,0,0,.3)" }} />
          </button>
        )}
      </div>
      {(needsInstall || (withTest && status === "on")) && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
          {needsInstall && <button onClick={() => setHelp(true)} style={small}>{"📲 Comment installer l'application ?"}</button>}
          {withTest && status === "on" && <button onClick={test} disabled={busy} style={small}>Envoyer une notification de test</button>}
        </div>
      )}
      {msg && <p style={{ fontSize: 12, color: "#475569", marginTop: 6 }}>{msg}</p>}
      {/* Rendue dans <body> : un parent animé (transform) retiendrait sinon la fenêtre dans son bloc au lieu de l'écran. */}
      {help && createPortal(<><style>{INSTALL_CSS}</style><InstallHelp appName={appName} platform={platform} onClose={() => setHelp(false)} /></>, document.body)}
    </div>
  );
}
