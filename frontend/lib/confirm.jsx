"use client";
// lib/confirm.jsx — fenêtre de confirmation de l'application (remplace window.confirm du navigateur).
//
//   if (!(await confirmDialog({ title: "Supprimer ce plat ?", confirm: "Supprimer", danger: true }))) return;
//
// Un seul <ConfirmHost/> est monté dans le layout racine ; confirmDialog() s'appelle de n'importe où et rend
// une promesse : true si l'utilisateur confirme, false s'il annule (bouton, touche Échap, clic à côté).
import { useEffect, useRef, useState } from "react";

let open = null;                    // fourni par le <ConfirmHost/> monté

export function confirmDialog(options) {
  const o = typeof options === "string" ? { title: options } : (options || {});
  if (!open) {                      // hôte absent (ne devrait pas arriver) : on ne bloque pas l'action pour autant
    return Promise.resolve(typeof window !== "undefined" ? window.confirm([o.title, o.message].filter(Boolean).join("\n\n")) : false);
  }
  return new Promise(resolve => open({ ...o, resolve }));
}

export default function ConfirmHost() {
  const [dialog, setDialog] = useState(null);
  const okRef = useRef(null), cancelRef = useRef(null), lastFocus = useRef(null);

  useEffect(() => {
    open = (d) => { lastFocus.current = document.activeElement; setDialog(prev => { prev?.resolve(false); return d; }); };
    return () => { open = null; };
  }, []);

  const close = (answer) => {
    if (!dialog) return;
    dialog.resolve(answer);
    setDialog(null);
    try { lastFocus.current?.focus?.(); } catch {}
  };

  useEffect(() => {
    if (!dialog) return;
    (dialog.danger ? cancelRef : okRef).current?.focus();      // action sensible : le choix sans risque a le focus
    const onKey = (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(false); }
      if (e.key === "Tab") {                                     // le focus reste dans la fenêtre
        const els = [cancelRef.current, okRef.current].filter(Boolean);
        const i = els.indexOf(document.activeElement);
        e.preventDefault();
        els[(i + (e.shiftKey ? els.length - 1 : 1)) % els.length]?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", onKey); document.body.style.overflow = overflow; };
  }, [dialog]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!dialog) return null;
  const paragraphs = String(dialog.message || "").split(/\n{2,}/).map(p => p.trim()).filter(Boolean);
  return (
    <div className="cfm-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) close(false); }}>
      <style>{CSS}</style>
      <div className="cfm-box" role="alertdialog" aria-modal="true" aria-labelledby="cfm-title" aria-describedby={paragraphs.length ? "cfm-text" : undefined}>
        <div className={`cfm-icon ${dialog.danger ? "danger" : ""}`} aria-hidden="true">{dialog.icon || (dialog.danger ? "!" : "?")}</div>
        <h2 id="cfm-title" className="cfm-title">{dialog.title}</h2>
        {paragraphs.length > 0 && <div id="cfm-text" className="cfm-text">{paragraphs.map((p, i) => <p key={i}>{p}</p>)}</div>}
        <div className="cfm-actions">
          <button ref={cancelRef} type="button" className="cfm-btn cfm-cancel" data-confirm-cancel onClick={() => close(false)}>{dialog.cancel || "Annuler"}</button>
          <button ref={okRef} type="button" className={`cfm-btn cfm-ok ${dialog.danger ? "danger" : ""}`} data-confirm-ok onClick={() => close(true)}>{dialog.confirm || "Confirmer"}</button>
        </div>
      </div>
    </div>
  );
}

const CSS = `
  .cfm-overlay{position:fixed;inset:0;z-index:10000;background:rgba(15,23,42,.55);display:flex;align-items:center;justify-content:center;
    padding:20px;padding-bottom:calc(20px + env(safe-area-inset-bottom));animation:cfmFade .15s ease;-webkit-tap-highlight-color:transparent;}
  .cfm-box{width:100%;max-width:400px;max-height:calc(100dvh - 40px);overflow-y:auto;background:#fff;border-radius:20px;padding:26px 24px 20px;
    box-shadow:0 24px 64px rgba(15,23,42,.28);text-align:center;animation:cfmPop .18s ease;font-family:inherit;color:#1E293B;}
  .cfm-icon{width:48px;height:48px;border-radius:50%;margin:0 auto 14px;display:flex;align-items:center;justify-content:center;
    font-size:22px;font-weight:800;line-height:1;background:#FFF0E8;color:var(--primary,#FF6B2C);font-family:'Sora',sans-serif;}
  .cfm-icon.danger{background:#FEE2E2;color:#DC2626;}
  .cfm-title{font-family:'Sora',sans-serif;font-size:17px;font-weight:800;line-height:1.35;margin:0;color:#0F172A;overflow-wrap:anywhere;}
  .cfm-text{margin-top:10px;font-size:14px;line-height:1.55;color:#475569;overflow-wrap:anywhere;}
  .cfm-text p{margin:0;} .cfm-text p+p{margin-top:8px;}
  .cfm-actions{display:flex;gap:10px;margin-top:22px;}
  .cfm-btn{flex:1;min-width:0;min-height:46px;padding:10px 14px;border-radius:12px;border:none;font-family:inherit;font-size:14px;font-weight:700;cursor:pointer;transition:filter .15s,background .15s;}
  .cfm-btn:focus-visible{outline:3px solid rgba(59,130,246,.45);outline-offset:2px;}
  .cfm-cancel{background:#F1F5F9;color:#1E293B;} .cfm-cancel:hover{background:#E2E8F0;}
  .cfm-ok{background:var(--primary,#FF6B2C);color:#fff;} .cfm-ok:hover{filter:brightness(.94);}
  .cfm-ok.danger{background:#DC2626;}
  @media(max-width:380px){.cfm-actions{flex-direction:column-reverse;}}
  @keyframes cfmFade{from{opacity:0;}to{opacity:1;}}
  @keyframes cfmPop{from{opacity:0;transform:translateY(8px) scale(.97);}to{opacity:1;transform:none;}}
  @media(prefers-reduced-motion:reduce){.cfm-overlay,.cfm-box{animation:none;}}
`;
