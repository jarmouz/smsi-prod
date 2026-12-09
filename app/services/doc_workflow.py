"""Gestion documentaire (3.24) : séparation des tâches, références, diffusion tracée.

Séparation des tâches (Administration > Documents et preuves) :
- AUCUNE : soumission puis approbation, éventuellement par la même personne (comportement antérieur) ;
- DEUX   : l'approbateur ne peut pas être la personne qui a soumis la version ;
- TROIS  : rédaction (soumission), validation puis approbation par trois personnes distinctes.

Qui valide : le validateur désigné sur le document, sinon tout RSSI ou contributeur.
Qui approuve : l'approbateur désigné (quel que soit son rôle, ex. la direction), sinon tout RSSI.
"""
import re
from datetime import date, datetime
from html import escape

from flask import current_app, url_for

from app.extensions import db
from app.models import Document, DocumentCategory, DocumentDiffusion, Evidence, User

SEG_KEY = "doc_segregation"
SEG_LEVELS = {"AUCUNE": "Aucune : la même personne peut soumettre et approuver",
              "DEUX": "Deux personnes : l'approbateur n'est pas celui qui a soumis",
              "TROIS": "Trois personnes : rédaction, validation et approbation distinctes"}
EV_PATTERN_KEY = "evidence_ref_pattern"
EV_PATTERN_DEFAULT = "PRV-{NNNN}"
SKIP_DEFAULT = ".demo,.local,.test,.example,example.com"


def segregation():
    from app.services import settings as settings_svc
    v = (settings_svc.get(SEG_KEY, "AUCUNE") or "AUCUNE").upper()
    return v if v in SEG_LEVELS else "AUCUNE"


def needs_validation():
    return segregation() == "TROIS"


def _active(user):
    return user is not None and user.is_authenticated and not user.is_readonly


def can_validate(user, d):
    """(autorisé, raison si refus) pour l'étape de validation."""
    if not _active(user):
        return False, "Compte en lecture seule."
    if d.reviewer_id:
        if user.id != d.reviewer_id:
            return False, f"Validation réservée à {d.reviewer.name if d.reviewer else 'la personne désignée'}."
    elif not user.can_edit:
        return False, "Validation réservée aux contributeurs et au RSSI."
    if d.submitted_by_id == user.id:
        return False, "Vous avez soumis cette version : la validation revient à une autre personne."
    return True, ""


def can_approve(user, d):
    """(autorisé, raison si refus) pour l'approbation."""
    if not _active(user):
        return False, "Compte en lecture seule."
    if d.approver_id:
        if user.id != d.approver_id:
            return False, f"Approbation réservée à {d.approver.name if d.approver else 'la personne désignée'}."
    elif user.role.value != "RSSI":
        return False, "Approbation réservée au RSSI."
    seg = segregation()
    if seg in ("DEUX", "TROIS") and d.submitted_by_id == user.id:
        return False, "Vous avez soumis cette version : l'approbation revient à une autre personne (séparation des tâches)."
    if seg == "TROIS":
        if not d.validated_at:
            return False, "La version doit d'abord être validée."
        if d.validated_by_id == user.id:
            return False, "Vous avez validé cette version : l'approbation revient à une autre personne."
    return True, ""


# --- Références -----------------------------------------------------------------------
def next_doc_ref(category):
    """CODE-001 : numéro suivant parmi les références de ce code."""
    code = category.code
    nums = [int(m.group(1)) for (ref,) in db.session.query(Document.ref).all()
            if (m := re.fullmatch(re.escape(code) + r"-(\d+)", ref or ""))]
    return f"{code}-{max(nums, default=0) + 1:03d}"


def evidence_pattern():
    from app.services import settings as settings_svc
    return settings_svc.get(EV_PATTERN_KEY, EV_PATTERN_DEFAULT) or EV_PATTERN_DEFAULT


def pattern_problem(pattern):
    p = (pattern or "").strip()
    if not p:
        return "La règle est vide."
    if len(p) > 40:
        return "La règle est trop longue (40 caractères au plus)."
    if not re.search(r"\{N+\}", p):
        return "La règle doit contenir un compteur : {NN}, {NNN} ou {NNNN}."
    if len(re.findall(r"\{N+\}", p)) > 1:
        return "Un seul compteur par règle."
    unknown = set(re.findall(r"\{([^}]*)\}", p)) - {"AAAA", "AA", "MM", "MESURE"} - {t for t in re.findall(r"\{(N+)\}", p)}
    if unknown:
        return "Jetons inconnus : " + ", ".join("{" + u + "}" for u in sorted(unknown)) + "."
    return None


def _measure_token(controls):
    c = next(iter(sorted(controls, key=lambda c: c.id)), None) if controls else None
    if c is None:
        return "GEN"
    ref = getattr(c, "annex_ref", None) or getattr(c, "ref", "") or "GEN"
    return re.sub(r"[^A-Za-z0-9.]+", "", ref.replace("A.", "A")) or "GEN"


def render_evidence_ref(controls=None, pattern=None, when=None):
    """Référence suivante selon la règle de l'organisation (compteur propre à chaque préfixe)."""
    pattern = pattern or evidence_pattern()
    d = when or date.today()
    fixed = (pattern.replace("{AAAA}", f"{d:%Y}").replace("{AA}", f"{d:%y}").replace("{MM}", f"{d:%m}")
             .replace("{MESURE}", _measure_token(controls or [])))
    m = re.search(r"\{(N+)\}", fixed)
    width = len(m.group(1))
    head, tail = fixed[:m.start()], fixed[m.end():]
    rx = re.compile(re.escape(head) + r"(\d+)" + re.escape(tail) + r"$")
    nums = [int(x.group(1)) for (ref,) in db.session.query(Evidence.ref).all() if (x := rx.match(ref or ""))]
    return f"{head}{max(nums, default=0) + 1:0{width}d}{tail}"


def ref_taken(model, ref, exclude_id=None):
    q = model.query.filter(model.ref == ref)
    if exclude_id:
        q = q.filter(model.id != exclude_id)
    return db.session.query(q.exists()).scalar()


# --- Diffusion ------------------------------------------------------------------------
def _skip(email):
    doms = (current_app.config.get("NOTIFY_SKIP_DOMAINS") or SKIP_DEFAULT).split(",")
    e = (email or "").lower()
    return not e or any(x.strip() and e.endswith(x.strip().lower()) for x in doms)


def diffuse(d, users, entities, channel, note, by):
    """Enregistre la diffusion de la version en vigueur. Retourne (nb personnes, nb entités)."""
    from app.services import mailer, settings as settings_svc
    from app.services.audit_trail import log_event
    version = d.in_force_version
    already = {x.user_id for x in d.diffusions_of(version) if x.user_id}
    known = {(x.entity or "").lower() for x in d.diffusions_of(version) if x.entity}
    now = datetime.utcnow()
    new_users = [u for u in users if u.id not in already and u.is_active_flag]
    for u in new_users:
        db.session.add(DocumentDiffusion(document_id=d.id, version=version, user_id=u.id, channel="APPLICATION",
                                         note=note, diffused_at=now, diffused_by_id=by.id))
    new_entities = []
    for e in entities:
        e = e.strip()[:200]
        if e and e.lower() not in known:
            known.add(e.lower())
            new_entities.append(e)
            db.session.add(DocumentDiffusion(document_id=d.id, version=version, entity=e,
                                             channel=channel if channel in DocumentDiffusion.CHANNELS else "AUTRE",
                                             note=note, diffused_at=now, diffused_by_id=by.id))
    db.session.flush()
    if new_users or new_entities:
        log_event("workflow", f"Version {version} diffusée à " + ", ".join([u.name for u in new_users] + new_entities),
                  entity=d)
    base = settings_svc.get_base_url()
    link = base + url_for("documents.detail", doc_id=d.id) + "#diffusion"
    for u in new_users:
        if _skip(u.email):
            continue
        mailer.send_email(u.email, f"Document diffusé : {d.ref} {d.title} (v{version})"[:180],
                          f'<div style="font-family:Montserrat,Arial,sans-serif;max-width:600px;color:#1F2937;">'
                          f'<h2 style="color:#1F3A8A;margin:0 0 6px;">{escape(d.ref)} - {escape(d.title)}</h2>'
                          f'<p style="font-size:14px;">La version {escape(version)} vous est diffusée par {escape(by.name)}.'
                          f'{" " + escape(note) if note else ""}</p>'
                          f'<p><a href="{escape(link)}" style="color:#1E5BB8;">Consulter le document et confirmer la prise '
                          f'de connaissance</a></p></div>')
    return len(new_users), len(new_entities)


def acknowledge(d, user):
    """Prise de connaissance de la version en vigueur par l'utilisateur. Retourne le nombre de lignes marquées."""
    n = 0
    for x in d.diffusions_of():
        if x.user_id == user.id and x.acknowledged_at is None:
            x.acknowledged_at = datetime.utcnow()
            n += 1
    return n


def pending_for(user):
    """Diffusions de versions en vigueur dont l'utilisateur n'a pas confirmé la prise de connaissance."""
    from app.models import DocStatus
    out = []
    for x in DocumentDiffusion.query.filter(DocumentDiffusion.user_id == user.id,
                                            DocumentDiffusion.acknowledged_at.is_(None)).all():
        d = x.document
        if d.status != DocStatus.OBSOLETE and x.version == d.in_force_version:
            out.append(x)
    return out


def categories(active_only=True):
    q = DocumentCategory.query
    if active_only:
        q = q.filter_by(active=True)
    return q.order_by(DocumentCategory.code).all()
