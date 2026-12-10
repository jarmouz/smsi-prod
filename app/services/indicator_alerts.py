"""Mesures d'indicateurs et écarts (3.23).

- Chaque mesure recalcule la prochaine date de mesure selon la fréquence.
- Les personnes désignées pour analyser et évaluer l'indicateur (analystes) sont prévenues
  par e-mail de chaque mesure ; à défaut, le responsable de l'objectif, puis celui de la mesure.
- Une mesure hors de la cible (zone d'alerte ou hors cible) est un écart : son analyse est
  obligatoire (explication + suite donnée). Tant qu'elle manque, l'écart figure dans
  « Mes tâches » des analystes, les points à traiter du tableau de bord et les relances.
- Option d'organisation (Administration > Paramètres) : ouvrir automatiquement une
  non-conformité pour toute mesure hors cible.
"""
from datetime import datetime
from html import escape

from flask import current_app, url_for

from app.extensions import db
from app.models import Measurement, NonConformity, NcSource, NcSeverity, NcStatus, GapDecision, add_period

AUTO_NC_KEY = "indicator_auto_nc"
SKIP_DEFAULT = ".demo,.local,.test,.example,example.com"


def auto_nc_enabled():
    from app.services import settings as settings_svc
    return settings_svc.get_bool(AUTO_NC_KEY, False)


def is_gap(state):
    return state in ("alerte", "hors_cible")


def can_analyze(user, indicator):
    """Analyse d'un écart : contributeurs et RSSI, ou toute personne désignée comme analyste."""
    if not user.is_authenticated or user.is_readonly:
        return False
    from app.services import scope
    return scope.own_indicator(indicator, user) or user in indicator.analysts


def record(indicator, period, value, comment, decision, user):
    """Enregistre une mesure. Retourne (mesure, erreur). Une analyse saisie avec un écart
    doit préciser la suite donnée ; sans analyse, l'écart reste à analyser."""
    state = indicator.evaluate(value)
    gap = is_gap(state)
    comment = (comment or "").strip() or None
    dec = GapDecision(decision) if decision in GapDecision.__members__ else None
    if gap and comment and dec is None:
        return None, "Écart : précisez la suite donnée à l'analyse (ou laissez l'analyse vide pour la confier aux analystes)."
    if gap and dec is not None and not comment:
        return None, "Écart : l'analyse et l'explication de l'écart sont obligatoires avec la suite donnée."
    m = Measurement(indicator_id=indicator.id, period=period, value=value, comment=comment, recorded_by_id=user.id,
                    analysis_required=gap)
    db.session.add(m)
    if gap and comment and dec is not None:
        m.decision = dec
        if dec != GapDecision.NC:            # non-conformité : analyse close quand elle est ouverte
            m.analyzed_at, m.analyzed_by_id = datetime.utcnow(), user.id
    # prochaine date : à partir de la mesure la plus récente
    latest = max([x.period for x in indicator.measurements if x.period] + [period])
    if period >= latest:
        indicator.next_measure_on = add_period(period, indicator.frequency)
    db.session.flush()
    if state == "hors_cible" and auto_nc_enabled() and m.nonconformity_id is None:
        nc = open_nc(m, user, automatic=True)
        m.decision = m.decision or GapDecision.NC
        if m.comment:
            m.analyzed_at, m.analyzed_by_id = datetime.utcnow(), user.id
        db.session.flush()
        m._auto_nc = nc
    return m, None


def analyze(m, comment, decision, user):
    """Analyse d'un écart existant. Retourne une erreur ou None."""
    comment = (comment or "").strip()
    if not comment:
        return "L'analyse et l'explication de l'écart sont obligatoires."
    if decision not in GapDecision.__members__:
        return "Précisez la suite donnée à l'écart."
    m.comment, m.decision = comment, GapDecision(decision)
    if m.decision != GapDecision.NC or m.nonconformity_id:
        m.analyzed_at, m.analyzed_by_id = datetime.utcnow(), user.id
    return None


def nc_draft_fields(m):
    i = m.indicator
    return dict(source=NcSource.SURVEILLANCE, severity=NcSeverity.MINEURE,
                title=f"Indicateur {i.ref} hors cible : {i.name}"[:300],
                description=(f"Mesure du {m.period:%d/%m/%Y} : {i.fmt(m.value)} pour une cible de {i.fmt(i.target)}"
                             + (f" (seuil d'alerte {i.fmt(i.alert)})" if i.alert is not None else "") + "."
                             + (f"\nAnalyse de l'écart : {m.comment}" if m.comment else "")),
                control_id=i.control_id, detected_at=m.period)


def open_nc(m, user, automatic=False):
    """Non-conformité créée et reliée à la mesure (bouton « Ouvrir une non-conformité » ou option automatique)."""
    from app.services.refs import next_ref
    from app.services.audit_trail import log_event
    i = m.indicator
    owner = (i.analysts[0] if i.analysts else None) or (i.objective.owner if i.objective else None) or i.owner
    nc = NonConformity(ref=next_ref(NonConformity, "NC", width=3), status=NcStatus.OUVERTE,
                       detected_by="Surveillance automatique de l'indicateur" if automatic else user.name,
                       owner_id=owner.id if owner else None, **nc_draft_fields(m))
    db.session.add(nc)
    db.session.flush()
    link_nc(m, nc, user)
    log_event("create", f"Non-conformité {'ouverte automatiquement' if automatic else 'ouverte'} pour l'écart "
                        f"de l'indicateur {i.ref} ({i.fmt(m.value)})", entity=nc)
    return nc


def link_nc(m, nc, user):
    m.nonconformity_id = nc.id
    m.decision = GapDecision.NC
    if m.comment and m.analyzed_at is None:
        m.analyzed_at, m.analyzed_by_id = datetime.utcnow(), user.id


# --- Notifications ------------------------------------------------------------------
def _skip(email):
    doms = (current_app.config.get("NOTIFY_SKIP_DOMAINS") or SKIP_DEFAULT).split(",")
    e = (email or "").lower()
    return not e or any(d.strip() and e.endswith(d.strip().lower()) for d in doms)


def notify(m, recorder):
    """Prévient les analystes (ou, à défaut, les responsables) d'une nouvelle mesure. Retourne les destinataires."""
    from app.services import mailer, settings as settings_svc
    from app.services.audit_trail import log_event
    i = m.indicator
    state = m.state
    people = [u for u in i.gap_recipients() if u.id != recorder.id or is_gap(state)]
    if not people:
        return []
    base = settings_svc.get_base_url()
    link = base + url_for("objectives.indicator", ind_id=i.id)
    label = {"ok": "dans la cible", "alerte": "en zone d'alerte", "hors_cible": "hors cible"}.get(state, "")
    subject = (f"[Écart à analyser] {i.ref} {i.name}" if is_gap(state) else f"Nouvelle mesure : {i.ref} {i.name}")[:180]
    nc = getattr(m, "_auto_nc", None)
    body = (f'<div style="font-family:Montserrat,Arial,sans-serif;max-width:600px;color:#1F2937;">'
            f'<h2 style="color:#1F3A8A;margin:0 0 6px;">{escape(i.ref)} - {escape(i.name)}</h2>'
            f'<p style="font-size:14px;">Mesure du {m.period:%d/%m/%Y} : <b>{escape(i.fmt(m.value))}</b> ({label}), '
            f'cible {"≥" if i.direction.value == "HAUSSE" else "≤"} {escape(i.fmt(i.target))}. '
            f'Saisie par {escape(recorder.name)}.</p>'
            + (f'<p style="font-size:14px;color:#B45309;"><b>Analyse requise :</b> expliquez l\'écart et décidez de la '
               f'suite (écart ponctuel, actions ou non-conformité).</p>' if m.gap_open else "")
            + (f'<p style="font-size:14px;">Non-conformité {escape(nc.ref)} ouverte automatiquement.</p>' if nc else "")
            + (f'<p style="font-size:14px;">Analyse : {escape(m.comment)}</p>' if m.comment else "")
            + f'<p><a href="{escape(link)}" style="color:#1E5BB8;">Ouvrir l\'indicateur dans Integra</a></p>'
            f'<p style="color:#5B6676;font-size:11.5px;">Vous recevez ce message en tant que personne chargée '
            f'd\'analyser et d\'évaluer cet indicateur{" (" + escape(i.analyst) + ")" if i.analyst else ""}.</p></div>')
    sent = []
    for u in people:
        if not _skip(u.email):
            mailer.send_email(u.email, subject, body)
            sent.append(u)
    log_event("workflow", f"Mesure {i.fmt(m.value)} ({label}) signalée à : " + ", ".join(u.name for u in people)
              + ("" if sent else " (aucun e-mail : adresses de démonstration)"), entity=i)
    return people


def open_gaps_for(user):
    """Écarts à analyser dont l'utilisateur est destinataire."""
    from app.models import Indicator
    out = []
    for i in Indicator.query.filter_by(active=True).all():
        gaps = i.open_gaps
        if gaps and (user in i.gap_recipients() or (user.role.value == "RSSI" and not i.gap_recipients())):
            out += gaps
    return out
