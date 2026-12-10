"""Objectifs de sécurité (6.2) et indicateurs de surveillance et de mesure (9.1)."""
from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user

from app.extensions import db
from app.models import (Objective, Indicator, Measurement, Control, User, ObjectiveStatus, Frequency, Direction,
                        GapDecision, add_period)
from app.services import indicator_alerts as gaps_svc
from app.services.access import editor_required
from app.services import scope
from app.services.refs import next_ref

from app.services import frameworks as fw_svc

bp = Blueprint("objectives", __name__, url_prefix="/objectifs")


def _date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _float(s):
    try:
        return float(str(s).replace(",", ".").strip())
    except (ValueError, TypeError):
        return None


def _users():
    return User.query.filter_by(is_active_flag=True).order_by(User.name).all()


@bp.route("/")
@login_required
def index():
    active = fw_svc.active()
    f_norm = request.args.get("norme")
    if f_norm not in {f.code for f in active}:
        f_norm = None
    fw_obj, fw_ind = fw_svc.codes_map(Objective), fw_svc.codes_map(Indicator)
    inherit = (lambda k: fw_obj.get(k.objective_id, set()))       # indicateur sans norme : celles de l'objectif
    objectives = fw_svc.filter_by_code(Objective.query.order_by(Objective.ref).all(), f_norm, fw_obj)
    orphans = fw_svc.filter_by_code(Indicator.query.filter(Indicator.objective_id.is_(None)).order_by(Indicator.ref).all(),
                                    f_norm, fw_ind)
    indicators = fw_svc.filter_by_code(Indicator.query.filter_by(active=True).all(), f_norm, fw_ind, inherit)
    shown = {k.id for k in indicators} | {k.id for k in orphans}
    open_gaps = sorted((m for i in indicators for m in i.open_gaps), key=lambda m: m.period, reverse=True)
    stats = {
        "gaps": len(open_gaps),
        "objectives": len(objectives),
        "reached": sum(o.status == ObjectiveStatus.ATTEINT for o in objectives),
        "off": sum(i.state == "hors_cible" for i in indicators),
        "due": sum(i.measurement_due for i in indicators),
        "indicators": len(indicators),
    }
    return render_template("objectives/index.html", objectives=objectives, orphans=orphans, stats=stats,
                           open_gaps=open_gaps, fw_list=active, f_norm=f_norm, fw_obj=fw_obj, fw_ind=fw_ind,
                           fw_names={f.code: f.short_name for f in active}, shown=shown,
                           ind_codes=lambda k: fw_ind.get(k.id) or fw_obj.get(k.objective_id, set()))


# --- Objectifs (6.2) -----------------------------------------------------------
@bp.route("/nouveau", methods=["GET", "POST"])
@editor_required
def create():
    return _objective_form(None)


@bp.route("/<int:obj_id>/modifier", methods=["GET", "POST"])
@editor_required
def edit(obj_id):
    o = db.session.get(Objective, obj_id) or abort(404)
    if not scope.own_objective(o):
        abort(403)
    return _objective_form(o)


def _objective_form(o):
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("L'intitulé de l'objectif est obligatoire.", "danger")
        else:
            if o is None:
                o = Objective(ref=next_ref(Objective, "OBJ", width=2))
                db.session.add(o)
            o.title = title
            for f in ("description", "actions", "resources", "evaluation"):
                setattr(o, f, request.form.get(f))
            o.owner_id = request.form.get("owner_id", type=int) or None
            if not scope.own_objective(o):
                db.session.rollback()
                flash("En tant que contributeur, vous ne gérez que les objectifs dont vous êtes responsable : "
                      "désignez-vous comme responsable ou demandez au RSSI.", "danger")
                return redirect(request.url)
            o.due_date = _date(request.form.get("due_date"))
            o.status = ObjectiveStatus(request.form.get("status", "EN_COURS"))
            db.session.flush()
            fw_svc.links_from_form(o, request.form)
            db.session.commit()
            flash(f"Objectif {o.ref} enregistré.", "success")
            return redirect(url_for("objectives.index"))
    return render_template("objectives/objective_form.html", o=o, users=_users(), ObjectiveStatus=ObjectiveStatus)


# --- Indicateurs (9.1) -----------------------------------------------------------
@bp.route("/indicateurs/nouveau", methods=["GET", "POST"])
@editor_required
def create_indicator():
    return _indicator_form(None)


@bp.route("/indicateurs/<int:ind_id>/modifier", methods=["GET", "POST"])
@editor_required
def edit_indicator(ind_id):
    i = db.session.get(Indicator, ind_id) or abort(404)
    if not scope.own_indicator(i):
        abort(403)
    return _indicator_form(i)


def _indicator_form(i):
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        target = _float(request.form.get("target"))
        if not name or target is None:
            flash("Le nom et la cible de l'indicateur sont obligatoires.", "danger")
        else:
            alert = _float(request.form.get("alert"))
            direction = Direction(request.form.get("direction", "HAUSSE"))
            if alert is not None and ((direction == Direction.HAUSSE and alert > target) or
                                      (direction == Direction.BAISSE and alert < target)):
                flash("Le seuil d'alerte doit se situer entre la cible et les valeurs inacceptables.", "danger")
                return redirect(request.url)
            if i is None:
                i = Indicator(ref=next_ref(Indicator, "KPI", width=3, yearly=False), frequency=Frequency.MENSUELLE)
                db.session.add(i)
            i.name = name
            i.target, i.alert, i.direction = target, alert, direction
            i.unit = (request.form.get("unit") or "").strip()[:24] or None
            freq = request.form.get("frequency", "MENSUELLE")
            new_freq = Frequency(freq) if freq in Frequency.__members__ else Frequency.MENSUELLE
            nxt = _date(request.form.get("next_measure_on"))
            if i.id and new_freq != i.frequency and nxt == i.next_due:
                nxt = None                       # fréquence changée sans toucher la date : recalcul
            i.frequency = new_freq
            i.next_measure_on = nxt
            if i.next_measure_on is None and i.last:
                i.next_measure_on = add_period(i.last.period, i.frequency)
            i.method = request.form.get("method")
            i.analyst = (request.form.get("analyst") or "").strip() or None
            ids = request.form.getlist("analysts", type=int)
            i.analysts = User.query.filter(User.id.in_(ids), User.is_active_flag.is_(True)).all() if ids else []
            i.owner_id = request.form.get("owner_id", type=int) or None
            i.objective_id = request.form.get("objective_id", type=int) or None
            i.control_id = request.form.get("control_id", type=int) or None
            i.active = bool(request.form.get("active"))
            db.session.flush()
            if not scope.own_indicator(i):
                db.session.rollback()
                flash("En tant que contributeur, vous ne gérez que vos indicateurs : soyez-en le responsable ou "
                      "l'analyste, ou rattachez-le à l'un de vos objectifs ou processus.", "danger")
                return redirect(request.url)
            fw_svc.links_from_form(i, request.form)
            db.session.commit()
            flash(f"Indicateur {i.ref} enregistré.", "success")
            return redirect(url_for("objectives.indicator", ind_id=i.id))
    return render_template("objectives/indicator_form.html", i=i, users=_users(),
                           objectives=Objective.query.order_by(Objective.ref).all(),
                           controls=Control.of().order_by(Control.id).all(),
                           Frequency=Frequency, Direction=Direction,
                           preset_objective=request.args.get("objectif", type=int))


@bp.route("/indicateurs/<int:ind_id>")
@login_required
def indicator(ind_id):
    i = db.session.get(Indicator, ind_id) or abort(404)
    return render_template("objectives/indicator.html", i=i, GapDecision=GapDecision,
                           can_analyze=gaps_svc.can_analyze(current_user, i), auto_nc=gaps_svc.auto_nc_enabled())


@bp.route("/indicateurs/<int:ind_id>/mesure", methods=["POST"])
@editor_required
def add_measurement(ind_id):
    i = db.session.get(Indicator, ind_id) or abort(404)
    if not scope.own_indicator(i):
        abort(403)
    period = _date(request.form.get("period"))
    value = _float(request.form.get("value"))
    if period is None or value is None:
        flash("Indiquez la période et une valeur numérique.", "danger")
        return redirect(url_for("objectives.indicator", ind_id=i.id))
    comment = request.form.get("comment") or request.form.get("note")
    m, err = gaps_svc.record(i, period, value, comment, request.form.get("decision"), current_user)
    if err:
        db.session.rollback()
        flash(err, "danger")
        return redirect(url_for("objectives.indicator", ind_id=i.id))
    db.session.commit()
    people = gaps_svc.notify(m, current_user)
    db.session.commit()
    state = i.evaluate(value)
    msg = f"Mesure enregistrée : {i.fmt(value)}"
    if state == "ok":
        msg += " (cible atteinte)."
    elif m.gap_open:
        msg += (" : écart, analyse requise" + (f" ; {', '.join(u.name for u in people)} prévenu(s)" if people else "")
                + ".")
    else:
        msg += " : écart analysé (" + m.decision.label.lower() + ")."
    nc = getattr(m, "_auto_nc", None)
    if nc:
        msg += f" Non-conformité {nc.ref} ouverte automatiquement."
    flash(msg, "success" if state == "ok" else "warning")
    if m.decision == GapDecision.NC and not m.nonconformity_id:
        return redirect(url_for("nonconformities.create", indicateur=i.id, mesure=m.id))
    return redirect(url_for("objectives.indicator", ind_id=i.id) + ("#ecarts" if m.gap_open else ""))


@bp.route("/mesures/<int:m_id>/analyse", methods=["POST"])
@login_required
def analyze(m_id):
    """Analyse d'un écart : explication obligatoire et suite donnée."""
    m = db.session.get(Measurement, m_id) or abort(404)
    i = m.indicator
    if not gaps_svc.can_analyze(current_user, i):
        abort(403)
    err = gaps_svc.analyze(m, request.form.get("comment"), request.form.get("decision"), current_user)
    if err:
        flash(err, "danger")
        return redirect(url_for("objectives.indicator", ind_id=i.id) + "#ecarts")
    from app.services.audit_trail import log_event
    log_event("workflow", f"Écart du {m.period:%d/%m/%Y} analysé : {m.decision.label}. {m.comment}", entity=i)
    db.session.commit()
    if m.decision == GapDecision.NC and not m.nonconformity_id:
        if current_user.can_edit:
            flash("Analyse enregistrée : complétez la non-conformité, elle sera reliée à la mesure.", "warning")
            return redirect(url_for("nonconformities.create", indicateur=i.id, mesure=m.id))
        flash("Analyse enregistrée : un contributeur ou le RSSI doit ouvrir la non-conformité.", "warning")
    else:
        flash("Écart analysé.", "success")
    return redirect(url_for("objectives.indicator", ind_id=i.id))


@bp.route("/mesures/<int:m_id>/supprimer", methods=["POST"])
@editor_required
def delete_measurement(m_id):
    m = db.session.get(Measurement, m_id) or abort(404)
    if not scope.own_indicator(m.indicator):
        abort(403)
    ind_id = m.indicator_id
    db.session.delete(m)
    db.session.commit()
    flash("Mesure supprimée (tracée dans le journal d'activité).", "success")
    return redirect(url_for("objectives.indicator", ind_id=ind_id))
