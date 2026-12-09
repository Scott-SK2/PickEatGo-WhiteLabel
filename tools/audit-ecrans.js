// Audit d'adaptation aux écrans (édition Marque Blanche, mode mono-restaurant).
//
// Ouvre chaque écran — site client, tableau de bord, écran caissier, console éditeur, connexion — sur 17 tailles
// (téléphones de 320 à 430 px, téléphone en paysage, tablettes portrait et paysage, ordinateurs) et relève
// automatiquement, en haut de page puis une fois la page défilée jusqu'en bas :
//   hors-ecran, page-defile-horizontalement  un bloc sort de l'écran à gauche ou à droite
//   rogne                                    un bouton ou un champ est coupé par son parent
//   inaccessible, fenetre-coupee             un bouton d'un menu fixe ou d'une fenêtre est hors de l'écran, sans défilement pour l'atteindre
//   recouvert, texte-recouvert, chevauchement  deux éléments se superposent
//   texte-deborde, texte-coupe, texte-ecrase un libellé sort de sa boîte ou s'écrase sur 4 lignes et plus
//   cible-petite                             une cible tactile fait moins de 28 px
//
// Prérequis : backend en DEBUG avec les données de `python manage.py seed_demo`, frontend `next start`,
// Playwright et Chromium, puis la préparation des sessions :
//     AUDIT_DIR=/tmp/audit python manage.py shell < ../tools/audit_ecrans_prepare.py     (depuis backend/)
// Usage :
//     AUDIT_BASE=http://localhost:3000 node tools/audit-ecrans.js /tmp/audit
//     TAILLES=tel-320,ipad-p,ipad-l SCENES=client,tableau node tools/audit-ecrans.js /tmp/audit
//     SELFTEST=1 node tools/audit-ecrans.js        vérifie les détecteurs sur une page volontairement défectueuse
// Variables : AUDIT_BASE (adresse du frontend), AUDIT_PIN (code d'un employé, 4826 par défaut), CHROMIUM (chemin
// de l'exécutable si Playwright ne trouve pas le sien), CAPTURES=0 pour ne pas enregistrer d'images.
// Sortie : <dossier>/rapport.json, <dossier>/captures/*.png et un résumé regroupé par élément.
// Le débit de l'API (600 requêtes par heure pour un visiteur) doit être relevé le temps de l'audit.
let chromium;
try { ({ chromium } = require("playwright")); } catch { ({ chromium } = require("playwright-core")); }
const fs = require("fs");
const OUT = process.argv[2] || "audit-ecrans";
const BASE = process.env.AUDIT_BASE || "http://localhost:3000";
const PIN = process.env.AUDIT_PIN || "4826";
const ONLY_SCENES = process.env.SCENES ? process.env.SCENES.split(",") : null;
const LAUNCH = { args: ["--no-sandbox"], ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) };
const SELFTEST = process.env.SELFTEST === "1";
const TOK = SELFTEST ? {} : JSON.parse(fs.readFileSync(`${OUT}/jetons.json`, "utf8"));
const ORDER = TOK.order;

const VIEWPORTS = [
  ["tel-320", 320, 568, true], ["tel-360", 360, 740, true], ["tel-390", 390, 844, true], ["tel-430", 430, 932, true],
  ["tel-paysage", 844, 390, true], ["tab-600", 600, 960, true],
  ["ipad-mini-p", 744, 1133, true], ["ipad-p", 768, 1024, true], ["ipad-air-p", 820, 1180, true], ["ipad-pro11-p", 834, 1194, true],
  ["ipad-l", 1024, 768, true], ["ipad-mini-l", 1133, 744, true], ["ipad-air-l", 1180, 820, true], ["ipad-pro13-l", 1366, 1024, true],
  ["pc-1280", 1280, 720, false], ["pc-1440", 1440, 900, false], ["pc-1920", 1920, 1080, false],
].filter(v => !process.env.TAILLES || process.env.TAILLES.split(",").includes(v[0]));
const SHOTS = process.env.CAPTURES !== "0";

// ── Détecteurs, exécutés dans la page ──
function detect() {
  const vw = window.innerWidth, vh = window.innerHeight, out = [];
  const txt = (el) => (el.getAttribute("aria-label") || el.innerText || el.value || el.placeholder || "").replace(/\s+/g, " ").trim().slice(0, 40);
  const name = (el) => { const c = typeof el.className === "string" ? el.className.trim().split(/\s+/).slice(0, 2).join(".") : ""; return el.tagName.toLowerCase() + (c ? "." + c : ""); };
  const where = (el) => { const chain = []; for (let p = el; p && p !== document.body && chain.length < 3; p = p.parentElement) chain.push(name(p)); return chain.reverse().join(" > "); };
  const add = (k, el, d = "") => out.push({ k, el: where(el), t: txt(el), d });
  const visible = (el, cs) => cs.display !== "none" && cs.visibility !== "hidden" && +cs.opacity !== 0;
  const decorative = (el) => !!el.closest("[aria-hidden=true], .sh-float, .sh-emojis");
  const scrollsX = (p, cs) => /(auto|scroll)/.test(cs.overflowX);
  const scrollsY = (p, cs) => /(auto|scroll)/.test(cs.overflowY);
  const INTERACTIVE = "button, a[href], input:not([type=hidden]), select, textarea, [role=switch], [role=button]";

  const doc = document.documentElement;
  if (doc.scrollWidth > vw + 1) out.push({ k: "page-defile-horizontalement", el: "html", t: "", d: `${doc.scrollWidth}px pour ${vw}px` });

  const all = [...document.querySelectorAll("body *")];
  const rects = new Map(), styles = new Map();
  for (const el of all) { styles.set(el, getComputedStyle(el)); rects.set(el, el.getBoundingClientRect()); }
  const offX = (el) => { const r = rects.get(el); return r.right > vw + 1.5 || r.left < -1.5; };

  for (const el of all) {
    const cs = styles.get(el), r = rects.get(el);
    if (!visible(el, cs) || r.width < 1 || r.height < 1 || decorative(el)) continue;
    // ancêtres : défilement, rognage, position fixe
    let hidden = false, inScrollX = false, inScrollY = false, fixedRoot = null, clipX = null, clipY = null;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ps = styles.get(p); if (!ps) break;
      if (!visible(p, ps)) { hidden = true; break; }
      if (scrollsX(p, ps)) inScrollX = true; else if (!clipX && /(hidden|clip)/.test(ps.overflowX)) clipX = p;
      if (scrollsY(p, ps)) inScrollY = true; else if (!clipY && /(hidden|clip)/.test(ps.overflowY)) clipY = p;
      if (!fixedRoot && (ps.position === "fixed" || ps.position === "sticky")) fixedRoot = p;
    }
    if (hidden) continue;
    if (cs.position === "fixed" || cs.position === "sticky") fixedRoot = fixedRoot || el;
    const interactive = el.matches(INTERACTIVE);
    let scrolledOut = false; { const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) { const ps = styles.get(p); if (!ps) break; if (ps.overflowX !== "visible" || ps.overflowY !== "visible") { const a = rects.get(p); if (cx < a.left || cx > a.right || cy < a.top || cy > a.bottom) { scrolledOut = true; break; } } } }

    // 1. Élément qui sort de l'écran à gauche ou à droite (on ne signale que la racine du dépassement)
    if (offX(el) && !inScrollX && !clipX && !(el.parentElement && el.parentElement !== document.body && offX(el.parentElement) && visible(el.parentElement, styles.get(el.parentElement))))
      add("hors-ecran", el, `gauche ${Math.round(r.left)} droite ${Math.round(r.right)} / ${vw}`);

    // 2. Élément cliquable rogné par un parent (overflow:hidden)
    if (interactive) {
      if (clipX && !inScrollX) { const a = rects.get(clipX); if (r.right > a.right + 1.5 || r.left < a.left - 1.5) add("rogne", el, `dépasse de ${Math.round(Math.max(r.right - a.right, a.left - r.left))}px dans ${name(clipX)}`); }
      if (clipY && !inScrollY) { const a = rects.get(clipY); if (r.bottom > a.bottom + 1.5 || r.top < a.top - 1.5) add("rogne", el, `dépasse de ${Math.round(Math.max(r.bottom - a.bottom, a.top - r.top))}px (vertical) dans ${name(clipY)}`); }
      // 3. Élément cliquable dans un bloc fixe / collant, hors de l'écran et sans défilement pour l'atteindre
      if (fixedRoot && !inScrollY && !scrollsY(el, cs)) {
        const fr = rects.get(fixedRoot), fs = styles.get(fixedRoot);
        const pinned = fs.position === "fixed" || (fs.position === "sticky" && fr.height >= vh - 2);
        if (pinned && (r.bottom > vh + 1.5 || r.top < -1.5)) add("inaccessible", el, `bas à ${Math.round(r.bottom)} pour un écran de ${vh}`);
      }
    }

    // 4. Contenu plus large que sa boîte (texte qui sort d'un bouton, d'une étiquette, d'une carte)
    if (cs.display !== "inline" && el.scrollWidth > el.clientWidth + 1.5 && el.clientWidth > 0 && !scrollsX(el, cs)) {
      const hasText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
      const ellipsis = cs.textOverflow === "ellipsis" && /(hidden|clip)/.test(cs.overflowX);
      if ((hasText || interactive) && !ellipsis && !el.querySelector(".cart-badge, .sb-badge, .notif-badge") && el.tagName !== "SELECT" && el.tagName !== "INPUT" && el.tagName !== "TEXTAREA")
        add(/(hidden|clip)/.test(cs.overflowX) ? "texte-coupe" : "texte-deborde", el, `contenu ${el.scrollWidth}px dans ${el.clientWidth}px`);
    }

    // 5. Boutons frères qui se chevauchent
    if (interactive && el.parentElement) {
      for (const sib of el.parentElement.children) {
        if (sib === el || !sib.matches(INTERACTIVE) || !(el.compareDocumentPosition(sib) & 4)) continue;
        const ss = styles.get(sib), q = rects.get(sib); if (!ss || !visible(sib, ss) || q.width < 1) continue;
        if (cs.position === "absolute" || ss.position === "absolute") continue;
        const ix = Math.min(r.right, q.right) - Math.max(r.left, q.left), iy = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
        if (ix > 3 && iy > 3) add("chevauchement", el, `avec « ${txt(sib)} » (${Math.round(ix)}×${Math.round(iy)}px)`);
      }
    }

    // 8. Élément cliquable recouvert par un autre bloc (même zone : tous deux dans la page, ou dans la même barre fixe)
    if (interactive && !scrolledOut && r.top >= 0 && r.bottom <= vh && r.left >= 0 && r.right <= vw && !el.disabled) {
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      if (top && top !== el && !el.contains(top) && !top.contains(el)) {
        let topFixed = null; for (let p = top; p && p !== document.body; p = p.parentElement) { const ps = styles.get(p) || getComputedStyle(p); if (ps.position === "fixed" || ps.position === "sticky") { topFixed = p; break; } }
        const label = el.closest("label"); const sameLabel = label && label.contains(top);
        if (topFixed === fixedRoot && !sameLabel && getComputedStyle(top).pointerEvents !== "none") add("recouvert", el, `par ${name(top)} « ${txt(top).slice(0, 24)} »`);
      }
    }

    // 9. Texte écrasé : un libellé d'au moins 12 caractères coupé sur 4 lignes ou plus dans une colonne étroite
    const ownText = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim();
    if (ownText.length >= 12 && cs.display !== "inline" && r.width < 90) {
      const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.3;
      if (r.height / lh >= 3.6) add("texte-ecrase", el, `${Math.round(r.width)}px de large sur ${Math.round(r.height / lh)} lignes`);
    }
    // 10. Texte recouvert par un autre bloc
    if (ownText.length >= 3 && !interactive && !scrolledOut && !document.querySelector(".notif-panel") && r.top >= 0 && r.bottom <= vh && r.left >= 0 && r.right <= vw && r.width > 12) {
      const top = document.elementFromPoint(r.left + Math.min(r.width / 2, 40), r.top + r.height / 2);
      if (top && top !== el && !el.contains(top) && !top.contains(el)) {
        let topFixed = null; for (let p = top; p && p !== document.body; p = p.parentElement) { const ps = styles.get(p) || getComputedStyle(p); if (ps.position === "fixed" || ps.position === "sticky") { topFixed = p; break; } }
        const ts = getComputedStyle(top), tr = top.getBoundingClientRect();
        if (topFixed === fixedRoot && ts.pointerEvents !== "none" && !(clipX || clipY) && [...top.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) || (topFixed === fixedRoot && top.matches(INTERACTIVE) && tr.width < 120))
          add("texte-recouvert", el, `par ${name(top)} « ${txt(top).slice(0, 24)} »`);
      }
    }

    // 6. Cible tactile trop petite (appareils tactiles)
    if (interactive && window.__touch && (r.width < 28 || r.height < 28) && !el.matches("a[href]") && cs.display !== "inline" && el.type !== "checkbox" && el.type !== "radio")
      add("cible-petite", el, `${Math.round(r.width)}×${Math.round(r.height)}px`);
  }
  // 7. Bloc fixe plus haut que l'écran sans défilement interne (fenêtre modale coupée)
  for (const el of all) {
    const cs = styles.get(el), r = rects.get(el);
    if (cs.position !== "fixed" || !visible(el, cs) || r.height < 40) continue;
    for (const child of el.children) {
      const c = rects.get(child), s = styles.get(child); if (!s || !visible(child, s)) continue;
      if ((c.bottom > vh + 1.5 || c.top < -1.5) && !scrollsY(el, cs) && !scrollsY(child, s)) add("fenetre-coupee", child, `haut ${Math.round(c.top)} bas ${Math.round(c.bottom)} / ${vh}`);
    }
  }
  return out;
}

// ── Scènes ──
const click = async (page, sel, opt = {}) => { const l = typeof sel === "string" ? page.locator(sel).first() : sel; await l.click({ timeout: 6000, ...opt }); await page.waitForTimeout(450); };
const byText = (page, re, tag = "button") => page.locator(tag, { hasText: re }).first();
let navN = 0;
const go = async (page, path, sel) => { const t0 = Date.now(); path = path.replace(/(#|$)/, (m) => (path.includes("?") ? "&" : "?") + "n=" + (++navN) + m);   // navigation complète à chaque fois (un simple changement de # laisserait une fenêtre ouverte)
  await page.goto(BASE + path, { waitUntil: "load", timeout: 60000 }); if (sel) await page.waitForSelector(sel, { timeout: 30000 }); await page.waitForLoadState("networkidle", { timeout: 2500 }).catch(() => {}); await page.waitForTimeout(350); };

// Chaque scène : [nom, rôle, étapes]. Une étape « snap(nom) » lance les détecteurs sur l'état courant.
const SCENES = [
  ["client", "client", async (page, snap) => {
    await go(page, "/", ".sh-hero"); await snap("accueil");
    await click(page, ".sh-order-btn"); await page.waitForSelector(".mi-add-btn", { timeout: 30000 }); await snap("carte");
    await click(page, ".mi-add-btn"); if (await page.locator(".modal-add-btn").count()) { await snap("carte-fenetre-plat"); await click(page, ".modal-add-btn"); }
    await click(page, page.locator(".mi-add-btn").nth(2)).catch(() => {}); if (await page.locator(".modal-add-btn").count()) await click(page, ".modal-add-btn");
    await click(page, ".fab-cart"); await snap("panier");
    await byText(page, /Livraison/).click({ timeout: 3000 }).then(() => page.waitForTimeout(500)).then(() => snap("panier-livraison")).catch(() => {});
    await byText(page, /emporter/i).click({ timeout: 3000 }).catch(() => {}); await page.waitForTimeout(300);
  }],
  ["client-pages", "client", async (page, snap) => {
    await go(page, "/", ".sh-hero"); await click(page, ".nav-avatar"); await snap("profil");
    await click(page, page.locator("button:visible", { hasText: /Mes commandes/ }).last()); await page.waitForTimeout(800); await snap("historique");
    await go(page, "/#about", ".sf-footer"); await snap("a-propos");
    await go(page, "/#legal", ".sf-footer"); await snap("mentions-legales");
    // en dernier : une commande suivie ramène l'application sur l'écran de suivi à chaque rechargement
    await page.evaluate((o) => { for (const [k, v] of Object.entries({ num: o.number, id: o.id, step: "2", resto: o.resto, slot: o.slot, type: o.type })) localStorage.setItem("pickeatgo_order_" + k, v); }, ORDER);
    await go(page, "/#confirm", ".navbar"); await page.waitForTimeout(900); await snap("suivi-commande");
  }],
  ["visiteur", null, async (page, snap) => {
    await go(page, "/", ".sh-hero"); await snap("accueil-visiteur");
    await click(page, ".ib-btn").then(() => snap("aide-installation")).catch(() => {}); await click(page, ".ih-close").catch(() => {});
    await go(page, "/login", "input"); await snap("connexion");
    await click(page, byText(page, /Créer un compte|Inscription|S'inscrire/, "button, a")).then(() => snap("inscription")).catch(() => {});
    await go(page, "/login", "input"); await click(page, byText(page, /oublié/i, "button, a")).then(() => snap("mot-de-passe-oublie")).catch(() => {});
    await go(page, "/reset?token=abc&uid=1", "body"); await snap("nouveau-mot-de-passe");
  }],
  ["tableau", "resto", async (page, snap) => {
    for (const [hash, label] of [["dashboard", "accueil"], ["orders", "commandes"], ["menu", "carte"], ["stock", "stock"], ["sales", "ventes"], ["customers", "clients"], ["settings", "parametres"]]) {
      await go(page, "/dashboard#" + hash, ".sidebar"); await page.waitForTimeout(900); await snap("tb-" + label);
      // sous-onglets de l'écran
      const tabs = page.locator(".main .mini-tab, .main [role=tab], .main .seg-btn, .main .tab-btn, .main .myapp-tab");
      const n = Math.min(await tabs.count(), 10);
      for (let i = 0; i < n; i++) { try { const t = (await tabs.nth(i).innerText()).trim().slice(0, 18); await tabs.nth(i).click({ timeout: 3000 }); await page.waitForTimeout(450); await snap(`tb-${label}-onglet-${i + 1}-${t}`); } catch {} }
    }
  }],
  ["tableau-fenetres", "resto", async (page, snap) => {
    await go(page, "/dashboard#menu", ".sidebar"); await page.waitForTimeout(800);
    await click(page, byText(page, /Ajouter un plat|Nouveau plat|\+ Plat/)).then(() => snap("tb-fenetre-nouveau-plat")).catch(e => snap.fail("nouveau plat", e));
    await page.keyboard.press("Escape"); await go(page, "/dashboard#menu", ".sidebar"); await page.waitForTimeout(800);
    await click(page, page.locator(".main .icon-btn-sm").first()).then(() => snap("tb-fenetre-modifier-plat")).catch(e => snap.fail("modifier plat", e));
    await go(page, "/dashboard#dashboard", ".sidebar"); await page.waitForTimeout(800);
    await click(page, byText(page, /comptoir/i)).then(() => snap("tb-fenetre-vente-comptoir")).catch(e => snap.fail("vente comptoir", e));
    await go(page, "/dashboard#dashboard", ".sidebar"); await page.waitForTimeout(600);
    await click(page, page.locator("button[aria-label=Notifications]").first()).then(() => snap("tb-panneau-notifications")).catch(e => snap.fail("notifications", e));
    await go(page, "/dashboard#dashboard", ".sidebar"); await page.waitForTimeout(600);
    await click(page, page.locator(".sb-nav .sb-item").nth(6)).then(() => snap("tb-fenetre-code-caissier")).catch(e => snap.fail("code caissier", e));
    for (const d of PIN) await page.locator("button", { hasText: new RegExp("^" + d + "$") }).first().click({ timeout: 2500 }).catch(() => {});
    await page.waitForTimeout(1200);
    if (await page.locator(".staff-wrap").count()) { await snap("caisse-ecran"); await click(page, byText(page, /Encaisser une vente/)).then(() => snap("caisse-fenetre-vente")).catch(() => {}); }
    else snap.fail("écran caisse", new Error("non atteint"));
  }],
  ["console", "admin", async (page, snap) => {
    for (const hash of ["dashboard", "restaurants", "users", "contracts", "reports", "stats", "settings", "instance"]) {
      await go(page, "/admin#" + hash, "body"); await page.waitForTimeout(900); await snap("console-" + hash);
    }
    await go(page, "/admin#users", "body"); await page.waitForTimeout(900);
    await click(page, page.locator(".table-row, tbody tr").first()).then(() => snap("console-fiche-utilisateur")).catch(e => snap.fail("fiche utilisateur", e));
  }],
].filter(s => !ONLY_SCENES || ONLY_SCENES.includes(s[0]));

// Page volontairement défectueuse : chaque détecteur doit signaler son défaut.
async function selftest(browser) {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 700 }, hasTouch: true })).newPage();
  await page.setContent(`<body style="margin:0;font:14px sans-serif">
    <div style="width:520px;background:#eee">bloc plus large que l'écran</div>
    <div style="width:200px;height:40px;overflow:hidden"><button style="margin-left:180px;width:80px;height:30px">rogné</button></div>
    <aside style="position:fixed;top:0;left:0;height:100%;width:60px"><button style="position:absolute;top:760px;height:30px;width:50px">bas</button></aside>
    <button style="width:60px;white-space:nowrap;overflow:visible;margin-left:80px">Un libellé bien trop long</button>
    <div style="display:flex;margin-left:80px"><button style="width:90px;height:34px">un</button><button style="width:90px;height:34px;margin-left:-40px">deux</button></div>
    <button style="width:16px;height:16px;margin-left:80px;padding:0">x</button>
    <p style="width:40px;margin-left:80px">Velouté de tomates rôties au four</p>
    <div style="position:relative;margin-left:80px;height:40px"><button style="width:120px;height:36px">recouvert</button><div style="position:absolute;inset:0;background:#fff">cache</div></div>
    <div style="position:fixed;inset:0 0 auto auto;width:200px;height:300px"><div style="height:900px;background:#fee">fenêtre trop haute</div></div>
  </body>`);
  await page.evaluate(() => { window.__touch = true; });
  const kinds = [...new Set((await page.evaluate(detect)).map(f => f.k))];
  const expected = ["chevauchement", "cible-petite", "fenetre-coupee", "hors-ecran", "inaccessible", "page-defile-horizontalement", "recouvert", "rogne", "texte-deborde", "texte-ecrase"];
  const missing = expected.filter(k => !kinds.includes(k));
  console.log(missing.length ? "DÉTECTEURS MUETS : " + missing.join(", ") : `détecteurs vérifiés : ${expected.length}/${expected.length}`);
  return missing.length ? 1 : 0;
}

(async () => {
  const browser = await chromium.launch(LAUNCH);
  if (SELFTEST) { const code = await selftest(browser); await browser.close(); process.exit(code); }
  if (SHOTS) fs.mkdirSync(`${OUT}/captures`, { recursive: true });
  const found = {}, fails = [], snaps = new Set(), errors = new Set();
  const shot = (page, name) => SHOTS ? page.screenshot({ path: `${OUT}/captures/${name.replace(/[^a-zA-Z0-9_-]+/g, "_")}.png` }).catch(() => {}) : null;
  const save = () => fs.writeFileSync(`${OUT}/rapport.json`, JSON.stringify({ found: Object.values(found), fails, snaps: [...snaps], errors: [...errors] }, null, 1));
  for (const [vp, w, h, touch] of VIEWPORTS) {
    for (const [scene, role, run] of SCENES) {
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, isMobile: touch && w < 1000, hasTouch: touch, deviceScaleFactor: 1, locale: "fr-BE", timezoneId: "Europe/Brussels" });
      await ctx.addInitScript(([t, touchFlag]) => {
        window.__touch = touchFlag;
        try { if (t) { localStorage.setItem("access", t.access); localStorage.setItem("refresh", t.refresh); localStorage.setItem("user", JSON.stringify(t.user)); } } catch {}
      }, [role ? TOK[role] : null, touch]);
      const page = await ctx.newPage();
      await page.clock.install({ time: new Date(new Date().toISOString().slice(0, 10) + "T11:00:00Z") });   // midi : le restaurant est ouvert, des créneaux existent
      page.on("pageerror", e => errors.add(`${scene}: ${e.message.slice(0, 140)}`));
      const snap = async (label) => {
        snaps.add(label);
        let issues = await page.evaluate(detect).catch(e => [{ k: "erreur-audit", el: "", t: "", d: e.message.slice(0, 100) }]);
        await shot(page, `${label}__${vp}`);
        // même contrôle une fois la page défilée jusqu'en bas (menus fixes, barres collantes, pied de page)
        const scrolled = await page.evaluate(() => { const y0 = window.scrollY; window.scrollTo(0, document.documentElement.scrollHeight); return window.scrollY > y0 + 40; }).catch(() => false);
        if (scrolled) {
          await page.waitForTimeout(250); issues = issues.concat(await page.evaluate(detect).catch(() => []));
          await shot(page, `${label}__${vp}__bas`);
          await page.evaluate(() => window.scrollTo(0, 0)); await page.waitForTimeout(120);
        }
        for (const i of issues) { const key = `${i.k} | ${label} | ${i.el} | ${i.t}`; (found[key] = found[key] || { ...i, scene: label, vps: [] }).vps.push(vp); found[key].d = i.d; }
      };
      snap.fail = (what, e) => fails.push(`${vp} ${scene}: ${what} — ${String(e.message).split("\n")[0].slice(0, 110)}`);
      try { await run(page, snap); } catch (e) { fails.push(`${vp} ${scene}: ${String(e.message).split("\n")[0].slice(0, 160)}`); }
      await ctx.close();
    }
    save(); process.stderr.write(`${vp} terminé\n`);
  }
  await browser.close(); save();
  // Résumé : une ligne par élément, avec les écrans et les tailles concernés
  const groups = {};
  for (const f of Object.values(found)) { const k = `${f.k} | ${f.el.replace(/\.active/g, "")} | ${f.t}`; (groups[k] = groups[k] || { d: f.d, scenes: new Set(), vps: new Set() }); groups[k].scenes.add(f.scene); f.vps.forEach(v => groups[k].vps.add(v)); }
  console.log(`${snaps.size} écrans × ${VIEWPORTS.length} tailles — ${Object.keys(groups).length} anomalie(s)`);
  for (const [k, g] of Object.entries(groups).sort()) console.log(`  ${k} | ${g.d} | ${g.scenes.size} écran(s) : ${[...g.scenes].slice(0, 3).join(", ")} | ${[...g.vps].join(", ")}`);
  if (fails.length) console.log("étapes non atteintes :\n  " + fails.join("\n  "));
  if (errors.size) console.log("erreurs JavaScript :\n  " + [...errors].join("\n  "));
  process.exit(Object.keys(groups).length || fails.length || errors.size ? 1 : 0);
})().catch(e => { console.error("ERREUR", e.message.split("\n").slice(0, 3).join(" | ")); process.exit(2); });
