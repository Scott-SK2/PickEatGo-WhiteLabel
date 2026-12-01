"use client";
/**
 * lib/install.js — installation de l'application sur l'appareil (PWA).
 *
 * Le navigateur n'émet « beforeinstallprompt » qu'une fois, peu après le chargement : on le capte ici, dès
 * l'import du module, et on le garde pour le moment où la personne touche « Installer » (bannière, pied de
 * page, tableau de bord). Sans ce signal (iPhone, Samsung Internet, Firefox), on affiche la marche à suivre.
 *
 *   useInstall() → { canPrompt, installed, platform, install() }
 */
import { useEffect, useState } from "react";

let deferred = null;
let installedFlag = false;
const subscribers = new Set();
const notify = () => subscribers.forEach((fn) => fn({}));

if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e; notify(); });
  window.addEventListener("appinstalled", () => { deferred = null; installedFlag = true; notify(); });
}

export function isStandalone() {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
}

/** "ios" | "samsung" | "firefox" | "android" | "desktop" — pour afficher la bonne marche à suivre. */
export function installPlatform() {
  if (typeof window === "undefined") return "desktop";
  const ua = window.navigator.userAgent || "";
  if (/iphone|ipad|ipod/i.test(ua) || (/macintosh/i.test(ua) && window.navigator.maxTouchPoints > 1)) return "ios";
  if (/samsungbrowser/i.test(ua)) return "samsung";
  if (/firefox|fxios/i.test(ua)) return "firefox";
  if (/android/i.test(ua)) return "android";
  return "desktop";
}

export const INSTALL_STEPS = {
  ios: ["Ouvrez cette page dans Safari.", "Touchez le bouton Partager (le carré avec une flèche vers le haut).", "Choisissez « Sur l'écran d'accueil », puis « Ajouter »."],
  samsung: ["Touchez le menu ☰ en bas à droite.", "Choisissez « Ajouter la page à », puis « Écran d'accueil ».", "Confirmez avec « Ajouter »."],
  firefox: ["Touchez le menu ⋮.", "Choisissez « Ajouter à l'écran d'accueil ».", "Confirmez avec « Ajouter »."],
  android: ["Touchez le menu ⋮ en haut à droite de Chrome.", "Choisissez « Installer l'application » ou « Ajouter à l'écran d'accueil ».", "Confirmez avec « Installer »."],
  desktop: ["Dans Chrome ou Edge, cliquez sur l'icône d'installation à droite de la barre d'adresse (un écran avec une flèche).", "Sinon : menu ⋮ → « Caster, enregistrer et partager » → « Installer la page en tant qu'application ».", "Confirmez avec « Installer »."],
};

/** Lance la fenêtre d'installation du navigateur. Retourne false si le navigateur ne l'a pas proposée. */
export async function promptInstall() {
  if (!deferred) return false;
  const event = deferred;
  deferred = null;
  try { event.prompt(); await event.userChoice; } catch {}
  notify();
  return true;
}

export function useInstall() {
  const [, bump] = useState({});
  const [ready, setReady] = useState(false);          // évite un écart entre le rendu serveur et le navigateur
  useEffect(() => { setReady(true); subscribers.add(bump); return () => { subscribers.delete(bump); }; }, []);
  return {
    canPrompt: ready && !!deferred,
    installed: ready && (installedFlag || isStandalone()),
    platform: ready ? installPlatform() : "desktop",
    ready,
    install: promptInstall,
  };
}
