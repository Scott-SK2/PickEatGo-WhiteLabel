"""
banking/statement.py — relevé des mouvements bancaires sur une période (JSON et PDF).

Le relevé reprend ce que Ponto a transmis : il aide à préparer la comptabilité, il ne remplace pas l'extrait
officiel de la banque (mention portée sur le PDF).
"""
from decimal import Decimal
from io import BytesIO

from django.db.models import Q, Sum

from .models import BankTransaction

ZERO = Decimal("0.00")
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def period_label(d_from, d_to):
    """« novembre 2026 » pour un mois entier, sinon « du 03/11/2026 au 17/11/2026 »."""
    import calendar
    whole_month = (d_from.day == 1 and (d_from.year, d_from.month) == (d_to.year, d_to.month)
                   and d_to.day == calendar.monthrange(d_to.year, d_to.month)[1])
    if whole_month:
        return f"{MONTHS[d_from.month - 1]} {d_from.year}"
    return f"du {d_from.strftime('%d/%m/%Y')} au {d_to.strftime('%d/%m/%Y')}"


def filter_transactions(accounts, d_from=None, d_to=None, query="", direction=""):
    """Mouvements des comptes donnés ; la date retenue est la date d'exécution, à défaut la date de valeur."""
    qs = BankTransaction.objects.filter(account__in=accounts).select_related("account")
    if d_from:
        qs = qs.filter(Q(execution_date__gte=d_from) | Q(execution_date__isnull=True, value_date__gte=d_from))
    if d_to:
        qs = qs.filter(Q(execution_date__lte=d_to) | Q(execution_date__isnull=True, value_date__lte=d_to))
    if query:
        qs = qs.filter(Q(description__icontains=query) | Q(counterpart_name__icontains=query) | Q(remittance_information__icontains=query)
                       | Q(counterpart_reference__icontains=query))
    if direction == "in":
        qs = qs.filter(amount__gt=0)
    elif direction == "out":
        qs = qs.filter(amount__lt=0)
    return qs


def totals(qs):
    money_in = qs.filter(amount__gt=0).aggregate(s=Sum("amount"))["s"] or ZERO
    money_out = qs.filter(amount__lt=0).aggregate(s=Sum("amount"))["s"] or ZERO
    return {"in": money_in, "out": money_out, "net": money_in + money_out, "count": qs.count()}


def transaction_label(tx):
    """Libellé lisible : contrepartie, communication, puis description de la banque."""
    parts = [p for p in (tx.counterpart_name, tx.remittance_information, tx.description) if p]
    seen, out = set(), []
    for p in parts:
        key = p.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(p.strip())
    return " — ".join(out) or tx.additional_information or "Mouvement"


def build(restaurant, accounts, d_from, d_to):
    qs = filter_transactions(accounts, d_from, d_to).order_by("execution_date", "value_date", "imported_at")
    return {
        "restaurant": restaurant.name, "label": period_label(d_from, d_to), "from": d_from, "to": d_to,
        "accounts": list(accounts), "transactions": list(qs), "totals": totals(qs),
    }


def _money(value, currency="EUR"):
    sign = "-" if value < 0 else ""
    whole, cents = f"{abs(value):.2f}".split(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:]); whole = whole[:-3]
    return f"{sign}{' '.join(groups)},{cents} {'€' if currency == 'EUR' else currency}"


def _txt(value):
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_pdf(report, brand=None):
    """Relevé au format PDF (A4 portrait) → bytes."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    brand = brand or {}
    ink, soft, rule, tint = colors.HexColor("#1E293B"), colors.HexColor("#64748B"), colors.HexColor("#CBD5E1"), colors.HexColor("#F1F5F9")
    green, red = colors.HexColor("#15803D"), colors.HexColor("#B91C1C")
    h1 = ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=ink)
    h2 = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=11.5, leading=15, textColor=ink, spaceBefore=12, spaceAfter=5)
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12.5, textColor=ink)
    cell = ParagraphStyle("cell", fontName="Helvetica", fontSize=8, leading=10.5, textColor=ink)
    small = ParagraphStyle("small", fontName="Helvetica", fontSize=7.8, leading=10.5, textColor=soft)

    tot = report["totals"]
    story = [Paragraph(f"Mouvements bancaires — {_txt(report['label'])}", h1), Spacer(1, 3),
             Paragraph(_txt(brand.get("legal_name") or report["restaurant"]), body)]
    for account in report["accounts"]:
        line = " · ".join(x for x in (account.institution_name, account.description or account.product, account.reference) if x)
        story.append(Paragraph(_txt(line), small))
    story.append(Spacer(1, 8))

    summary = Table([["Entrées", "Sorties", "Solde de la période", "Mouvements"],
                     [_money(tot["in"]), _money(tot["out"]), _money(tot["net"]), str(tot["count"])]], colWidths=[45 * mm] * 4)
    summary.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8), ("TEXTCOLOR", (0, 0), (-1, 0), soft),
        ("FONT", (0, 1), (-1, 1), "Helvetica-Bold", 11), ("TEXTCOLOR", (0, 1), (0, 1), green), ("TEXTCOLOR", (1, 1), (1, 1), red),
        ("TEXTCOLOR", (2, 1), (-1, 1), ink), ("BACKGROUND", (0, 0), (-1, -1), tint), ("BOX", (0, 0), (-1, -1), 0.4, rule),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story += [summary, Paragraph("Détail des mouvements", h2)]

    multi = len(report["accounts"]) > 1
    header = ["Date", "Libellé"] + (["Compte"] if multi else []) + ["Entrée", "Sortie"]
    rows = [header]
    for tx in report["transactions"]:
        d = tx.date
        row = [d.strftime("%d/%m/%Y") if d else "—", Paragraph(_txt(transaction_label(tx))[:260], cell)]
        if multi:
            row.append(Paragraph(_txt((tx.account.reference or tx.account.description)[-12:]), cell))
        row += [_money(tx.amount, tx.currency) if tx.amount > 0 else "", _money(tx.amount, tx.currency) if tx.amount < 0 else ""]
        rows.append(row)
    if len(rows) == 1:
        story.append(Paragraph("Aucun mouvement sur cette période.", body))
    else:
        rows.append(["", "Total"] + ([""] if multi else []) + [_money(tot["in"]), _money(tot["out"])])
        widths = [21 * mm, (79 if multi else 103) * mm] + ([24 * mm] if multi else []) + [28 * mm, 28 * mm]
        table = Table(rows, colWidths=widths, repeatRows=1)
        n = len(header)
        table.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8), ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
            ("TEXTCOLOR", (0, 0), (-1, 0), soft), ("TEXTCOLOR", (0, 1), (-1, -1), ink),
            ("TEXTCOLOR", (n - 2, 1), (n - 2, -1), green), ("TEXTCOLOR", (n - 1, 1), (n - 1, -1), red),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, ink), ("LINEBELOW", (0, 1), (-1, -2), 0.25, rule),
            ("ALIGN", (n - 2, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8.5), ("BACKGROUND", (0, -1), (-1, -1), tint), ("LINEABOVE", (0, -1), (-1, -1), 0.8, ink),
        ]))
        story.append(table)
    story += [Spacer(1, 10), Paragraph(
        "Document préparé à partir des mouvements transmis par Ponto (Isabel) pour les comptes autorisés par le titulaire. "
        "Il aide à préparer la comptabilité et ne remplace pas l'extrait de compte officiel de la banque.", small)]

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm,
                            title=f"Mouvements bancaires {report['label']}", author=str(brand.get("app_name") or report["restaurant"]))
    doc.build(story)
    return buf.getvalue()
