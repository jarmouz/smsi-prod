"""Processus et qualité. La cartographie et les fiches processus (4.4, commune à toutes les normes)
sont toujours accessibles (3.27) ; la satisfaction client (9.1.2) et les réclamations demandent
l'ISO 9001."""
from datetime import datetime, date
from functools import wraps

import re

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, send_file
from flask_login import login_required, current_user

from app.extensions import db
from app.models import User, Risk, Document, Indicator, NonConformity
from app.services.risk_links import risk_choices
from app.models.quality import (QmsProcess, ProcessInteraction, ProcessType, QmsProcessStatus, CustomerSurvey, SurveyMethod, Complaint,
                                ComplaintStatus, ComplaintSeverity)
from app.services import attachments as att_svc
from app.services import frameworks as fw_svc
from app.services.access import editor_required, rssi_required
from app.services import scope
from app.services.refs import next_ref

bp = Blueprint("quality", __name__, url_prefix="/qualite")
CODE = "ISO9001"
MAP_FILE, FLOW_FILE = "cartographie", "logigramme"       # pièces jointes propres (routes dédiées)
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg"}
SCHEMA_EXT = IMAGE_EXT | {"pdf", "vsdx", "vsd", "pptx", "ppt", "docx", "xlsx", "drawio", "bpmn"}


def _date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _float(s):
    try:
        return float((s or "").replace(",", ".").replace("%", "").strip())
    except ValueError:
        return None


def _tri(s):
    return {"oui": True, "non": False}.get(s)


def norm_required(fn):
    @wraps(fn)
    def w(*a, **k):
        if not fw_svc.is_enabled(CODE):
            abort(404)
        return fn(*a, **k)
    return w


def _users():
    return User.query.filter_by(is_active_flag=True).order_by(User.name).all()


def _ids(name):
    return [int(x) for x in request.form.getlist(name) if x.isdigit()]


# --- Cartographie des processus ----------------------------------------------
@bp.route("/processus")
@login_required
def index():
    procs = QmsProcess.query.order_by(QmsProcess.sort_order, QmsProcess.ref).all()
    bands = {t: [p for p in procs if p.process_type == t and p.status != QmsProcessStatus.RETIRE] for t in ProcessType}
    live = [p for p in procs if p.status != QmsProcessStatus.RETIRE]
    stats = {"live": len(live), "no_pilot": sum(not p.pilot_id for p in live),
             "no_kpi": sum(not p.indicators for p in live), "gaps": sum(bool(p.gaps) for p in live)}
    from app.services.tenancy import current_org_id
    maps = att_svc.get_for(MAP_FILE, current_org_id())
    inter = (ProcessInteraction.query.join(QmsProcess, QmsProcess.id == ProcessInteraction.source_id)
             .order_by(QmsProcess.sort_order, QmsProcess.ref).all())
    return render_template("quality/index.html", bands=bands, procs=procs, stats=stats, ProcessType=ProcessType,
                           maps=maps, image_ext=IMAGE_EXT, interactions=inter,
                           live=[p for p in procs if p.status != QmsProcessStatus.RETIRE])


@bp.route("/processus/<int:pid>")
@login_required
def process_detail(pid):
    p = db.session.get(QmsProcess, pid) or abort(404)
    return render_template("quality/process_detail.html", p=p, image_ext=IMAGE_EXT,
                           incoming=ProcessInteraction.query.filter_by(target_id=p.id).all(),
                           outgoing=ProcessInteraction.query.filter_by(source_id=p.id).all(),
                           flows=att_svc.get_for(FLOW_FILE, p.id),
                           attachments=att_svc.get_for("qmsprocess", p.id))


@bp.route("/processus/nouveau", methods=["GET", "POST"])
@editor_required
def process_create():
    return _process_form(None)


@bp.route("/processus/<int:pid>/modifier", methods=["GET", "POST"])
@editor_required
def process_edit(pid):
    p = db.session.get(QmsProcess, pid) or abort(404)
    if not scope.own_process(p):
        abort(403)
    return _process_form(p)


def _process_form(p):
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Le nom du processus est obligatoire.", "danger")
        else:
            if p is None:
                p = QmsProcess(ref=next_ref(QmsProcess, "PRC", width=2, yearly=False))
                db.session.add(p)
            p.name = name
            for f in ("purpose", "inputs", "outputs", "beneficiaries", "resources", "activities", "notes",
                      "norm_refs", "hr_resources", "tech_resources", "financial_resources"):
                setattr(p, f, (request.form.get(f) or "").strip() or None)
            p.process_type = ProcessType(request.form.get("process_type", "REALISATION"))
            p.status = QmsProcessStatus(request.form.get("status", "ACTIF"))
            p.pilot_id = request.form.get("pilot_id", type=int) or None
            if not scope.own_process(p):
                db.session.rollback()
                flash("En tant que contributeur, vous ne gérez que les processus dont vous êtes le pilote : "
                      "désignez-vous comme pilote ou demandez au RSSI.", "danger")
                return redirect(request.url)
            p.sort_order = request.form.get("sort_order", type=int) or 0
            p.last_review = _date(request.form.get("last_review"))
            p.next_review = _date(request.form.get("next_review")) or (
                date(p.last_review.year + 1, p.last_review.month, min(p.last_review.day, 28)) if p.last_review else None)
            ids = _ids("indicator_ids")
            p.indicators = Indicator.query.filter(Indicator.id.in_(ids)).all() if ids else []
            ids = _ids("risk_ids")
            p.risks = Risk.query.filter(Risk.id.in_(ids)).all() if ids else []
            ids = _ids("document_ids")
            p.documents = Document.query.filter(Document.id.in_(ids)).all() if ids else []
            db.session.flush()
            ids = {i for i in _ids("next_ids") if i != p.id}
            ids = {x.id for x in QmsProcess.query.filter(QmsProcess.id.in_(ids)).all()} if ids else set()
            for it in ProcessInteraction.query.filter_by(source_id=p.id).all():
                if it.target_id not in ids:
                    db.session.delete(it)                # interaction retirée
                ids.discard(it.target_id)                # conservée avec son élément échangé
            for tid in ids:
                db.session.add(ProcessInteraction(source_id=p.id, target_id=tid))
            db.session.commit()
            flash(f"Processus {p.ref} enregistré.", "success")
            return redirect(url_for("quality.process_detail", pid=p.id))
    others = [x for x in QmsProcess.query.order_by(QmsProcess.ref).all() if p is None or x.id != p.id]
    return render_template("quality/process_form.html", p=p, users=_users(), ProcessType=ProcessType,
                           QmsProcessStatus=QmsProcessStatus, others=others,
                           indicators=Indicator.query.order_by(Indicator.ref).all(),
                           risks=risk_choices("QUALITE"), documents=Document.query.order_by(Document.ref).all())


# --- Interactions décrites (3.27) ----------------------------------------------
@bp.route("/processus/interactions", methods=["POST"])
@editor_required
def interaction_add():
    src, tgt = (db.session.get(QmsProcess, request.form.get(k, type=int) or 0) for k in ("source_id", "target_id"))
    element = (request.form.get("element") or "").strip()[:300] or None
    if src is None or tgt is None or src.id == tgt.id:
        flash("Choisissez deux processus différents.", "danger")
    elif not (scope.own_process(src) or scope.own_process(tgt)):
        flash("Vous ne pouvez décrire que les interactions de vos propres processus.", "danger")
    else:
        it = ProcessInteraction.query.filter_by(source_id=src.id, target_id=tgt.id).first()
        if it is None:
            db.session.add(ProcessInteraction(source_id=src.id, target_id=tgt.id, element=element,
                                              notes=(request.form.get("notes") or "").strip()[:500] or None))
            flash(f"Interaction {src.ref} → {tgt.ref} ajoutée.", "success")
        else:
            it.element = element or it.element
            flash(f"Interaction {src.ref} → {tgt.ref} mise à jour.", "success")
        db.session.commit()
    return redirect(request.form.get("next") or url_for("quality.index") + "#interactions")


@bp.route("/processus/interactions/<int:iid>/supprimer", methods=["POST"])
@editor_required
def interaction_delete(iid):
    it = db.session.get(ProcessInteraction, iid) or abort(404)
    if not (scope.own_process(it.source) or scope.own_process(it.target)):
        abort(403)
    db.session.delete(it)
    db.session.commit()
    flash("Interaction supprimée.", "success")
    return redirect(request.form.get("next") or url_for("quality.index") + "#interactions")


# --- Cartographie et logigrammes déposés (3.27) -------------------------------------------
def _own_file(att_id, kind):
    from app.models import Attachment
    from app.services.tenancy import current_org_id
    att = db.session.get(Attachment, att_id)
    if att is None or att.entity_type != kind:
        abort(404)
    if kind == MAP_FILE and att.entity_id != current_org_id():
        abort(404)
    if kind == FLOW_FILE and db.session.get(QmsProcess, att.entity_id) is None:
        abort(404)
    return att


def _upload(kind, entity_id, back):
    from app.services.audit_trail import log_event
    f = request.files.get("file")
    ext = (f.filename.rsplit(".", 1)[-1].lower() if f and "." in (f.filename or "") else "")
    if f and f.filename and ext not in SCHEMA_EXT:
        flash("Schéma attendu : image (PNG, JPG, SVG), PDF, Visio, PowerPoint, Word, Excel, draw.io ou BPMN.", "danger")
        return redirect(back)
    att, msg = att_svc.save_upload(f, kind, entity_id, current_user)
    if att:
        log_event("create", f"{'Cartographie des processus' if kind == MAP_FILE else 'Logigramme'} déposé(e) : {att.filename}")
    flash(("Cartographie enregistrée." if kind == MAP_FILE else "Logigramme enregistré.") if att else msg,
          "success" if att else "danger")
    return redirect(back)


@bp.route("/processus/cartographie", methods=["POST"])
@editor_required
def map_upload():
    from app.services.tenancy import current_org_id
    if scope.scoped():
        abort(403)
    return _upload(MAP_FILE, current_org_id(), url_for("quality.index") + "#cartographie")


@bp.route("/processus/<int:pid>/logigramme", methods=["POST"])
@editor_required
def flow_upload(pid):
    p = db.session.get(QmsProcess, pid) or abort(404)
    if not scope.own_process(p):
        abort(403)
    return _upload(FLOW_FILE, p.id, url_for("quality.process_detail", pid=p.id) + "#logigramme")


@bp.route("/schema/<kind>/<int:att_id>/apercu")
@login_required
def schema_preview(kind, att_id):
    """Image ou PDF affiché dans la page, jamais exécutable (en-têtes restrictifs)."""
    import io
    if kind not in (MAP_FILE, FLOW_FILE):
        abort(404)
    att = _own_file(att_id, kind)
    if att.ext not in IMAGE_EXT | {"pdf"}:
        abort(404)
    try:
        data = att_svc.read_bytes(att)
    except Exception:  # noqa: BLE001
        abort(404)
    mime = {"svg": "image/svg+xml", "pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "png": "image/png", "gif": "image/gif", "webp": "image/webp"}[att.ext]
    resp = send_file(io.BytesIO(data), mimetype=mime, download_name=att.filename, as_attachment=False)
    if att.ext != "pdf":
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


@bp.route("/schema/<kind>/<int:att_id>/supprimer", methods=["POST"])
@editor_required
def schema_delete(kind, att_id):
    if kind not in (MAP_FILE, FLOW_FILE):
        abort(404)
    att = _own_file(att_id, kind)
    if scope.scoped() and (kind == MAP_FILE or not scope.own_process(db.session.get(QmsProcess, att.entity_id))):
        abort(403)
    back = (url_for("quality.index") + "#cartographie" if kind == MAP_FILE
            else url_for("quality.process_detail", pid=att.entity_id) + "#logigramme")
    att_svc.delete_attachment(att)
    flash("Schéma supprimé.", "success")
    return redirect(back)


# --- Satisfaction client ------------------------------------------------------
@bp.route("/satisfaction")
@login_required
@norm_required
def surveys():
    items = CustomerSurvey.query.order_by(CustomerSurvey.conducted_on.desc().nullslast(), CustomerSurvey.id.desc()).all()
    scored = [s for s in items if s.score is not None and s.conducted_on]
    last = scored[0] if scored else None
    prev = scored[1] if len(scored) > 1 else None
    stats = {"count": len(items), "last": last, "trend": (last.score - prev.score) if last and prev else None,
             "below": sum(s.below_target for s in items)}
    return render_template("quality/surveys.html", items=items, stats=stats)


@bp.route("/satisfaction/nouvelle", methods=["GET", "POST"])
@editor_required
@norm_required
def survey_create():
    return _survey_form(None)


@bp.route("/satisfaction/<int:sid>", methods=["GET", "POST"])
@editor_required
@norm_required
def survey_edit(sid):
    return _survey_form(db.session.get(CustomerSurvey, sid) or abort(404))


def _survey_form(s):
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("L'intitulé est obligatoire.", "danger")
        else:
            if s is None:
                s = CustomerSurvey(ref=next_ref(CustomerSurvey, "SAT", width=2))
                db.session.add(s)
            s.title = title
            for f in ("scope", "strengths", "improvements", "actions"):
                setattr(s, f, (request.form.get(f) or "").strip() or None)
            s.method = SurveyMethod(request.form.get("method", "ENQUETE"))
            s.conducted_on = _date(request.form.get("conducted_on"))
            s.respondents = request.form.get("respondents", type=int)
            s.score = _float(request.form.get("score"))
            s.target = _float(request.form.get("target"))
            s.owner_id = request.form.get("owner_id", type=int) or None
            db.session.commit()
            flash(f"Mesure {s.ref} enregistrée." + (" Résultat sous l'objectif : prévoyez des actions." if s.below_target else ""),
                  "warning" if s.below_target else "success")
            return redirect(url_for("quality.surveys"))
    return render_template("quality/survey_form.html", s=s, users=_users(), SurveyMethod=SurveyMethod)


# --- Réclamations clients -------------------------------------------------------
@bp.route("/reclamations")
@login_required
@norm_required
def complaints():
    f_open = request.args.get("ouvertes", "1")
    items = Complaint.query.order_by(Complaint.received_on.desc(), Complaint.id.desc()).all()
    allc = list(items)
    if f_open == "1":
        items = [c for c in items if not c.status.closed]
    year = date.today().year
    closed = [c for c in allc if c.status.closed]
    stats = {"open": sum(not c.status.closed for c in allc), "overdue": sum(c.overdue for c in allc),
             "year": sum(c.received_on.year == year for c in allc if c.received_on),
             "justified": sum(bool(c.justified) for c in closed), "closed": len(closed)}
    return render_template("quality/complaints.html", items=items, stats=stats, f_open=f_open)


@bp.route("/reclamations/nouvelle", methods=["GET", "POST"])
@editor_required
@norm_required
def complaint_create():
    return _complaint_form(None)


@bp.route("/reclamations/<int:cid>", methods=["GET", "POST"])
@editor_required
@norm_required
def complaint_edit(cid):
    return _complaint_form(db.session.get(Complaint, cid) or abort(404))


def _complaint_form(c):
    if request.method == "POST":
        customer = (request.form.get("customer") or "").strip()
        if not customer:
            flash("Indiquez le client.", "danger")
        else:
            if c is None:
                c = Complaint(ref=next_ref(Complaint, "REC", width=4))
                db.session.add(c)
            c.customer = customer[:200]
            c.channel = (request.form.get("channel") or "").strip()[:120] or None
            c.product = (request.form.get("product") or "").strip()[:300] or None
            for f in ("description", "analysis", "response"):
                setattr(c, f, (request.form.get(f) or "").strip() or None)
            c.received_on = _date(request.form.get("received_on")) or c.received_on or date.today()
            c.due_on = _date(request.form.get("due_on")) or c.default_due(c.received_on)
            c.severity = ComplaintSeverity(request.form.get("severity", "MINEURE"))
            c.status = ComplaintStatus(request.form.get("status", "RECUE"))
            c.justified = _tri(request.form.get("justified"))
            c.customer_satisfied = _tri(request.form.get("customer_satisfied"))
            c.nonconformity_id = request.form.get("nonconformity_id", type=int) or None
            c.owner_id = request.form.get("owner_id", type=int) or None
            c.closed_on = (_date(request.form.get("closed_on")) or c.closed_on or date.today()) if c.status.closed else None
            db.session.commit()
            flash(f"Réclamation {c.ref} enregistrée." + (f" Réponse attendue avant le {c.due_on:%d/%m/%Y}."
                                                         if not c.status.closed else ""), "success")
            return redirect(url_for("quality.complaint_edit", cid=c.id))
    return render_template("quality/complaint_form.html", c=c, users=_users(), ComplaintStatus=ComplaintStatus,
                           ComplaintSeverity=ComplaintSeverity, days=Complaint.RESPONSE_DAYS,
                           ncs=NonConformity.query.order_by(NonConformity.id.desc()).limit(300).all())
