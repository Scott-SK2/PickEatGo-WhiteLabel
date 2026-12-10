// app/dashboard/layout.jsx — le tableau de bord est une application installable à part entière.
import { fetchBranding, brandMetadata, proAppName } from "../../lib/brand";

/**
 * Les pages /dashboard pointent vers /pro.webmanifest au lieu du manifest des clients : installée depuis ici,
 * l'application s'ouvre sur le tableau de bord et s'appelle « Gestion » (écran d'accueil, onglet).
 */
export async function generateMetadata() {
  const b = await fetchBranding();
  const meta = brandMetadata(b);
  const { name, shortName } = proAppName(b);
  return {
    title: name,
    description: `Tableau de bord ${meta.applicationName}`,
    manifest: "/pro.webmanifest",
    applicationName: name,
    appleWebApp: { capable: true, statusBarStyle: "default", title: shortName },
    robots: { index: false, follow: false },
  };
}

export default function DashboardLayout({ children }) {
  return children;
}
