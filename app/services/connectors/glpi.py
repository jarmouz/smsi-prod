"""GLPI : parc géré (API REST « apirest.php », GLPI 9.5 à 11).

3.30 : types choisis (matériel, logiciels, applications), entité de départ (sous-entités comprises),
autorité de certification interne, description enrichie (fabricant, modèle, n° de série, n° d'inventaire),
détenteur reconnu par son identifiant Windows (comptes de l'annuaire d'entreprise).
"""
from app.models import AssetCategory, AssetStatus
from app.services import importer
from app.services.connectors import CaBundle, ConnectorError, Kind, Param, call, check_url

PAGE = 200
# itemtype GLPI -> (libellé, catégorie Integra)
TYPES = {
    "Computer": ("Ordinateur", AssetCategory.MATERIEL),
    "NetworkEquipment": ("Équipement réseau", AssetCategory.MATERIEL),
    "Printer": ("Imprimante", AssetCategory.MATERIEL),
    "Phone": ("Téléphone", AssetCategory.MATERIEL),
    "Monitor": ("Écran", AssetCategory.MATERIEL),
    "Peripheral": ("Périphérique", AssetCategory.MATERIEL),
    "Software": ("Logiciel", AssetCategory.LOGICIEL),
    "Appliance": ("Application", AssetCategory.SERVICE),
}
DEFAULT_TYPES = ("Computer", "NetworkEquipment", "Printer", "Phone")


def _status(state):
    s = importer.norm(str(state or ""))
    if any(w in s for w in ("rebut", "retire", "reforme", "hors service")):
        return AssetStatus.RETIRE
    if any(w in s for w in ("maintenance", "reparation")):
        return AssetStatus.MAINTENANCE
    return None


def _text(v):
    return None if v in (None, 0, "0", "", "&nbsp;") else str(v)


def types_of(cfg):
    raw = (cfg.get("types") or "").replace(";", ",")
    chosen = []
    for t in (x.strip() for x in raw.split(",") if x.strip()):
        key = next((k for k in TYPES if k.lower() == t.lower() or importer.norm(TYPES[k][0]) == importer.norm(t)), None)
        if key is None:
            raise ConnectorError(f"GLPI : type inconnu « {t} ». Types possibles : {', '.join(TYPES)}.")
        if key not in chosen:
            chosen.append(key)
    return chosen or list(DEFAULT_TYPES)


def _describe(label, x):
    parts = [label]
    maker = _text(x.get("manufacturers_id"))
    model = next((_text(v) for k, v in x.items() if k.endswith("models_id") and _text(v)), None)
    if maker or model:
        parts.append(" ".join(p for p in (maker, model) if p))
    if _text(x.get("serial")):
        parts.append(f"série {x['serial']}")
    if _text(x.get("otherserial")):
        parts.append(f"inventaire {x['otherserial']}")
    return " - ".join(parts) + " (GLPI)"


def fetch(cfg, secrets):
    base = (cfg.get("url") or "").strip().rstrip("/")
    if base.endswith("/apirest.php"):
        base = base[:-len("/apirest.php")]
    api = base + "/apirest.php"
    check_url(api)
    chosen = types_of(cfg)
    entity = (cfg.get("entity") or "").strip()
    if entity and not entity.isdigit():
        raise ConnectorError("GLPI : l'entité est son numéro (ID), visible dans Administration > Entités.")
    with CaBundle(cfg.get("ca_cert")) as verify:
        head = {"App-Token": secrets.get("app_token", "")}
        r = call("GLPI", "GET", f"{api}/initSession", verify=verify,
                 headers={**head, "Authorization": f"user_token {secrets.get('user_token', '')}"})
        head["Session-Token"] = r.json().get("session_token", "")
        if not head["Session-Token"]:
            raise ConnectorError("GLPI : session refusée.")
        try:
            if entity:
                call("GLPI", "POST", f"{api}/changeActiveEntities", verify=verify, headers=head,
                     json={"entities_id": int(entity), "is_recursive": True})
            for itemtype in chosen:
                label, category = TYPES[itemtype]
                start = 0
                while True:
                    r = call("GLPI", "GET", f"{api}/{itemtype}", verify=verify, headers=head,
                             params={"range": f"{start}-{start + PAGE - 1}", "expand_dropdowns": "true"})
                    rows = r.json() or []
                    if isinstance(rows, dict):          # GLPI renvoie un objet d'erreur (droits)
                        raise ConnectorError(f"GLPI : lecture de {label.lower()} refusée ; vérifiez le profil du compte.")
                    for x in rows:
                        if x.get("is_template") or x.get("is_deleted"):
                            continue
                        yield {"external_id": f"{itemtype}:{x.get('id')}", "name": x.get("name") or "",
                               "category": category, "description": _describe(label, x),
                               "location": _text(x.get("locations_id")),
                               "holder": _text(x.get("users_id")) or _text(x.get("contact")),
                               "status": _status(x.get("states_id"))}
                    total = int((r.headers.get("Content-Range") or "/0").rsplit("/", 1)[-1] or 0)
                    start += PAGE
                    if not rows or start >= total:
                        break
        finally:
            try:
                call("GLPI", "GET", f"{api}/killSession", verify=verify, headers=head)
            except ConnectorError:
                pass


KIND = Kind("glpi", "GLPI", "Ordinateurs, équipements réseau, imprimantes, téléphones, écrans, périphériques, logiciels "
            "et applications du parc GLPI.",
            "Un compte GLPI dédié avec un profil en lecture seule sur le parc, son jeton d'API personnel, et un jeton "
            "d'application du client API (Configuration > Générale > API).",
            [Param("url", "Adresse de GLPI", hint="https://glpi.exemple.tn"),
             Param("app_token", "Jeton d'application (App-Token)", secret=True),
             Param("user_token", "Jeton d'API de l'utilisateur", secret=True),
             Param("types", "Types d'éléments", required=False,
                   hint="Séparés par des virgules ; vide = Computer, NetworkEquipment, Printer, Phone. Possibles : "
                        + ", ".join(TYPES) + "."),
             Param("entity", "Entité de départ (ID)", required=False,
                   hint="Facultatif : limite la lecture à cette entité et à ses sous-entités."),
             Param("ca_cert", "Autorité de certification interne (PEM)", required=False, multiline=True,
                   hint="Facultatif : si le certificat de GLPI est émis par la PKI de l'entreprise.")],
            fetch, bound_to=("url",))
