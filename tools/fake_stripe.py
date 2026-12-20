"""
Faux Stripe pour les essais de bout en bout en local (port 9200) : comptes connectés, pages de paiement, abonnements.
La bibliothèque officielle `stripe` lui parle via STRIPE_API_BASE. Les pages /onboard, /pay et /portal remplacent celles
de Stripe : un lien « Payer » ou « Annuler », puis retour vers l'application. Les notifications sont signées comme Stripe.
"""
import hashlib
import hmac
import json
import re
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import os

HOST = "http://127.0.0.1:9200"
# Adresse qui reçoit les notifications : une instance en accès direct, ou le service de paiement central
WEBHOOK_URL = os.environ.get("FAKE_STRIPE_WEBHOOK_URL", "http://127.0.0.1:8000/api/v1/billing/webhook/")
WEBHOOK_SECRET = "whsec_local"
S = {"accounts": {}, "sessions": {}, "subs": {}, "refunds": [], "products": {}, "prices": {}, "n": 0, "log": []}


def nid(prefix):
    S["n"] += 1
    return f"{prefix}_{S['n']:04d}"


def form(raw):
    return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}


def meta(f, prefix="metadata"):
    return {m.group(1): v for k, v in f.items() if (m := re.fullmatch(re.escape(prefix) + r"\[(\w+)\]", k))}


def send_webhook(kind, obj, account=None):
    event = {"id": nid("evt"), "object": "event", "type": kind, "data": {"object": obj}}
    if account:
        event["account"] = account
    body = json.dumps(event)
    ts = int(time.time())
    sig = hmac.new(WEBHOOK_SECRET.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    req = urllib.request.Request(WEBHOOK_URL, data=body.encode(), headers={"Content-Type": "application/json", "Stripe-Signature": f"t={ts},v1={sig}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode()[:200]
    except Exception as e:
        return 0, str(e)[:200]


def page(title, links, note=""):
    items = "".join(f'<p><a id="{i}" href="{href}" style="display:inline-block;padding:14px 22px;border-radius:10px;background:{bg};color:#fff;font-weight:700;text-decoration:none">{label}</a></p>' for i, label, href, bg in links)
    return f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><body style="font-family:system-ui;max-width:420px;margin:60px auto;padding:0 20px;text-align:center"><p style="color:#635bff;font-weight:800">faux Stripe (essai local)</p><h1 style="font-size:22px">{title}</h1><p style="color:#555">{note}</p>{items}</body>'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, status, body=None, headers=None, html=None):
        raw = html.encode() if html is not None else (json.dumps(body).encode() if body is not None else b"")
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if raw:
            self.send_header("Content-Type", "text/html; charset=utf-8" if html is not None else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def err(self, status, message, code=""):
        self.out(status, {"error": {"type": "invalid_request_error", "message": message, "code": code}})

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n).decode() if n else ""

    def authed(self):
        if (self.headers.get("Authorization") or "").startswith("Bearer sk_test_"):
            return True
        self.err(401, "Invalid API Key provided")
        return False

    # ── pages qui remplacent celles de Stripe ──
    def hosted(self, u, q):
        if u.path == "/control":
            if "reset" in q:
                S.update(accounts={}, sessions={}, subs={}, refunds=[], products={}, prices={}, log=[])
            return self.out(200, {"accounts": S["accounts"], "refunds": S["refunds"], "subs": S["subs"], "products": S["products"],
                                  "sessions": {k: {x: v[x] for x in ("status", "payment_status", "mode", "_account", "amount_total")} for k, v in S["sessions"].items()}, "log": S["log"][-12:]})
        if u.path == "/onboard":
            acc = S["accounts"][q["account"][0]]
            if "do" not in q:
                return self.out(200, html=page("Inscription du restaurant", [("finish", "Terminer l'inscription", f"/onboard?{urlencode({'account': acc['id'], 'return': q['return'][0], 'do': 'finish'})}", "#635bff"),
                                                                             ("later", "Plus tard", q["return"][0], "#888")], "Identité, IBAN… (simulé)"))
            acc.update(charges_enabled=True, payouts_enabled=True, details_submitted=True, requirements={"currently_due": [], "past_due": [], "disabled_reason": None})
            return self.out(302, headers={"Location": q["return"][0]})
        m = re.fullmatch(r"/pay/(cs_test_\d+)", u.path)
        if m:
            s = S["sessions"][m.group(1)]
            do = q.get("do", [""])[0]
            if not do:
                links = [("pay", f"Payer {s['amount_total'] / 100:.2f} €", f"{u.path}?do=pay", "#16a34a"), ("pay-close", "Payer puis fermer la page", f"{u.path}?do=payclose", "#0f766e"),
                         ("cancel", "Annuler", f"{u.path}?do=cancel", "#888")]
                return self.out(200, html=page("Paiement" if s["mode"] == "payment" else "Abonnement mensuel", links, s["_title"]))
            if s["status"] != "open":
                return self.out(200, html=page("Cette page de paiement n'est plus valable", []))
            if do == "cancel":
                return self.out(302, headers={"Location": s["cancel_url"]})
            s.update(status="complete", payment_status="paid")
            if s["mode"] == "payment":
                s["payment_intent"] = nid("pi")
            else:
                sub = {"id": nid("sub"), "object": "subscription", "status": "active", "customer": s.get("customer") or "cus_0001", "cancel_at_period_end": False,
                       "metadata": s["_sub_metadata"], "items": {"object": "list", "data": [{"id": nid("si"), "object": "subscription_item", "current_period_end": int(time.time()) + 30 * 86400,
                                                                                             "price": {"id": nid("price"), "object": "price", "product": nid("prod"), "unit_amount": s["amount_total"]}}]}}
                S["subs"][sub["id"]] = sub
                s["subscription"], s["customer"] = sub["id"], sub["customer"]
            if do == "payclose":       # le client ferme son navigateur : seule la notification préviendra l'application
                res = send_webhook("checkout.session.completed", {k: v for k, v in s.items() if not k.startswith("_")}, s["_account"])
                S["log"].append(["webhook", s["id"], res])
                return self.out(200, html=page("Paiement accepté", [], f"Notification envoyée à l'application : {res}"))
            return self.out(302, headers={"Location": s["success_url"].replace("{CHECKOUT_SESSION_ID}", s["id"])})
        if u.path == "/portal":
            return self.out(200, html=page("Espace de facturation", [("back", "Retour", q["return"][0], "#635bff")], "Factures et carte (simulé)"))
        return None

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not u.path.startswith("/v1/"):
            if self.hosted(u, q) is None and not self.wfile.closed:
                self.err(404, "page inconnue")
            return
        if not self.authed():
            return
        S["log"].append(["GET", u.path, self.headers.get("Stripe-Account")])
        m = re.fullmatch(r"/v1/accounts/(acct_\d+)", u.path)
        if m:
            return self.out(200, S["accounts"][m.group(1)]) if m.group(1) in S["accounts"] else self.err(404, "No such account", "resource_missing")
        m = re.fullmatch(r"/v1/checkout/sessions/(cs_test_\d+)", u.path)
        if m:
            s = S["sessions"].get(m.group(1))
            if not s or s["_account"] != self.headers.get("Stripe-Account"):
                return self.err(404, "No such checkout.session", "resource_missing")
            return self.out(200, {k: v for k, v in s.items() if not k.startswith("_")})
        m = re.fullmatch(r"/v1/subscriptions/(sub_\d+)", u.path)
        if m:
            return self.out(200, S["subs"][m.group(1)]) if m.group(1) in S["subs"] else self.err(404, "No such subscription", "resource_missing")
        if u.path == "/v1/invoices":
            cust = q.get("customer", [""])[0]
            data = [{"id": f"in_{sid}", "object": "invoice", "number": f"PEG-{i + 1:04d}", "status": "paid", "created": int(time.time()), "customer": sub["customer"],
                     "total": sub["items"]["data"][0]["price"]["unit_amount"], "amount_paid": sub["items"]["data"][0]["price"]["unit_amount"], "amount_due": 0, "currency": "eur",
                     "hosted_invoice_url": "https://invoice.stripe.com/i/essai", "lines": {"object": "list", "data": [{"description": "1 × Abonnement (essai local)"}]}}
                    for i, (sid, sub) in enumerate(S["subs"].items()) if sub["customer"] == cust]
            return self.out(200, {"object": "list", "data": data, "has_more": False, "url": "/v1/invoices"})
        if u.path == "/v1/subscriptions":
            return self.out(200, {"object": "list", "data": [s for s in S["subs"].values() if s["customer"] == q.get("customer", [""])[0]], "has_more": False, "url": "/v1/subscriptions"})
        self.err(404, f"Unrecognized request URL (GET: {u.path})")

    def do_POST(self):
        u = urlparse(self.path)
        if not self.authed():
            return
        f = form(self.body())
        acct = self.headers.get("Stripe-Account")
        S["log"].append(["POST", u.path, acct])
        if u.path == "/v1/accounts":
            if f.get("controller[stripe_dashboard][type]") != "full" or f.get("controller[fees][payer]") != "account" or not f.get("country"):
                return self.err(400, "controller properties missing")
            acc = {"id": nid("acct"), "object": "account", "email": f.get("email"), "country": f["country"], "metadata": meta(f), "charges_enabled": False, "payouts_enabled": False, "details_submitted": False,
                   "requirements": {"currently_due": ["business_profile.url", "external_account"], "past_due": [], "disabled_reason": "requirements.past_due"}}
            S["accounts"][acc["id"]] = acc
            return self.out(200, acc)
        if u.path == "/v1/account_links":
            if f.get("type") != "account_onboarding" or f.get("account") not in S["accounts"]:
                return self.err(400, "bad account link")
            return self.out(200, {"object": "account_link", "url": f"{HOST}/onboard?{urlencode({'account': f['account'], 'return': f['return_url']})}", "expires_at": int(time.time()) + 300})
        if u.path == "/v1/checkout/sessions":
            mode = f.get("mode")
            amount = int(f.get("line_items[0][price_data][unit_amount]") or 0)
            if mode not in ("payment", "subscription") or amount < 50 or f.get("line_items[0][price_data][currency]") != "eur" or not f.get("success_url"):
                return self.err(400, "paramètres de session invalides")
            if mode == "payment" and (not acct or acct not in S["accounts"] or not S["accounts"][acct]["charges_enabled"]):
                return self.err(400, "le compte connecté ne peut pas encore encaisser", "account_invalid")
            if mode == "subscription" and (acct or f.get("line_items[0][price_data][recurring][interval]") != "month"):
                return self.err(400, "abonnement : compte de l'éditeur et intervalle mensuel attendus")
            s = {"id": nid("cs_test"), "object": "checkout.session", "mode": mode, "status": "open", "payment_status": "unpaid", "payment_intent": None, "subscription": None,
                 "amount_total": amount, "currency": "eur", "livemode": False, "metadata": meta(f), "client_reference_id": f.get("client_reference_id"),
                 "customer": f.get("customer"), "customer_email": f.get("customer_email"), "expires_at": int(f.get("expires_at") or time.time() + 86400),
                 "success_url": f["success_url"], "cancel_url": f.get("cancel_url"), "_account": acct, "_title": f.get("line_items[0][price_data][product_data][name]", ""),
                 "_sub_metadata": meta(f, "subscription_data[metadata]")}
            s["url"] = f"{HOST}/pay/{s['id']}"
            S["sessions"][s["id"]] = s
            return self.out(200, {k: v for k, v in s.items() if not k.startswith("_")})
        m = re.fullmatch(r"/v1/checkout/sessions/(cs_test_\d+)/expire", u.path)
        if m:
            s = S["sessions"].get(m.group(1))
            if not s or s["_account"] != acct or s["status"] != "open":
                return self.err(400, "Only Checkout Sessions with a status in [\"open\"] can be expired")
            s["status"] = "expired"
            return self.out(200, {k: v for k, v in s.items() if not k.startswith("_")})
        if u.path == "/v1/refunds":
            if not acct or not f.get("payment_intent"):
                return self.err(400, "remboursement : compte connecté et payment_intent attendus")
            if any(r["payment_intent"] == f["payment_intent"] for r in S["refunds"]):
                return self.err(400, "Charge has already been refunded.", "charge_already_refunded")
            refund = {"id": nid("re"), "object": "refund", "status": "succeeded", "payment_intent": f["payment_intent"], "account": acct, "idempotency_key": self.headers.get("Idempotency-Key")}
            S["refunds"].append(refund)
            return self.out(200, refund)
        m = re.fullmatch(r"/v1/subscriptions/(sub_\d+)", u.path)
        if m and m.group(1) in S["subs"]:
            sub = S["subs"][m.group(1)]
            if "cancel_at_period_end" in f:
                sub["cancel_at_period_end"] = f["cancel_at_period_end"] == "true"
            if "items[0][price_data][product]" in f:      # constaté en mode test le 18/12/2026 : le produit créé par la page de paiement ne se réutilise pas
                return self.err(400, "The product is not active and cannot be used to create a price.", "resource_missing")
            if "items[0][price]" in f:
                if f.get("items[0][id]") != sub["items"]["data"][0]["id"] or f["items[0][price]"] not in S["prices"]:
                    return self.err(400, "ligne d'abonnement ou prix inconnu", "resource_missing")
                sub["items"]["data"][0]["price"] = S["prices"][f["items[0][price]"]]
            sub["metadata"].update(meta(f))
            return self.out(200, sub)
        if u.path == "/v1/prices":
            if f.get("recurring[interval]") != "month" or not f.get("product_data[name]") or int(f.get("unit_amount") or 0) < 50:
                return self.err(400, "prix mensuel : montant, intervalle et nom du produit attendus")
            price = {"id": nid("price"), "object": "price", "active": True, "currency": f.get("currency"), "unit_amount": int(f["unit_amount"]), "product": nid("prod")}
            S["prices"][price["id"]] = price
            S["products"][price["product"]] = f["product_data[name]"]
            return self.out(200, price)
        m = re.fullmatch(r"/v1/products/(prod_\d+)", u.path)
        if m:
            S["products"][m.group(1)] = f.get("name")
            return self.out(200, {"id": m.group(1), "object": "product", "name": f.get("name")})
        if u.path == "/v1/billing_portal/sessions":
            return self.out(200, {"object": "billing_portal.session", "url": f"{HOST}/portal?{urlencode({'return': f['return_url']})}"})
        self.err(404, f"Unrecognized request URL (POST: {u.path})")

    def do_DELETE(self):
        u = urlparse(self.path)
        if not self.authed():
            return
        m = re.fullmatch(r"/v1/subscriptions/(sub_\d+)", u.path)
        if m and m.group(1) in S["subs"]:
            S["subs"][m.group(1)].update(status="canceled", ended_at=int(time.time()))
            return self.out(200, S["subs"][m.group(1)])
        self.err(404, "No such subscription", "resource_missing")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9200), H).serve_forever()
