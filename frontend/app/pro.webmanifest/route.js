/**
 * /pro.webmanifest — application installable du restaurateur (tableau de bord, écran caissier).
 *
 * Distincte de l'application des clients (/manifest.webmanifest) : son propre identifiant, donc installable à
 * côté d'elle sur le même appareil ; elle s'ouvre directement sur le tableau de bord, porte le nom « Gestion »
 * et propose des raccourcis vers les commandes, la carte et les ventes. Reliée aux pages /dashboard par
 * app/dashboard/layout.jsx.
 */
import { fetchBranding, brandMetadata, proAppName, THEME_COLOR, BACKGROUND_COLOR } from "../../lib/brand";

export const revalidate = 60;

export async function GET() {
  const b = await fetchBranding();
  const meta = brandMetadata(b);
  const { name, shortName } = proAppName(b);
  const icon192 = meta.icons.icon192, icon512 = meta.icons.icon512;
  const maskable = b.single && b.brand.icon_maskable_url ? b.brand.icon_maskable_url : "/icons/icon-maskable-512.png";
  const shortcut = (label, hash) => ({ name: label, url: `/dashboard#${hash}`, icons: [{ src: icon192, sizes: "192x192" }] });
  const manifest = {
    id: "/dashboard",
    name,
    short_name: shortName,
    description: `Tableau de bord ${meta.applicationName} : commandes en direct, carte, stocks, ventes et écran caissier.`,
    start_url: "/dashboard",
    scope: "/",                      // la connexion (/login) et « Voir le site client » restent dans l'application
    display: "standalone",
    orientation: "any",
    background_color: BACKGROUND_COLOR,
    theme_color: THEME_COLOR,
    lang: "fr",
    icons: [
      { src: icon192, sizes: "192x192", type: "image/png" },
      { src: icon512, sizes: "512x512", type: "image/png" },
      { src: maskable, sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    shortcuts: [shortcut("Commandes", "orders"), shortcut("Carte", "menu"), shortcut("Ventes", "sales")],
  };
  return new Response(JSON.stringify(manifest), { headers: { "Content-Type": "application/manifest+json; charset=utf-8", "Cache-Control": "public, max-age=60" } });
}
