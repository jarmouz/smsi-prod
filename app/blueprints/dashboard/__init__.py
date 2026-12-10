"""Tableau de bord du système de management intégré (3.9).

Vue d'ensemble multi-normes : préparation à la certification par norme (mise en œuvre et
preuves), points à traiter tous modules confondus, risques (matrice, priorités, plan de
traitement), pilotage (indicateurs, objectifs, fournisseurs, exigences) et tâches de
l'utilisateur. Calculs : app/services/readiness.py et governance.summary().
Graphiques de pilotage et tendances sur 12 mois (3.28) : app/services/dashboard_charts.py.
"""
from datetime import date

from flask import Blueprint, render_template
from flask_login import login_required, current_user

from app.models import (ManagementReview, Incident, IncidentStatus, CorrectiveAction, ReviewAction, RiskAction, Audit,
                        Objective)
from app.models.enums import AuditStatus, ReviewStatus, ObjectiveStatus

bp = Blueprint("dashboard", __name__)


@bp.route("/tableau-de-bord")
@login_required
def home():
    from app.services import governance, readiness, reminders, dashboard_charts
    pilot = governance.summary()
    cards = readiness.norm_cards()
    risk = readiness.risk_summary()
    attention = readiness.attention(pilot)

    # actions en retard, tous plans confondus (correctives, revue de direction, traitement des risques)
    late = {"correctives": sum(a.is_overdue for a in CorrectiveAction.query.all()),
            "revue": sum(a.is_overdue for a in ReviewAction.query.all()),
            "traitement": sum(a.is_overdue for a in RiskAction.query.all())}

    my_tasks = [(title, items) for title, items in reminders.collect(current_user) if items]
    next_review = (ManagementReview.query.filter(ManagementReview.review_date >= date.today())
                   .order_by(ManagementReview.review_date).first())
    return render_template(
        "dashboard/home.html", cards=cards, overall=readiness.overall(cards), risk=risk, attention=attention,
        pilot=pilot, late=late, late_total=sum(late.values()),
        open_incidents=Incident.query.filter(Incident.status != IncidentStatus.CLOTURE).count(),
        my_tasks=my_tasks, my_tasks_n=sum(len(i) for _, i in my_tasks), next_review=next_review,
        charts={"pilotage": dashboard_charts.pilotage(), "tendances": dashboard_charts.tendances()},
    )


@bp.route("/direction")
@login_required
def direction():
    """Vue direction (3.29) : avancement du système de management en une page, pour la direction (9.3, 5.1)."""
    from app.services import governance, readiness, dashboard_charts
    pilot = governance.summary()
    cards = readiness.norm_cards()
    risk = readiness.risk_summary()
    today = date.today()
    for c in cards:
        c["days_left"] = (c["target"] - today).days if c.get("target") and not c.get("certified_on") else None
    objectives = []
    for o in Objective.query.order_by(Objective.ref).all():
        kpis = [k for k in o.indicators if k.active]
        objectives.append({"o": o, "kpis": kpis, "ok": sum(k.state == "ok" for k in kpis),
                           "alert": sum(k.state == "alerte" for k in kpis),
                           "off": sum(k.state == "hors_cible" for k in kpis),
                           "none": sum(k.state is None for k in kpis)})
    late = {"correctives": sum(a.is_overdue for a in CorrectiveAction.query.all()),
            "revue": sum(a.is_overdue for a in ReviewAction.query.all()),
            "traitement": sum(a.is_overdue for a in RiskAction.query.all())}
    next_review = (ManagementReview.query.filter(ManagementReview.review_date >= today)
                   .order_by(ManagementReview.review_date).first())
    last_review = (ManagementReview.query.filter(ManagementReview.status == ReviewStatus.TENUE)
                   .order_by(ManagementReview.review_date.desc().nullslast()).first())
    review_actions = sorted((a for a in ReviewAction.query.all() if a.status.is_open),
                            key=lambda a: (not a.is_overdue, a.due_date or date.max))
    audits_next = (Audit.query.filter(Audit.status != AuditStatus.TERMINE)
                   .order_by(Audit.planned_date.asc().nullslast()).limit(4).all())
    audit_last = (Audit.query.filter(Audit.status == AuditStatus.TERMINE)
                  .order_by(Audit.planned_date.desc().nullslast()).first())
    return render_template(
        "dashboard/direction.html", cards=cards, overall=readiness.overall(cards), risk=risk, pilot=pilot,
        objectives=objectives, late=late, late_total=sum(late.values()), next_review=next_review,
        last_review=last_review, review_actions=review_actions, audits_next=audits_next, audit_last=audit_last,
        open_incidents=Incident.query.filter(Incident.status != IncidentStatus.CLOTURE).count(),
        P=dashboard_charts.pilotage(), T=dashboard_charts.tendances(), today=today,
    )
