"""
payhub/registry.py — instances autorisées à utiliser le service de paiement central.

Le service central n'a pas de base de données. Chaque instance est déclarée par une variable d'environnement :

    HUB_INSTANCE_<NOM> = <adresse de l'API de l'instance>|<jeton>[|<comptes Stripe déjà existants, séparés par des virgules>]

    HUB_INSTANCE_LAMARIANNADE = https://lamariannade-api.onrender.com|Xy…long jeton aléatoire…

<NOM> (en minuscules) est l'identifiant de l'instance : le service central l'inscrit dans les objets qu'il crée chez
Stripe (metadata.instance) et s'en sert pour savoir à qui ils appartiennent. Il ne doit donc plus changer.
Le jeton est le secret partagé avec l'instance (sa variable PAYMENT_HUB_TOKEN) : il authentifie ses demandes, et le
service central signe avec lui les notifications qu'il lui transmet.
Le troisième champ sert à rattacher un compte Stripe créé avant le passage au service central.
"""
import hmac

from django.conf import settings

MIN_TOKEN_LENGTH = 32


def instances():
    """{identifiant: {id, url, token, accounts}} — les déclarations incomplètes sont ignorées (voir problems())."""
    found = {}
    for name, raw in (getattr(settings, "PAYMENT_HUB_INSTANCES", None) or {}).items():
        parts = [p.strip() for p in str(raw).split("|")]
        if len(parts) < 2 or not parts[0] or len(parts[1]) < MIN_TOKEN_LENGTH:
            continue
        url = parts[0].rstrip("/")
        if not (url.startswith("https://") or (settings.DEBUG and url.startswith("http://"))):
            continue
        accounts = [a.strip() for a in parts[2].split(",") if a.strip().startswith("acct_")] if len(parts) > 2 else []
        found[name.lower()] = {"id": name.lower(), "url": url, "token": parts[1], "accounts": accounts}
    return found


def problems():
    """Déclarations refusées, pour le diagnostic : jamais le jeton lui-même."""
    out = []
    for name, raw in (getattr(settings, "PAYMENT_HUB_INSTANCES", None) or {}).items():
        parts = [p.strip() for p in str(raw).split("|")]
        if len(parts) < 2 or not parts[0]:
            out.append(f"HUB_INSTANCE_{name.upper()} : format attendu « adresse|jeton ».")
        elif len(parts[1]) < MIN_TOKEN_LENGTH:
            out.append(f"HUB_INSTANCE_{name.upper()} : jeton trop court ({MIN_TOKEN_LENGTH} caractères au minimum).")
        elif not (parts[0].startswith("https://") or (settings.DEBUG and parts[0].startswith("http://"))):
            out.append(f"HUB_INSTANCE_{name.upper()} : l'adresse doit commencer par https://.")
    tokens = [i["token"] for i in instances().values()]
    if len(tokens) != len(set(tokens)):
        out.append("Deux instances ont le même jeton : chaque instance doit avoir le sien.")
    return out


def by_token(token):
    """Instance correspondant au jeton présenté (comparaison à temps constant), sinon None."""
    if not token or len(token) < MIN_TOKEN_LENGTH:
        return None
    match = None
    for inst in instances().values():
        if hmac.compare_digest(inst["token"].encode(), token.encode()):
            match = inst
    return match
