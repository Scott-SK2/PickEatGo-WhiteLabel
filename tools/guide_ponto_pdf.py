"""
Guide PDF : connexion bancaire Ponto — mise en service chez les clients (édition Marque Blanche).

Produit docs/guides/guide-connexion-bancaire-ponto.pdf. À régénérer quand docs/15-connexion-bancaire.md change :
    python tools/guide_ponto_pdf.py docs/guides/guide-connexion-bancaire-ponto.pdf
Nécessite reportlab et les polices DejaVu (paquet fonts-dejavu-core sous Debian / Ubuntu).
"""
import sys

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle

OUT = sys.argv[1]
F = "/usr/share/fonts/truetype/dejavu/"
for name, file in (("Sans", "DejaVuSans.ttf"), ("Sans-Bold", "DejaVuSans-Bold.ttf"), ("Sans-Italic", "DejaVuSans.ttf"), ("Mono", "DejaVuSansMono.ttf")):
    pdfmetrics.registerFont(TTFont(name, F + file))
pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans-Italic", boldItalic="Sans-Bold")

ORANGE, DARK, TEXT, SOFT, LINE = colors.HexColor("#E8551A"), colors.HexColor("#0F172A"), colors.HexColor("#1E293B"), colors.HexColor("#64748B"), colors.HexColor("#E2E8F0")
W, H = A4
MARGIN = 18 * mm
CONTENT = W - 2 * MARGIN

body = ParagraphStyle("body", fontName="Sans", fontSize=9.6, leading=14.2, textColor=TEXT, alignment=TA_LEFT, spaceAfter=5)
small = ParagraphStyle("small", parent=body, fontSize=8.6, leading=12.4, textColor=SOFT)
h1 = ParagraphStyle("h1", fontName="Sans-Bold", fontSize=16, leading=20, textColor=DARK, spaceBefore=4, spaceAfter=3)
h1sub = ParagraphStyle("h1sub", parent=body, fontSize=9.6, textColor=SOFT, spaceAfter=9)
h2 = ParagraphStyle("h2", fontName="Sans-Bold", fontSize=11.4, leading=15, textColor=DARK, spaceBefore=9, spaceAfter=4)
cell = ParagraphStyle("cell", parent=body, fontSize=8.8, leading=12.4, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="Sans-Bold")
mono = ParagraphStyle("mono", parent=cell, fontName="Mono", fontSize=8.2)
step = ParagraphStyle("step", parent=body, leftIndent=0, spaceAfter=0)
title = ParagraphStyle("title", fontName="Sans-Bold", fontSize=25, leading=30, textColor=colors.white)
subtitle = ParagraphStyle("subtitle", fontName="Sans", fontSize=11.5, leading=16, textColor=colors.HexColor("#CBD5E1"))


def P(text, style=body):
    for before, after in (("« ", "«\u00a0"), (" »", "\u00a0»"), (" :", "\u00a0:"), (" ;", "\u00a0;"), (" ?", "\u00a0?")):     # espaces insécables à la française
        text = text.replace(before, after)
    return Paragraph(text, style)


def code(text):
    return f'<font name="Mono" size="8.4" color="#0F172A">{text}</font>'


def steps(items, start=1, box=False):
    """Liste numérotée (ou cases à cocher) : pastille à gauche, texte à droite."""
    rows = []
    for i, item in enumerate(items, start):
        mark = "☐" if box else str(i)
        badge = Paragraph(f'<font name="Sans-Bold" size="{13 if box else 9}" color="{"#E8551A" if box else "#FFFFFF"}">{mark}</font>',
                          ParagraphStyle("b", alignment=1, leading=13))
        content = item if isinstance(item, list) else [P(item, step)]
        rows.append([badge, content])
    t = Table(rows, colWidths=[9 * mm, CONTENT - 9 * mm])
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
             ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5), ("LEFTPADDING", (1, 0), (1, -1), 7)]
    if not box:
        for r in range(len(rows)):
            style.append(("BACKGROUND", (0, r), (0, r), DARK))
        style += [("ROUNDEDCORNERS", [4, 4, 4, 4])]
    t.setStyle(TableStyle(style))
    if box:
        return t
    # pastilles : une table par ligne pour des coins arrondis propres
    out = []
    for badge, content in rows:
        b = Table([[badge]], colWidths=[6.2 * mm], rowHeights=[6.2 * mm])
        b.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), DARK), ("ROUNDEDCORNERS", [3, 3, 3, 3]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        row = Table([[b, content]], colWidths=[9 * mm, CONTENT - 9 * mm])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (1, 0), (1, -1), 5)]))
        out.append(row)
    return out


def grid(header, rows, widths, mono_cols=()):
    data = [[P(h, cellb) for h in header]]
    for r in rows:
        data.append([P(c, mono if i in mono_cols else cell) for i, c in enumerate(r)])
    t = Table(data, colWidths=[w * CONTENT for w in widths], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def note(text, tone="info"):
    bg, border, fg = {"info": ("#EFF6FF", "#BFDBFE", "#1E3A8A"), "warn": ("#FFFBEB", "#FDE68A", "#92400E"), "danger": ("#FEF2F2", "#FECACA", "#991B1B"),
                      "ok": ("#F0FDF4", "#BBF7D0", "#166534")}[tone]
    t = Table([[P(text, ParagraphStyle("n", parent=body, fontSize=9.2, leading=13.4, textColor=colors.HexColor(fg), spaceAfter=0))]], colWidths=[CONTENT])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)), ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor(border)), ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                           ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    return t


def section(number, heading, sub):
    return [P(f'<font color="#E8551A">{number}</font>&nbsp;&nbsp;{heading}', h1), P(sub, h1sub)]


def first_page(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(DARK)
    canvas.rect(0, H - 78 * mm, W, 78 * mm, stroke=0, fill=1)
    canvas.setFillColor(ORANGE)
    canvas.rect(MARGIN, H - 23 * mm, 14 * mm, 1.6 * mm, stroke=0, fill=1)
    canvas.setFillColor(colors.HexColor("#94A3B8"))
    canvas.setFont("Sans-Bold", 8.5)
    canvas.drawString(MARGIN, H - 19 * mm, "PICKEATGO · ÉDITION MARQUE BLANCHE · GUIDE ÉDITEUR")
    for i, par in enumerate((Paragraph("Connexion bancaire Ponto", title), Paragraph("Mise en service chez vos clients", title),
                             Paragraph("De l'accord d'Isabel à la première banque reliée : ce qu'il faut faire, dans l'ordre.", subtitle))):
        w, h = par.wrap(CONTENT, 40 * mm)
        par.drawOn(canvas, MARGIN, H - (32, 43, 62)[i] * mm - (h if i == 2 else 0) + (8 * mm if i == 2 else 0))
    footer(canvas, doc)
    canvas.restoreState()


def footer(canvas, doc):
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN, 13 * mm, W - MARGIN, 13 * mm)
    canvas.setFillColor(SOFT)
    canvas.setFont("Sans", 7.8)
    canvas.drawString(MARGIN, 9 * mm, "Connexion bancaire Ponto · guide de mise en service · version du 13 décembre 2026")
    canvas.drawRightString(W - MARGIN, 9 * mm, f"{doc.page}")


def later_pages(canvas, doc):
    canvas.saveState()
    footer(canvas, doc)
    canvas.restoreState()


doc = BaseDocTemplate(OUT, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=16 * mm, bottomMargin=19 * mm,
                      title="Connexion bancaire Ponto : mise en service chez vos clients", author="PickEatGo Marque Blanche", lang="fr-BE")
doc.addPageTemplates([
    PageTemplate(id="first", frames=[Frame(MARGIN, 19 * mm, CONTENT, H - 78 * mm - 19 * mm - 7 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=first_page, autoNextPageTemplate="later"),
    PageTemplate(id="later", frames=[Frame(MARGIN, 19 * mm, CONTENT, H - 16 * mm - 19 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=later_pages),
])

S = []

# ── Page 1 : vue d'ensemble ───────────────────────────────────────────────────
S += [P("En bref", h2),
      P("Vos clients restaurateurs peuvent relier le compte bancaire de leur établissement à leur tableau de bord : soldes, entrées et sorties, "
        "relevé PDF pour le comptable. La connexion passe par <b>Ponto</b>, un service d'<b>Isabel</b>. Elle est en <b>lecture seule</b> : "
        "l'application ne peut faire aucun paiement, et vous, éditeur, ne voyez jamais les comptes de vos clients."),
      P("La mise en service se fait en trois temps :"),
      grid(["Étape", "Qui", "Quand", "Durée"], [
          ["<b>1.</b> Obtenir l'accès réel chez Isabel", "Vous", "Une seule fois", "Quelques jours (délai d'Isabel)"],
          ["<b>2.</b> Installer chez un client", "Vous", "Pour chaque client", "Un quart d'heure"],
          ["<b>3.</b> Relier la banque", "Le restaurateur", "Une fois, puis un accord à renouveler de temps en temps", "Cinq à dix minutes"],
      ], [0.34, 0.18, 0.27, 0.21]),
      Spacer(1, 9),
      P("Où en est-on", h2),
      grid(["Élément", "État"], [
          ["Code de l'application", "En ligne. Vérifié par 34 tests automatiques et un parcours complet dans un navigateur."],
          ["Bac à sable de Ponto (comptes fictifs)", "Essai réussi par vous sur l'instance de démonstration."],
          ["Réel (vraie banque, vrai compte)", "<b>Jamais essayé.</b> Il faut d'abord l'accord d'Isabel (étape 1). Prévoyez un premier client pilote."],
          ["Signature des requêtes", "Écrite et vérifiée en local, jamais essayée face à Isabel. À activer seulement s'ils la demandent."],
      ], [0.36, 0.64]),
      Spacer(1, 9),
      note("<b>Règle d'or : aucun secret par e-mail, messagerie ou conversation.</b> Le client_secret, les certificats, les clés privées et "
           "les phrases secrètes vont directement du portail d'Isabel vers Render. Conservez-en une copie dans un gestionnaire de mots de passe, nulle part ailleurs.", "danger"),
      Spacer(1, 7),
      note("L'instance de démonstration reste sur le bac à sable : elle vous sert à montrer la fonction à un prospect sans vraie banque.", "info"),
      PageBreak()]

# ── Étape 1 ───────────────────────────────────────────────────────────────────
S += section("1", "Obtenir l'accès réel chez Isabel", "À faire une seule fois. Une seule application réelle sert à tous vos clients.")
S += steps([
    [P("<b>Demander l'accès.</b> Dans le portail développeur d'Isabel (documentation.isabel.eu, bouton « Sign In »), créez une <b>équipe</b> (« team ») "
       "contenant une <b>application réelle</b> (« live »), puis demandez l'accès au produit Ponto Connect. Isabel vous contacte pour la procédure d'activation.", step)],
    [P("<b>Régler trois points avec Isabel</b> pendant cette activation :", step),
     P("• <b>L'usage</b> : lecture des comptes uniquement, aucun paiement.<br/>"
       "• <b>Qui paie</b> : Ponto est facturé par compte bancaire relié et par mois. Soit vous payez pour vos clients, soit Isabel facture chaque restaurateur. "
       "Les tarifs ne sont pas publics : demandez-les.<br/>"
       "• <b>La signature des requêtes</b> : posez la question « est-elle obligatoire pour la seule lecture des comptes ? ». "
       "Leur documentation n'est pas claire sur ce point. L'application sait signer si c'est demandé.", step)],
    [P("<b>Générer le certificat réel.</b> Différence avec le bac à sable : la clé privée se crée sur votre ordinateur. Le portail vous donne les commandes à "
       "copier ; vous lui déposez la demande de certificat (fichier CSR) et il vous rend le certificat. Vous obtenez deux fichiers, le certificat et la clé "
       "privée, plus la phrase secrète que vous avez choisie.", step)],
    [P("<b>Seulement si Isabel exige la signature</b> : générez de la même façon un <b>certificat de signature</b> et notez son identifiant, affiché dans le portail.", step)],
    [P("<b>Relever les identifiants</b> de l'application réelle, dans l'onglet sécurité de Ponto Connect : " + code("client_id") + " et " + code("client_secret") + ".", step)],
    [P("<b>Prévoir un second accès.</b> Donnez accès à l'équipe du portail à une deuxième personne de confiance et rangez vos codes de récupération. "
       "Sans accès au portail, vous ne pouvez plus renouveler le certificat.", step)],
])
S += [Spacer(1, 8),
      note("<b>À noter dans votre agenda : le certificat est valable un an.</b> Isabel prévient par e-mail 61, 30, 7 et 1 jours avant l'échéance. "
           "Un certificat expiré coupe la banque chez <b>tous</b> vos clients en même temps. Il faut alors en générer un nouveau et remplacer le fichier dans Render, client par client.", "warn"),
      Spacer(1, 10),
      P("Ce que vous devez avoir en main à la fin de l'étape 1", h2),
      grid(["Élément", "Sert à", "Où il ira"], [
          ["client_id et client_secret", "Identifier votre application", "Variables Render de chaque client"],
          ["Certificat réel (fichier .pem)", "Prouver à Isabel que c'est bien votre serveur", "Secret File " + code("certificate.pem")],
          ["Clé privée du certificat (fichier .pem)", "Idem, partie secrète", "Secret File " + code("private_key.pem")],
          ["Phrase secrète de la clé", "Déverrouiller la clé privée", "Variable " + code("PONTO_KEY_PASSPHRASE")],
          ["<i>Si signature :</i> identifiant du certificat de signature, sa clé privée, sa phrase secrète", "Signer chaque requête", "Variables et Secret File de signature"],
      ], [0.38, 0.30, 0.32]),
      PageBreak()]

# ── Étape 2 ───────────────────────────────────────────────────────────────────
S += section("2", "Installer chez un client", "À refaire pour chaque instance. Tout se passe dans le portail d'Isabel et dans Render : rien à toucher dans le code.")
S += steps([
    [P("<b>Déclarer l'adresse de retour du client</b> dans le portail d'Isabel : application réelle, produit Ponto Connect, onglet sécurité, « redirect URIs ».", step),
     P("Adresse à saisir : " + code("https://&lt;domaine du client&gt;/dashboard/banque") + "<br/>"
       "La valeur exacte est affichée dans la console du client, page « Fiche de l'instance », sous la ligne « Banque (Ponto) ». Copiez-la telle quelle.", step)],
    [P("<b>Déposer les fichiers</b> dans Render, service web du client : Environment, section <b>Secret Files</b>. Nom à gauche, contenu du fichier à droite "
       "(ouvrez le fichier avec le Bloc-notes, copiez tout, de la ligne BEGIN à la ligne END incluses).", step),
     Spacer(1, 3),
     grid(["Nom du fichier (à gauche)", "Contenu (à droite)"], [
         ["certificate.pem", "Le certificat réel"],
         ["private_key.pem", "Sa clé privée"],
         ["signature_private_key.pem", "Si signature : la clé privée du certificat de signature"],
     ], [0.40, 0.52], mono_cols=(0,))],
    [P("<b>Ajouter les variables</b> dans la section <b>Environment Variables</b> du même service :", step),
     Spacer(1, 3),
     grid(["Variable", "Valeur"], [
         ["PONTO_CLIENT_ID", "Le client_id de l'application réelle"],
         ["PONTO_CLIENT_SECRET", "Le client_secret de l'application réelle"],
         ["PONTO_CERT_PATH", code("/etc/secrets/certificate.pem")],
         ["PONTO_KEY_PATH", code("/etc/secrets/private_key.pem")],
         ["PONTO_KEY_PASSPHRASE", "La phrase secrète de la clé privée"],
         ["PONTO_ENV", code("live") + " (attention : pas " + code("sandbox") + ")"],
         ["BANK_TOKEN_KEY", "Une longue suite de caractères au hasard, <b>différente pour chaque client</b>. Ne plus jamais la changer ensuite."],
         ["PONTO_SIGNATURE_CERT_ID", "Si signature : l'identifiant du certificat de signature"],
         ["PONTO_SIGNATURE_KEY_PATH", "Si signature : " + code("/etc/secrets/signature_private_key.pem")],
         ["PONTO_SIGNATURE_KEY_PASSPHRASE", "Si signature : la phrase secrète de cette clé"],
     ], [0.40, 0.52], mono_cols=(0,)),
     Spacer(1, 3),
     P("Enregistrez avec « Save, rebuild, and deploy » et attendez que le déploiement soit marqué « Live ».", step)],
    [P("<b>Brancher l'import quotidien.</b> Dans la tâche planifiée quotidienne du client (Cron Job), ajoutez à la fin de la commande :", step),
     P(code("; python manage.py bank_sync"), step),
     P("Donnez à cette tâche les mêmes variables " + code("PONTO_…") + ", " + code("BANK_TOKEN_KEY") + " et les mêmes Secret Files qu'au service web. "
       "Elle importe les mouvements chaque jour, garde la connexion vivante et envoie les rappels par e-mail au restaurateur.", step)],
    [P("<b>Vérifier.</b> Console du client, « Fiche de l'instance » : la ligne « Banque (Ponto) » doit être <b>verte</b> et indiquer « réel · 0 connexion(s) » "
       "(suivi de « requêtes signées » si la signature est réglée). Si elle est rouge, le texte en dessous dit exactement ce qui manque.", step)],
    [P("<b>Prévenir le restaurateur.</b> L'onglet « Banque » est apparu chez lui, dans Ventes. Remettez-lui la fiche de la page suivante.", step)],
])
S += [Spacer(1, 7),
      note("<b>Si la ligne reste rouge avec « fichier introuvable »</b> : le nom du Secret File et la fin du chemin dans la variable ne sont pas identiques. "
           "La fiche affiche en rouge le chemin cherché et les fichiers réellement présents : alignez les deux.", "info"),
      Spacer(1, 14),
      P("Check-list à cocher pour chaque client", h2),
      P("Client : ______________________________&nbsp;&nbsp;&nbsp;&nbsp;Domaine : ______________________________&nbsp;&nbsp;&nbsp;&nbsp;Date : ______________", small),
      Spacer(1, 4),
      steps([
          "Adresse de retour du client ajoutée dans le portail d'Isabel (application réelle).",
          "Secret Files déposés sur le service web : " + code("certificate.pem") + " et " + code("private_key.pem") + ".",
          "Variables " + code("PONTO_…") + " saisies, avec " + code("PONTO_ENV=live") + ".",
          code("BANK_TOKEN_KEY") + " propre à ce client, notée dans votre gestionnaire de mots de passe.",
          "Si signature : Secret File et trois variables de signature.",
          "Tâche quotidienne complétée par " + code("; python manage.py bank_sync") + ", avec les mêmes variables et fichiers.",
          "Fiche de l'instance : ligne « Banque (Ponto) » verte, « réel · 0 connexion(s) ».",
          "Fiche restaurateur remise au client ; rendez-vous pris pour faire la connexion avec lui la première fois.",
          "Après sa connexion : la fiche de l'instance indique « 1 connexion(s) ».",
          "Clause « données bancaires » présente dans son contrat de licence.",
      ], box=True),
      PageBreak()]

# ── Étape 3 : fiche restaurateur ──────────────────────────────────────────────
S += section("3", "Fiche à remettre au restaurateur", "Cette page peut être imprimée ou envoyée telle quelle à votre client.")
S += [P("Relier votre compte bancaire à votre tableau de bord", h2),
      P("Vous retrouvez vos entrées et sorties d'argent à côté de vos ventes, et vous exportez un relevé PDF pour votre comptable. "
        "La connexion passe par <b>Ponto</b>, un service de la société belge <b>Isabel</b>."),
      note("<b>Ce qu'il faut savoir avant de commencer.</b> L'accès est en <b>lecture seule</b> : aucun paiement n'est possible depuis l'application. "
           "Vos codes bancaires ne passent jamais par l'application : vous donnez votre accord directement chez votre banque. "
           "Vous pouvez tout déconnecter à tout moment, et vos données bancaires sont alors effacées de l'application.", "ok"),
      Spacer(1, 6),
      P("Il vous faut : votre accès habituel à votre banque en ligne (lecteur de carte, itsme ou application de la banque) et cinq à dix minutes.")]
S += steps([
    "Connectez-vous à votre tableau de bord avec le <b>compte titulaire</b> (pas en mode caissier).",
    "Ouvrez <b>Ventes</b>, puis l'onglet <b>Banque</b>, et touchez <b>« Connecter ma banque »</b>. Vous arrivez sur le site de Ponto.",
    "Chez Ponto : créez votre compte Ponto (ou connectez-vous si vous en avez déjà un) et renseignez votre établissement.",
    "Toujours chez Ponto : ajoutez votre compte bancaire professionnel. Ponto vous envoie chez votre banque, où vous donnez votre accord comme pour une opération habituelle.",
    "Acceptez de partager ce compte avec l'application. Vous revenez automatiquement à votre tableau de bord : vos soldes et vos mouvements s'affichent.",
])
S += [Spacer(1, 8),
      P("Au quotidien", h2),
      grid(["Vous voyez", "Ce que cela veut dire", "Ce que vous faites"], [
          ["Le bouton « Actualiser »", "Demande une relecture de votre banque. Un mouvement tout récent peut mettre une minute à apparaître.", "Touchez-le, puis de nouveau une minute plus tard si besoin."],
          ["Le bouton « PDF »", "Relevé de la période affichée, avec les totaux.", "Envoyez-le à votre comptable."],
          ["« Votre banque redemandera votre accord le… »", "Les banques redemandent périodiquement l'accord de leurs clients. C'est normal.", "Touchez « Renouveler l'accord ». Un e-mail vous le rappelle 7 jours avant."],
          ["« La connexion à votre banque doit être refaite »", "L'autorisation a expiré ou a été retirée. Vos mouvements déjà importés restent affichés.", "Touchez « Reconnecter ma banque »."],
          ["« Déconnecter ma banque »", "Coupe l'accès et efface vos données bancaires de l'application.", "À utiliser si vous ne voulez plus du service."],
      ], [0.31, 0.39, 0.30]),
      Spacer(1, 6),
      P("Seul le titulaire du restaurant voit l'onglet Banque : ni votre équipe en mode caissier, ni l'éditeur de l'application n'y ont accès.", small),
      PageBreak()]

# ── Suivi ─────────────────────────────────────────────────────────────────────
S += section("4", "Suivi et incidents", "Ce qui peut arriver après l'installation, et la réponse à chaque cas.")
S += [grid(["Situation", "Cause probable", "Que faire"], [
          ["Un restaurateur voit « Reconnecter ma banque »", "Autorisation expirée, ou retirée dans son espace Ponto.", "Il clique et redonne son accord. Rien n'est perdu."],
          ["« Ponto ne répond pas » chez un seul client", "Indisponibilité passagère, ou réglage modifié sur son instance.", "Réessayer plus tard. Vérifier que sa fiche d'instance est verte."],
          ["« Ponto ne répond pas » chez tous les clients", "Certificat expiré ou révoqué.", "Générer un nouveau certificat dans le portail et remplacer le Secret File de chaque instance."],
          ["Erreur au moment de « Connecter ma banque »", "Adresse de retour non déclarée, ou " + code("PONTO_ENV") + " resté sur sandbox avec des identifiants réels.", "Comparer l'adresse de la fiche d'instance avec celle du portail ; vérifier " + code("PONTO_ENV=live") + "."],
          ["Tous les restaurateurs d'une instance doivent reconnecter", code("BANK_TOKEN_KEY") + " a été modifiée (ou " + code("SECRET_KEY") + " s'il n'y avait pas de BANK_TOKEN_KEY).", "Ne jamais changer cette clé. Si c'est fait, chacun reconnecte sa banque."],
          ["Un client arrête son contrat", "", "Avant de fermer son instance, lui faire cliquer « Déconnecter ma banque » : cela supprime le lien chez Ponto et arrête sa facturation."],
          ["Les mouvements du jour manquent", "Ponto relit les banques plusieurs fois par jour, pas en continu.", "« Actualiser », puis de nouveau une minute plus tard."],
      ], [0.28, 0.34, 0.38]),
      Spacer(1, 10)]
S += section("5", "Points encore ouverts", "À garder en tête avant de proposer la fonction à un client payant.")
S += [grid(["Point", "Ce qu'il faut faire"], [
          ["<b>Aucun essai en réel</b>", "Faites le premier branchement réel avec un client pilote, ou avec votre propre compte professionnel, avant de le vendre. Une erreur à ce stade est possible et se corrige."],
          ["<b>Tarif de Ponto</b>", "Demandez-le à Isabel et décidez qui paie avant de fixer votre prix. Le coût dépend du nombre de comptes bancaires reliés."],
          ["<b>Signature des requêtes</b>", "Attendez la réponse d'Isabel. Si elle est exigée, ajoutez les trois réglages de signature de l'étape 2 et prévenez votre développeur du premier essai."],
          ["<b>Banques prises en charge</b>", "Vérifiez auprès de Ponto que la banque de votre client est couverte avant de lui promettre la fonction."],
          ["<b>Contrat de licence</b>", "L'application conserve des données bancaires de l'établissement pour le compte du restaurateur (soldes, mouvements, noms des contreparties). Ajoutez une clause et faites-la relire par un juriste."],
          ["<b>Échéance du certificat</b>", "Un an. Notez la date dès la génération."],
      ], [0.28, 0.72]),
      Spacer(1, 10),
      P("Référence technique complète : fichier <font name=\"Mono\" size=\"8.4\">docs/15-connexion-bancaire.md</font> du dépôt. "
        "Documentation officielle d'Isabel : documentation.isabel.eu/ponto-connect/2/", small)]

doc.build(S)
print("écrit :", OUT)
