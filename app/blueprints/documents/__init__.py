from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user

from app.extensions import db
from app.models import Document, DocumentVersion, DocumentCategory, DocumentDiffusion, User, DocType, DocStatus, Role
from app.services import doc_workflow as wf
from app.services.access import editor_required, rssi_required
from app.services.audit_trail import log_event
from app.services.refs import next_ref
from app.services import attachments as att_svc

from app.services import frameworks as fw_svc

bp = Blueprint("documents", __name__, url_prefix="/documents")


def _ack_fields(d):
    """Acceptation requise, rôles concernés (aucun = tous), délai en jours après approbation."""
    f = request.form
    if not f.get("ack_present"):
        return
    d.ack_required = bool(f.get("ack_required"))
    d.ack_roles = ",".join(r for r in f.getlist("ack_roles") if r in Role.__members__) or None
    try:
        d.ack_days = max(1, min(365, int(f.get("ack_days") or 30)))
    except ValueError:
        d.ack_days = 30


def _type_fields(d):
    """Type propre à l'organisation (famille déduite) ou famille seule ; validateur, approbateur."""
    f = request.form
    cid = f.get("category_id", type=int)
    cat = db.session.get(DocumentCategory, cid) if cid else None
    d.category_id = cat.id if cat else None
    if cat:
        d.doc_type = cat.family
    elif f.get("doc_type") in DocType.__members__:
        d.doc_type = DocType(f.get("doc_type"))
    d.reviewer_id = f.get("reviewer_id", type=int) or None
    d.approver_id = f.get("approver_id", type=int) or None
    return cat


def _form_ctx(doc, users):
    return dict(users=users, doc=doc, DocType=DocType, DocStatus=DocStatus, Role=Role, cats=wf.categories(),
                seg=wf.segregation())


def _date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


@bp.route("/")
@login_required
def index():
    f_type = request.args.get("type")
    f_status = request.args.get("statut")
    q = Document.query
    if f_type in [t.value for t in DocType]:
        q = q.filter(Document.doc_type == DocType(f_type))
    elif f_type and f_type.startswith("c") and f_type[1:].isdigit():
        q = q.filter(Document.category_id == int(f_type[1:]))
    if f_status in [s.value for s in DocStatus]:
        q = q.filter(Document.status == DocStatus(f_status))
    docs = q.order_by(Document.ref).all()
    to_review = [d for d in Document.query.all() if d.review_overdue or d.review_soon]
    att_counts = att_svc.counts_for("document", [d.id for d in docs])
    return render_template("documents/index.html", docs=docs, to_review=to_review, cats=wf.categories(False),
                           att_counts=att_counts, f_type=f_type, f_status=f_status)


@bp.route("/nouveau", methods=["GET", "POST"])
@editor_required
def create():
    users = User.query.filter_by(is_active_flag=True).order_by(User.name).all()
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        ref = (request.form.get("ref") or "").strip()[:32]
        if not title:
            flash("Le titre est obligatoire.", "danger")
        elif ref and wf.ref_taken(Document, ref):
            flash(f"La référence {ref} est déjà utilisée.", "danger")
        else:
            d = Document(
                title=title, doc_type=DocType.PROCEDURE,
                version=(request.form.get("version") or "1.0").strip()[:16],
                status=DocStatus.BROUILLON,
                owner_id=request.form.get("owner_id", type=int) or None,
                location=request.form.get("location"),
                next_review_at=_date(request.form.get("next_review_at")),
                note=request.form.get("note"))
            cat = _type_fields(d)
            d.ref = ref or (wf.next_doc_ref(cat) if cat else next_ref(Document, "DOC", width=3, yearly=False))
            _ack_fields(d)
            db.session.add(d)
            db.session.commit()
            fw_svc.links_from_form(d, request.form)
            db.session.commit()
            att_svc.save_many(request.files.getlist("attachments"), "document", d.id, current_user)
            flash(f"Document {d.ref} créé en brouillon. Soumettez-le pour approbation une fois rédigé.", "success")
            return redirect(url_for("documents.detail", doc_id=d.id))
    return render_template("documents/form.html", **_form_ctx(None, users))


@bp.route("/<int:doc_id>/modifier", methods=["GET", "POST"])
@editor_required
def edit(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    users = User.query.filter_by(is_active_flag=True).order_by(User.name).all()
    if request.method == "POST":
        ref = (request.form.get("ref") or "").strip()[:32]
        if ref and ref != d.ref and wf.ref_taken(Document, ref, d.id):
            flash(f"La référence {ref} est déjà utilisée.", "danger")
            return render_template("documents/form.html", attachments=att_svc.get_for("document", d.id),
                                   **_form_ctx(d, users))
        if ref and ref != d.ref:
            log_event("update", f"Référence modifiée : {d.ref} -> {ref}", entity=d)
            d.ref = ref
        d.title = (request.form.get("title") or d.title).strip()
        _type_fields(d)
        if d.status == DocStatus.BROUILLON:
            d.version = (request.form.get("version") or d.version).strip()[:16]
        d.owner_id = request.form.get("owner_id", type=int) or None
        d.location = request.form.get("location")
        d.next_review_at = _date(request.form.get("next_review_at"))
        d.note = request.form.get("note")
        _ack_fields(d)
        fw_svc.links_from_form(d, request.form)
        db.session.commit()
        flash(f"Document {d.ref} mis à jour.", "success")
        return redirect(url_for("documents.detail", doc_id=d.id))
    return render_template("documents/form.html", attachments=att_svc.get_for("document", d.id),
                           **_form_ctx(d, users))


@bp.route("/<int:doc_id>")
@login_required
def detail(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    from app.models import PolicyAcceptance
    mine = PolicyAcceptance.query.filter_by(document_id=d.id, user_id=current_user.id).order_by(
        PolicyAcceptance.accepted_at.desc()).all()
    ok_val, why_val = wf.can_validate(current_user, d)
    ok_app, why_app = wf.can_approve(current_user, d)
    users = User.query.filter_by(is_active_flag=True).order_by(User.name).all()
    mine_diff = [x for x in d.diffusions_of() if x.user_id == current_user.id]
    return render_template("documents/detail.html", d=d, attachments=att_svc.get_for("document", d.id),
                           seg=wf.segregation(), seg_levels=wf.SEG_LEVELS, can_validate=ok_val, why_validate=why_val,
                           can_approve=ok_app, why_approve=why_app, users=users, Role=Role,
                           channels=DocumentDiffusion.CHANNELS, my_diffusion=mine_diff[0] if mine_diff else None,
                           ack=d.ack_status() if d.ack_active else None,
                           my_ack=next((a for a in mine if a.version == d.version), None), my_history=mine,
                           can_see_ack=current_user.role.value in ("RSSI", "AUDITEUR") or current_user.id == d.owner_id)


# --- Circuit d'approbation (7.5.2 / 7.5.3) ---------------------------------
def _workflow(d, expected, message):
    if d.status not in expected:
        flash(message, "warning")
        return False
    return True


@bp.route("/<int:doc_id>/soumettre", methods=["POST"])
@editor_required
def submit(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    if _workflow(d, (DocStatus.BROUILLON,), "Seul un brouillon peut être soumis pour approbation."):
        summary = (request.form.get("change_summary") or "").strip()
        if not summary:
            flash("Décrivez les modifications apportées dans cette version.", "danger")
            return redirect(url_for("documents.detail", doc_id=d.id))
        d.change_summary = summary
        d.submitted_by_id = current_user.id
        d.submitted_at = datetime.utcnow()
        d.validated_by_id = d.validated_at = None
        d.status = DocStatus.EN_REVUE
        db.session.commit()
        log_event("workflow", f"Version {d.version} soumise pour approbation", entity=d)
        flash(f"{d.ref} v{d.version} soumis pour approbation.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id))


@bp.route("/<int:doc_id>/valider", methods=["POST"])
@login_required
def validate(doc_id):
    """Validation (vérification du contenu) entre la soumission et l'approbation."""
    d = db.session.get(Document, doc_id) or abort(404)
    if _workflow(d, (DocStatus.EN_REVUE,), "Seul un document soumis peut être validé."):
        ok, why = wf.can_validate(current_user, d)
        if not ok:
            flash(why, "danger")
        elif d.validated_at:
            flash("Version déjà validée.", "warning")
        else:
            d.validated_by_id, d.validated_at = current_user.id, datetime.utcnow()
            comment = (request.form.get("comment") or "").strip()
            db.session.commit()
            log_event("workflow", f"Version {d.version} validée" + (f" : {comment}" if comment else ""), entity=d)
            flash(f"{d.ref} v{d.version} validé : il reste à l'approuver.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id))


@bp.route("/<int:doc_id>/approuver", methods=["POST"])
@login_required
def approve(doc_id):
    from datetime import date, timedelta
    d = db.session.get(Document, doc_id) or abort(404)
    ok, why = wf.can_approve(current_user, d)
    if d.status == DocStatus.EN_REVUE and not ok:
        authority = not current_user.is_readonly and (
            current_user.id == d.approver_id if d.approver_id else current_user.role.value == "RSSI")
        if not authority:
            abort(403)
        flash(why, "danger")
        return redirect(url_for("documents.detail", doc_id=d.id))
    if _workflow(d, (DocStatus.EN_REVUE,), "Seul un document soumis peut être approuvé."):
        now = datetime.utcnow()
        for v in d.versions:
            if v.retired_at is None:
                v.retired_at = now
        db.session.add(DocumentVersion(document_id=d.id, version=d.version, change_summary=d.change_summary,
                                       submitted_by_id=d.submitted_by_id, submitted_at=d.submitted_at,
                                       validated_by_id=d.validated_by_id, validated_at=d.validated_at,
                                       approved_by_id=current_user.id, approved_at=now))
        d.status = DocStatus.APPROUVE
        d.approved_by_id = current_user.id
        d.approved_at = now.date()
        if not d.next_review_at or d.next_review_at <= date.today():
            d.next_review_at = date.today() + timedelta(days=365)
        db.session.commit()
        log_event("workflow", f"Version {d.version} approuvée", entity=d)
        flash(f"{d.ref} v{d.version} approuvé. Prochaine revue le {d.next_review_at.strftime('%d/%m/%Y')}. "
              "Étape suivante : diffusez-le aux personnes et entités concernées.", "success")
        return redirect(url_for("documents.detail", doc_id=d.id) + "#diffusion")
    return redirect(url_for("documents.detail", doc_id=d.id))


@bp.route("/<int:doc_id>/refuser", methods=["POST"])
@login_required
def reject(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    # renvoi : par qui peut valider ou approuver (ou le RSSI)
    allowed = (not current_user.is_readonly) and (current_user.role.value == "RSSI" or current_user.id in
                                                   (d.reviewer_id, d.approver_id))
    if not allowed:
        abort(403)
    if _workflow(d, (DocStatus.EN_REVUE,), "Seul un document soumis peut être renvoyé en brouillon."):
        comment = (request.form.get("comment") or "").strip()
        d.validated_by_id = d.validated_at = None
        d.status = DocStatus.BROUILLON
        db.session.commit()
        log_event("workflow", f"Version {d.version} renvoyée en brouillon" + (f" : {comment}" if comment else ""), entity=d)
        flash(f"{d.ref} renvoyé en brouillon.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id))


def _bump(version, major):
    try:
        parts = [int(p) for p in version.split(".")[:2]] + [0]
        return f"{parts[0] + 1}.0" if major else f"{parts[0]}.{parts[1] + 1}"
    except ValueError:
        return version + "-r"


@bp.route("/<int:doc_id>/nouvelle-version", methods=["POST"])
@editor_required
def new_version(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    if _workflow(d, (DocStatus.APPROUVE,), "Une nouvelle version se crée à partir d'un document approuvé."):
        previous = d.version
        d.version = _bump(d.version, request.form.get("kind") == "majeure")
        d.status = DocStatus.BROUILLON
        d.change_summary = d.submitted_by_id = d.submitted_at = None
        d.validated_by_id = d.validated_at = None
        db.session.commit()
        log_event("workflow", f"Nouvelle version {d.version} ouverte (la version {previous} reste en vigueur jusqu'à approbation)", entity=d)
        flash(f"Version {d.version} créée en brouillon. La version {previous} reste la version approuvée de référence.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id))


@bp.route("/<int:doc_id>/obsolete", methods=["POST"])
@rssi_required
def retire(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    if _workflow(d, (DocStatus.APPROUVE, DocStatus.BROUILLON, DocStatus.EN_REVUE), "Document déjà obsolète."):
        now = datetime.utcnow()
        for v in d.versions:
            if v.retired_at is None:
                v.retired_at = now
        d.status = DocStatus.OBSOLETE
        db.session.commit()
        log_event("workflow", "Document rendu obsolète (retiré de la diffusion)", entity=d)
        flash(f"{d.ref} rendu obsolète.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id))


# --- Lecture et acceptation des politiques (3.10) ----------------------------------------
@bp.route("/<int:doc_id>/accepter", methods=["POST"])
@login_required
def accept(doc_id):
    from app.services import policies
    from app.services.audit_trail import log_event
    d = db.session.get(Document, doc_id) or abort(404)
    if not d.ack_active:
        flash("Ce document ne demande pas d'acceptation.", "warning")
    elif current_user.is_readonly:
        abort(403)
    elif not request.form.get("read_confirm"):
        flash("Cochez « J'ai lu ce document » pour l'accepter.", "warning")
    else:
        roles = d.ack_role_list
        if roles and current_user.role.value not in roles:
            flash("Ce document ne vous est pas destiné.", "warning")
        else:
            policies.accept(d, current_user)
            wf.acknowledge(d, current_user)
            db.session.commit()
            log_event("accept", f"{d.ref} v{d.version} lu et accepté", entity=d)
            flash(f"Merci : votre acceptation de {d.ref} v{d.version} est enregistrée.", "success")
    nxt = request.form.get("next") or ""
    if nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(url_for("documents.detail", doc_id=d.id))


# --- Diffusion des versions approuvées (3.24) --------------------------------------------
@bp.route("/<int:doc_id>/diffuser", methods=["POST"])
@editor_required
def diffuse(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    if d.status == DocStatus.OBSOLETE or not d.in_force_version:
        flash("Seule une version approuvée et en vigueur se diffuse.", "warning")
        return redirect(url_for("documents.detail", doc_id=d.id))
    f = request.form
    ids = set(f.getlist("users", type=int))
    roles = [r for r in f.getlist("roles") if r in Role.__members__]
    q = User.query.filter(User.is_active_flag.is_(True), User.is_readonly.is_(False))
    users = [u for u in q.all() if u.id in ids or u.role.value in roles]
    if f.get("previous"):                       # mêmes destinataires que la version précédente
        prev = next((v.version for v in d.versions if v.retired_at is not None), None)
        if prev:
            users += [x.user for x in d.diffusions_of(prev) if x.user and x.user.is_active_flag]
            prev_entities = [x.entity for x in d.diffusions_of(prev) if x.entity]
        else:
            prev_entities = []
    else:
        prev_entities = []
    entities = [e for e in (f.get("entities") or "").splitlines() if e.strip()] + prev_entities
    if not users and not entities:
        flash("Choisissez au moins une personne, un rôle ou une entité.", "danger")
        return redirect(url_for("documents.detail", doc_id=d.id) + "#diffusion")
    n_users, n_ent = wf.diffuse(d, list({u.id: u for u in users}.values()), entities, f.get("channel", "EMAIL"),
                                (f.get("note") or "").strip()[:300] or None, current_user)
    db.session.commit()
    if n_users or n_ent:
        flash(f"Version {d.in_force_version} diffusée : {n_users} personne(s), {n_ent} entité(s).", "success")
    else:
        flash("Ces destinataires ont déjà reçu cette version.", "warning")
    return redirect(url_for("documents.detail", doc_id=d.id) + "#diffusion")


@bp.route("/<int:doc_id>/pris-connaissance", methods=["POST"])
@login_required
def acknowledge(doc_id):
    d = db.session.get(Document, doc_id) or abort(404)
    if current_user.is_readonly:
        abort(403)
    n = wf.acknowledge(d, current_user)
    db.session.commit()
    if n:
        log_event("accept", f"Prise de connaissance de {d.ref} v{d.in_force_version}", entity=d)
        flash(f"Prise de connaissance de {d.ref} v{d.in_force_version} enregistrée.", "success")
    return redirect(url_for("documents.detail", doc_id=d.id) + "#diffusion")


@bp.route("/diffusion/<int:dif_id>/reception", methods=["POST"])
@editor_required
def diffusion_received(dif_id):
    """Entité destinataire : accusé de réception noté par un contributeur ou le RSSI."""
    x = db.session.get(DocumentDiffusion, dif_id) or abort(404)
    if x.user_id is None and x.acknowledged_at is None:
        x.acknowledged_at = datetime.utcnow()
        db.session.commit()
        log_event("workflow", f"Réception de la version {x.version} confirmée par : {x.entity}", entity=x.document)
    return redirect(url_for("documents.detail", doc_id=x.document_id) + "#diffusion")


@bp.route("/a-accepter")
@login_required
def my_policies():
    """Documents que l'utilisateur doit lire et accepter, et ceux qu'il a déjà acceptés."""
    from app.models import PolicyAcceptance
    from app.services import policies
    pending = policies.pending_for(current_user)
    history = (PolicyAcceptance.query.filter_by(user_id=current_user.id)
               .order_by(PolicyAcceptance.accepted_at.desc()).all())
    return render_template("documents/my_policies.html", pending=pending, history=history)


@bp.route("/acceptations")
@login_required
def acceptances():
    """Suivi des acceptations par document et par personne (RSSI, auditeur)."""
    from app.services import policies
    if current_user.role.value not in ("RSSI", "AUDITEUR"):
        abort(403)
    return render_template("documents/acceptances.html", s=policies.summary())

