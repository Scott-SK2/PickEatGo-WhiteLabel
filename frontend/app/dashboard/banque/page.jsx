"use client";
/**
 * /dashboard/banque — retour de Ponto après l'autorisation (ou après le renouvellement de l'accord d'une banque).
 *
 * C'est l'adresse de redirection déclarée dans le portail développeur d'Isabel. Ponto y renvoie le restaurateur
 * avec ?code=…&state=… (ou ?error=…). La page transmet ces valeurs au serveur, qui enregistre la connexion, puis
 * ouvre le tableau de bord sur l'onglet Banque.
 */
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { post } from "../shared";
import { BANK_OPEN_KEY, BANK_NOTICE_KEY } from "../bank";

const BACK = "/dashboard#sales";

function Callback() {
  const params = useSearchParams();
  // Lus une seule fois : l'adresse est nettoyée aussitôt (le code d'autorisation ne reste pas dans l'historique)
  const [{ code, state, error }] = useState(() => ({ code: params.get("code") || "", state: params.get("state") || "", error: params.get("error") || "" }));
  const [failure, setFailure] = useState("");
  const done = useRef(false);

  useEffect(() => {
    if (done.current) return;                       // le code est à usage unique : un seul envoi, même si l'effet est rejoué
    done.current = true;
    window.history.replaceState(null, "", "/dashboard/banque");
    const leave = (text, ok) => {
      try { sessionStorage.setItem(BANK_OPEN_KEY, "1"); if (text) sessionStorage.setItem(BANK_NOTICE_KEY, JSON.stringify({ text, ok })); } catch {}
      window.location.replace(BACK);
    };
    let reauth = false;
    try { reauth = sessionStorage.getItem("pickeatgo_bank_reauth") === "1"; sessionStorage.removeItem("pickeatgo_bank_reauth"); } catch {}
    if (!localStorage.getItem("access")) { window.location.replace("/login"); return; }
    if (code && state) {
      post("/banking/callback/", { code, state })
        .then(() => leave("Banque connectée : vos comptes et mouvements sont importés.", true))
        .catch((e) => setFailure(e.message || "La connexion n'a pas abouti."));
    } else if (error) {
      setFailure("La connexion n'a pas été finalisée dans Ponto. Vous pouvez la relancer quand vous voulez.");
    } else if (reauth) {
      leave("Accord renouvelé. Touchez « Actualiser » pour relire vos comptes.", true);
    } else {
      leave("", true);
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div style={{ minHeight: "100dvh", display: "flex", alignItems: "center", justifyContent: "center", background: "#F8FAFC", padding: 24, fontFamily: "'Instrument Sans', system-ui, sans-serif" }}>
      <div style={{ background: "#fff", border: "1px solid #E2E8F0", borderRadius: 20, padding: "32px 28px", maxWidth: 420, width: "100%", textAlign: "center", boxShadow: "0 8px 32px rgba(15,23,42,.08)" }}>
        <p style={{ fontSize: 40, marginBottom: 12 }}>🏦</p>
        {failure ? (
          <>
            <h1 style={{ fontFamily: "'Sora', sans-serif", fontSize: 20, fontWeight: 800, color: "#1E293B", marginBottom: 10 }}>Connexion non aboutie</h1>
            <p role="alert" style={{ fontSize: 14, color: "#B91C1C", lineHeight: 1.6, marginBottom: 20 }}>{failure}</p>
            <button onClick={() => { try { sessionStorage.setItem(BANK_OPEN_KEY, "1"); } catch {} window.location.replace(BACK); }}
              style={{ background: "#FF6B2C", color: "#fff", border: "none", borderRadius: 12, padding: "12px 20px", fontSize: 15, fontWeight: 700, cursor: "pointer", fontFamily: "inherit", width: "100%" }}>Retour au tableau de bord</button>
          </>
        ) : (
          <>
            <h1 style={{ fontFamily: "'Sora', sans-serif", fontSize: 20, fontWeight: 800, color: "#1E293B", marginBottom: 10 }}>Connexion à votre banque…</h1>
            <p style={{ fontSize: 14, color: "#64748B", lineHeight: 1.6 }}>Nous enregistrons votre accord et importons vos comptes. Cela prend quelques secondes.</p>
          </>
        )}
      </div>
    </div>
  );
}

export default function BankCallbackPage() {
  return <Suspense fallback={null}><Callback /></Suspense>;
}
