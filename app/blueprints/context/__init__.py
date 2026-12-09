"""Contexte de l'organisme : périmètre du SMSI (4.3), enjeux (4.1),
parties intéressées et leurs exigences (4.2)."""
import re

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, send_file
from flask_login import login_required, current_user

from app.extensions import db
from app.models import (ContextIssue, InterestedParty, Risk, IssueKind, IssueCategory,
                        PartyCategory, StrategicAxis, ScopeInterface, AxisKind, InterfaceRelation, InterfaceNature,
                        InterfaceCriticality, MonitoringFrequency, Supplier, Document)
from app.services import settings as settings_svc
from app.services.access import editor_required, rssi_required
from app.services.audit_trail import log_event
from app.services.refs import next_ref

bp = Blueprint("context", __name__, url_prefix="/contexte")

SCOPE_FIELDS = [
    ("scope_statement", "Énoncé du périmètre"),
    ("scope_included", "Inclus : activités, processus, sites, systèmes"),
    ("scope_excluded", "Exclusions et justifications"),
    ("scope_interfaces", "Interfaces et dépendances : précisions complémentaires"),
]

ORG_CHART = "organigramme"          # pièces jointes : entity_type, entity_id = organisation
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg"}


def scope():
    return {k: settings_svc.get(k, "", inherit=False) for k, _ in SCOPE_FIELDS}


@bp.route("/")
@login_required
def index():
    from app.services import attachments as att_svc
    from app.services.tenancy import current_org_id
    from app.services import frameworks as fw_svc
    active = fw_svc.active()
    f_norm = request.args.get("norme")
    if f_norm not in {f.code for f in active}:
        f_norm = None
    issues = ContextIssue.query.order_by(ContextIssue.kind, ContextIssue.ref).all()
    parties = InterestedParty.query.order_by(InterestedParty.ref).all()
    fw_issues, fw_parties = fw_svc.codes_map(ContextIssue), fw_svc.codes_map(InterestedParty)
    n_all = (len(issues), len(parties))
    issues = fw_svc.filter_by_code(issues, f_norm, fw_issues)
    parties = fw_svc.filter_by_code(parties, f_norm, fw_parties)
    axes = StrategicAxis.query.order_by(StrategicAxis.kind, StrategicAxis.ref).all()
    interfaces = ScopeInterface.query.order_by(ScopeInterface.ref).all()
    charts = sorted(att_svc.get_for(ORG_CHART, current_org_id()), key=lambda a: a.uploaded_at, reverse=True)
    return render_template("context/index.html", scope=scope(), fields=SCOPE_FIELDS, issues=issues,
                           parties=parties, scope_date=settings_svc.get("scope_updated", "", inherit=False),
                           axes=axes, interfaces=interfaces, charts=charts, image_ext=IMAGE_EXT,
                           fw_list=active, f_norm=f_norm, fw_issues=fw_issues, fw_parties=fw_parties, n_all=n_all,
                           fw_names={f.code: f.short_name for f in active},
                           can_scope=current_user.role.value == "RSSI" and not current_user.is_readonly)


@bp.route("/perimetre", methods=["GET", "POST"])
@rssi_required
def edit_scope():
    if request.method == "POST":
        from datetime import date
        old = scope()
        new = {k: (request.form.get(k) or "").strip() for k, _ in SCOPE_FIELDS}
        changes = {k: [old[k] or None, new[k] or None] for k in new if old[k] != new[k]}
        if changes:
            new["scope_updated"] = date.today().isoformat()
            settings_svc.set_many(new)
            log_event("update", "Périmètre du SMSI modifié (4.3)",
                      changes={k: [(v[0] or "")[:300] or None, (v[1] or "")[:300] or None] for k, v in changes.items()})
        flash("Périmètre enregistré.", "success")
        return redirect(url_for("context.index"))
    return render_template("context/scope_form.html", scope=scope(), fields=SCOPE_FIELDS)


# --- Enjeux (4.1) ------------------------------------------------------------
@bp.route("/enjeux/nouveau", methods=["GET", "POST"])
@editor_required
def create_issue():
    return _issue_form(None)


@bp.route("/enjeux/<int:issue_id>", methods=["GET", "POST"])
@editor_required
def edit_issue(issue_id):
    return _issue_form(db.session.get(ContextIssue, issue_id) or abort(404))


def _issue_form(i):
    from app.services.risk_links import risk_choices
    risks = risk_choices()
    axes = StrategicAxis.query.order_by(StrategicAxis.kind, StrategicAxis.ref).all()
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("L'intitulé de l'enjeu est obligatoire.", "danger")
        else:
            if i is None:
                i = ContextIssue(ref=next_ref(ContextIssue, "ENJ", width=3, yearly=False))
                db.session.add(i)
            i.title = title
            i.kind = IssueKind(request.form.get("kind", "EXTERNE"))
            i.category = IssueCategory(request.form.get("category", "ORGANISATIONNEL"))
            i.description = request.form.get("description")
            i.effect = request.form.get("effect")
            i.response = request.form.get("response")
            i.active = bool(request.form.get("active"))
            ids = request.form.getlist("risks", type=int)
            i.risks = Risk.query.filter(Risk.id.in_(ids)).all() if ids else []
            ax = request.form.getlist("axes", type=int)
            i.axes = StrategicAxis.query.filter(StrategicAxis.id.in_(ax)).all() if ax else []
            db.session.flush()
            from app.services import frameworks as fw_svc
            fw_svc.links_from_form(i, request.form)
            db.session.commit()
            flash(f"Enjeu {i.ref} enregistré.", "success")
            if request.form.get("then") == "risque":      # « Enregistrer et créer un risque »
                return redirect(url_for("risks.create", enjeu=i.id))
            return redirect(url_for("context.index") + "#enjeux")
    return render_template("context/issue_form.html", i=i, risks=risks, axes=axes, AxisKind=AxisKind,
                           IssueKind=IssueKind, IssueCategory=IssueCategory)


# --- Parties intéressées (4.2) -------------------------------------------------
@bp.route("/parties/nouvelle", methods=["GET", "POST"])
@editor_required
def create_party():
    return _party_form(None)


@bp.route("/parties/<int:party_id>", methods=["GET", "POST"])
@editor_required
def edit_party(party_id):
    return _party_form(db.session.get(InterestedParty, party_id) or abort(404))


def _party_form(p):
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Le nom de la partie intéressée est obligatoire.", "danger")
        else:
            if p is None:
                p = InterestedParty(ref=next_ref(InterestedParty, "PI", width=3, yearly=False))
                db.session.add(p)
            p.name = name
            p.category = PartyCategory(request.form.get("category", "CLIENT"))
            p.expectations = request.form.get("expectations")
            p.retained = bool(request.form.get("retained"))
            p.response = request.form.get("response")
            p.influence = min(max(request.form.get("influence", type=int) or 2, 1), 3)
            p.monitoring = (request.form.get("monitoring") or "").strip() or None
            mf = request.form.get("monitoring_frequency") or ""
            p.monitoring_frequency = MonitoringFrequency(mf) if mf in MonitoringFrequency.__members__ else None
            db.session.flush()
            from app.services import frameworks as fw_svc
            fw_svc.links_from_form(p, request.form)
            db.session.commit()
            flash(f"Partie intéressée {p.ref} enregistrée.", "success")
            return redirect(url_for("context.index") + "#parties")
    return render_template("context/party_form.html", p=p, PartyCategory=PartyCategory,
                           MonitoringFrequency=MonitoringFrequency)


# --- Orientations stratégiques et axes de la politique (3.22) ----------------------
def _next_axis_ref(kind):
    prefix = "OS" if kind == AxisKind.ORIENTATION else "AX"
    nums = [int(m.group(1)) for (ref,) in db.session.query(StrategicAxis.ref).all()
            if (m := re.fullmatch(prefix + r"-(\d+)", ref or ""))]
    return f"{prefix}-{max(nums, default=0) + 1:02d}"


@bp.route("/orientations/nouvelle", methods=["GET", "POST"])
@rssi_required
def create_axis():
    return _axis_form(None)


@bp.route("/orientations/<int:axis_id>", methods=["GET", "POST"])
@rssi_required
def edit_axis(axis_id):
    return _axis_form(db.session.get(StrategicAxis, axis_id) or abort(404))


def _axis_form(a):
    docs = Document.query.order_by(Document.ref).all()
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        kind = request.form.get("kind") or "ORIENTATION"
        kind = AxisKind(kind) if kind in AxisKind.__members__ else AxisKind.ORIENTATION
        if not title:
            flash("L'intitulé est obligatoire.", "danger")
        else:
            if a is None:
                a = StrategicAxis(ref=_next_axis_ref(kind), kind=kind)
                db.session.add(a)
            elif a.kind != kind:
                a.kind, a.ref = kind, _next_axis_ref(kind)
            a.title = title[:300]
            a.description = (request.form.get("description") or "").strip() or None
            a.document_id = request.form.get("document_id", type=int) or None
            a.active = bool(request.form.get("active"))
            db.session.commit()
            flash(f"{a.kind.label} {a.ref} enregistrée.", "success")
            return redirect(url_for("context.index") + "#orientations")
    return render_template("context/axis_form.html", a=a, docs=docs, AxisKind=AxisKind,
                           kind=request.args.get("type", "ORIENTATION"))


@bp.route("/orientations/<int:axis_id>/supprimer", methods=["POST"])
@rssi_required
def delete_axis(axis_id):
    a = db.session.get(StrategicAxis, axis_id) or abort(404)
    ref, n = a.ref, len(a.issues)
    db.session.delete(a)
    db.session.commit()
    flash(f"{ref} supprimé" + (f" (retiré de {n} enjeu(x))." if n else "."), "success")
    return redirect(url_for("context.index") + "#orientations")


# --- Interfaces et dépendances du périmètre (4.3 c, 3.22) ----------------------------
def _next_interface_ref():
    nums = [int(m.group(1)) for (ref,) in db.session.query(ScopeInterface.ref).all()
            if (m := re.fullmatch(r"INT-(\d+)", ref or ""))]
    return f"INT-{max(nums, default=0) + 1:02d}"


@bp.route("/interfaces/nouvelle", methods=["GET", "POST"])
@rssi_required
def create_interface():
    return _interface_form(None)


@bp.route("/interfaces/<int:itf_id>", methods=["GET", "POST"])
@rssi_required
def edit_interface(itf_id):
    return _interface_form(db.session.get(ScopeInterface, itf_id) or abort(404))


def _choice(enum_cls, value, default):
    return enum_cls(value) if value in enum_cls.__members__ else default


def _interface_form(it):
    parties = InterestedParty.query.order_by(InterestedParty.ref).all()
    suppliers = Supplier.query.order_by(Supplier.name).all()
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Le nom de l'interface est obligatoire.", "danger")
        else:
            if it is None:
                it = ScopeInterface(ref=_next_interface_ref())
                db.session.add(it)
            f = request.form
            it.name = name[:300]
            it.relation = _choice(InterfaceRelation, f.get("relation"), InterfaceRelation.AUTRE)
            it.nature = _choice(InterfaceNature, f.get("nature"), InterfaceNature.EXTERNE)
            it.criticality = _choice(InterfaceCriticality, f.get("criticality"), InterfaceCriticality.MOYENNE)
            it.exchange = (f.get("exchange") or "").strip()[:500] or None
            it.notes = (f.get("notes") or "").strip() or None
            it.party_id = f.get("party_id", type=int) or None
            it.supplier_id = f.get("supplier_id", type=int) or None
            db.session.commit()
            flash(f"Interface {it.ref} enregistrée.", "success")
            if f.get("then") == "autre":
                return redirect(url_for("context.create_interface"))
            return redirect(url_for("context.index") + "#interfaces")
    return render_template("context/interface_form.html", it=it, parties=parties, suppliers=suppliers,
                           InterfaceRelation=InterfaceRelation, InterfaceNature=InterfaceNature,
                           InterfaceCriticality=InterfaceCriticality)


@bp.route("/interfaces/<int:itf_id>/supprimer", methods=["POST"])
@rssi_required
def delete_interface(itf_id):
    it = db.session.get(ScopeInterface, itf_id) or abort(404)
    ref = it.ref
    db.session.delete(it)
    db.session.commit()
    flash(f"Interface {ref} supprimée.", "success")
    return redirect(url_for("context.index") + "#interfaces")


# --- Organigramme (3.22) ---------------------------------------------------------------
@bp.route("/organigramme", methods=["POST"])
@rssi_required
def upload_chart():
    from app.services import attachments as att_svc
    from app.services.tenancy import current_org_id
    f = request.files.get("file")
    ext = (f.filename.rsplit(".", 1)[-1].lower() if f and "." in (f.filename or "") else "")
    if f and f.filename and ext not in IMAGE_EXT | {"pdf", "vsdx", "pptx", "ppt", "docx", "xlsx"}:
        flash("Organigramme : image (PNG, JPG, SVG...), PDF, Visio ou document Office attendu.", "danger")
    else:
        att, msg = att_svc.save_upload(f, ORG_CHART, current_org_id(), current_user)
        if att:
            log_event("create", f"Organigramme déposé : {att.filename}")
        flash("Organigramme enregistré." if att else msg, "success" if att else "danger")
    return redirect(url_for("context.index") + "#organigramme")


@bp.route("/organigramme/<int:att_id>/apercu")
@login_required
def chart_preview(att_id):
    """Affichage dans la page (image ou PDF), jamais exécutable : en-têtes restrictifs."""
    import io
    from app.models import Attachment
    from app.services import attachments as att_svc
    from app.services.tenancy import current_org_id
    att = db.session.get(Attachment, att_id)
    if att is None or att.entity_type != ORG_CHART or att.entity_id != current_org_id() \
            or att.ext not in IMAGE_EXT | {"pdf"}:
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


@bp.route("/organigramme/<int:att_id>/supprimer", methods=["POST"])
@rssi_required
def delete_chart(att_id):
    from app.models import Attachment
    from app.services import attachments as att_svc
    from app.services.tenancy import current_org_id
    att = db.session.get(Attachment, att_id)
    if att is None or att.entity_type != ORG_CHART or att.entity_id != current_org_id():
        abort(404)
    name = att.filename
    att_svc.delete_attachment(att)
    log_event("delete", f"Organigramme supprimé : {name}")
    flash("Organigramme supprimé.", "success")
    return redirect(url_for("context.index") + "#organigramme")
