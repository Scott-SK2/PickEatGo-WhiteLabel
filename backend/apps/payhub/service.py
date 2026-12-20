"""
payhub/service.py — exécution, par le service central, des opérations Stripe demandées par les instances.

Règle de sécurité : une instance n'agit que sur ce qui lui appartient.
  - Comptes connectés : le compte porte metadata.instance (posé à sa création par ce service), ou figure dans la
    déclaration de l'instance (compte antérieur au service central). Les pages de paiement de commande et les
    remboursements vivent sur le compte connecté : posséder le compte suffit.
  - Objets du compte de l'éditeur (page de paiement d'abonnement, abonnement, prix) : ils portent metadata.instance.
  - Client Stripe (cus_…) : il appartient à l'instance s'il a au moins un abonnement qui lui appartient.
Tout ce que ce service crée est estampillé metadata.instance : c'est aussi ce qui permet d'acheminer les notifications.
"""
import logging
import time

from apps.billing.gateway import REMOTE_METHODS, StripeGatewayError

from . import registry

log = logging.getLogger("payhub")

_owners = {}                    # compte connecté → (identifiant d'instance ou None, horodatage)
OWNER_TTL = 600                 # un « inconnu » est revérifié après dix minutes


class HubDenied(Exception):
    """Demande refusée par le service central (et non par Stripe)."""

    def __init__(self, message, status=403, code="forbidden"):
        super().__init__(message)
        self.status, self.code = status, code


def _instance_of(obj):
    return ((obj or {}).get("metadata") or {}).get("instance") or ""


def account_owner(account_id, gw):
    """Identifiant de l'instance propriétaire d'un compte connecté, ou None."""
    for inst in registry.instances().values():
        if account_id in inst["accounts"]:
            return inst["id"]
    cached = _owners.get(account_id)
    if cached and (cached[0] or time.time() - cached[1] < OWNER_TTL):
        return cached[0]
    try:
        owner = _instance_of(gw.retrieve_account(account_id)) or None
    except StripeGatewayError:
        return None
    if owner not in registry.instances():
        owner = None
    _owners[account_id] = (owner, time.time())
    return owner


def _own_account(inst, account_id, gw):
    if not account_id or account_owner(account_id, gw) != inst["id"]:
        raise HubDenied("Ce compte de paiement n'appartient pas à cette instance.", status=404, code="resource_missing")


def _own_subscription(inst, subscription_id, gw):
    data = gw.retrieve_subscription(subscription_id)
    if _instance_of(data) != inst["id"]:
        raise HubDenied("Cet abonnement n'appartient pas à cette instance.", status=404, code="resource_missing")
    return data


def _owned_subscriptions(inst, customer_id, gw):
    return [s for s in gw.list_subscriptions(customer_id) if _instance_of(s) == inst["id"]]


def _stamp(inst, metadata):
    return {**(metadata or {}), "instance": inst["id"]}


def _key(inst, key):
    return f"{inst['id']}-{key}"                # deux instances ne peuvent pas se marcher dessus chez Stripe


# ── Opérations ────────────────────────────────────────────────────────────────
def _create_account(inst, p, gw):
    account = gw.create_account(p["email"], name=p.get("name") or "", url=p.get("url") or "", metadata=_stamp(inst, None))
    _owners[account["id"]] = (inst["id"], time.time())
    return account


def _retrieve_account(inst, p, gw):
    _own_account(inst, p["account_id"], gw)
    return gw.retrieve_account(p["account_id"])


def _account_link(inst, p, gw):
    _own_account(inst, p["account_id"], gw)
    return gw.account_link(p["account_id"], p["refresh_url"], p["return_url"])


def _create_order_session(inst, p, gw):
    _own_account(inst, p["account_id"], gw)
    return gw.create_order_session(
        p["account_id"], amount_cents=int(p["amount_cents"]), currency=p["currency"], title=p["title"], description=p.get("description") or "",
        success_url=p["success_url"], cancel_url=p["cancel_url"], customer_email=p.get("customer_email") or "",
        expires_at=int(p["expires_at"]), metadata=_stamp(inst, p.get("metadata")), idempotency_key=_key(inst, p["idempotency_key"]))


def _retrieve_session(inst, p, gw):
    if p.get("account_id"):
        _own_account(inst, p["account_id"], gw)
        return gw.retrieve_session(p["session_id"], p["account_id"])
    session = gw.retrieve_session(p["session_id"])                   # page de paiement d'un abonnement, sur le compte de l'éditeur
    if _instance_of(session) != inst["id"]:
        raise HubDenied("Cette page de paiement n'appartient pas à cette instance.", status=404, code="resource_missing")
    return session


def _expire_session(inst, p, gw):
    _own_account(inst, p.get("account_id"), gw)
    return gw.expire_session(p["session_id"], p["account_id"])


def _refund(inst, p, gw):
    _own_account(inst, p["account_id"], gw)
    return gw.refund(p["payment_intent_id"], p["account_id"], _key(inst, p["idempotency_key"]))


def _create_subscription_session(inst, p, gw):
    customer_id = p.get("customer_id") or ""
    if customer_id and not _owned_subscriptions(inst, customer_id, gw):
        customer_id = ""                         # client inconnu de cette instance : un nouveau sera créé à partir de l'e-mail
    return gw.create_subscription_session(
        amount_cents=int(p["amount_cents"]), currency=p["currency"], product_name=p["product_name"], success_url=p["success_url"],
        cancel_url=p["cancel_url"], customer_id=customer_id, customer_email=p.get("customer_email") or "", metadata=_stamp(inst, p.get("metadata")))


def _retrieve_subscription(inst, p, gw):
    return _own_subscription(inst, p["subscription_id"], gw)


def _list_subscriptions(inst, p, gw):
    return _owned_subscriptions(inst, p["customer_id"], gw)


def _create_monthly_price(inst, p, gw):
    return gw.create_monthly_price(amount_cents=int(p["amount_cents"]), currency=p["currency"], product_name=p["product_name"],
                                   metadata=_stamp(inst, p.get("metadata")))


def _change_subscription_price(inst, p, gw):
    _own_subscription(inst, p["subscription_id"], gw)
    return gw.change_subscription_price(p["subscription_id"], p["item_id"], p["price_id"], metadata=_stamp(inst, p.get("metadata")))


def _set_cancel_at_period_end(inst, p, gw):
    _own_subscription(inst, p["subscription_id"], gw)
    return gw.set_cancel_at_period_end(p["subscription_id"], bool(p["cancel"]))


def _cancel_subscription(inst, p, gw):
    _own_subscription(inst, p["subscription_id"], gw)
    return gw.cancel_subscription(p["subscription_id"])


def _list_invoices(inst, p, gw):
    if not _owned_subscriptions(inst, p["customer_id"], gw):
        return []                                # client d'une autre instance : aucune facture n'est rendue
    return gw.list_invoices(p["customer_id"], limit=min(int(p.get("limit") or 12), 50))


def _portal_session(inst, p, gw):
    if not _owned_subscriptions(inst, p["customer_id"], gw):
        raise HubDenied("Ce client n'appartient pas à cette instance.", status=404, code="resource_missing")
    return gw.portal_session(p["customer_id"], p["return_url"])


HANDLERS = {name[1:]: fn for name, fn in list(globals().items()) if name.startswith("_") and name[1:] in REMOTE_METHODS}
assert set(HANDLERS) == set(REMOTE_METHODS), sorted(set(REMOTE_METHODS) ^ set(HANDLERS))     # toute méthode de la passerelle a sa règle d'accès


def execute(inst, method, params, gw):
    handler = HANDLERS.get(method)
    if handler is None or not isinstance(params, dict):
        raise HubDenied("Opération inconnue.", status=400, code="unknown_method")
    try:
        return handler(inst, params, gw)
    except (KeyError, TypeError, ValueError) as exc:
        raise HubDenied(f"Paramètre manquant ou invalide ({type(exc).__name__}: {exc}).", status=400, code="bad_request")


# ── Acheminement des notifications ────────────────────────────────────────────
def event_instance(event, gw):
    """Identifiant de l'instance concernée par un événement Stripe, ou None (événement à ignorer)."""
    account_id = event.get("account")
    if account_id:
        return account_owner(account_id, gw)
    obj = ((event.get("data") or {}).get("object")) or {}
    details = obj.get("subscription_details") or ((obj.get("parent") or {}).get("subscription_details")) or {}
    lines = ((obj.get("lines") or {}).get("data")) or []
    owner = _instance_of(obj) or _instance_of(details) or (_instance_of(lines[0]) if lines else "")
    if not owner:
        sub = obj.get("id") if obj.get("object") == "subscription" else (obj.get("subscription") or details.get("subscription"))
        sub = sub.get("id") if isinstance(sub, dict) else sub
        if sub:
            try:
                owner = _instance_of(gw.retrieve_subscription(sub))
            except StripeGatewayError:
                owner = ""
    return owner if owner in registry.instances() else None
