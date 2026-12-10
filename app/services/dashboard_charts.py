"""Graphiques du tableau de bord (3.28) : données et géométrie SVG calculées côté serveur.

Aucun JavaScript ni bibliothèque externe : les gabarits dessinent des SVG et des barres HTML à partir
des dictionnaires produits ici. Chaque segment porte un libellé, une valeur et un lien vers la liste filtrée.

- pilotage() : indicateurs (anneau par état), objectifs, exigences légales, fournisseurs, indicateurs à surveiller ;
- tendances() : non-conformités ouvertes / clôturées et incidents par gravité sur 12 mois,
  avancement des plans d'action (correctives, revue de direction, traitement des risques).
"""
import math
from datetime import date

from flask import url_for

from app.models import (Indicator, Objective, Requirement, Supplier, NonConformity, Incident,
                        CorrectiveAction, ReviewAction, RiskAction)
from app.models.enums import (ObjectiveStatus, ComplianceStatus, SupplierStatus, IncidentSeverity, ActionStatus)

MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]

# Couleurs : états (réservés, toujours accompagnés d'un libellé), séries validées (contraste, daltonisme)
C_OK, C_WARN, C_BAD, C_NONE = "var(--sig-green)", "var(--sig-amber)", "var(--sig-red)", "var(--ink-300)"
C_BLUE, C_LIGHT = "var(--teal-500)", "var(--line-strong)"
NC_SERIES = [("ouvertes", "Ouvertes", "#1E5BB8"), ("cloturees", "Clôturées", "#B4532C")]
SEV_SERIES = [("MINEUR", "Mineur", "#7FB0EE"), ("MAJEUR", "Majeur", "#2F7BEA"), ("CRITIQUE", "Critique", "#174A96")]


def _seg(label, value, color, url=None):
    return {"label": label, "value": value, "color": color, "url": url}


def _bar(segments):
    """Barre empilée horizontale : ajoute le pourcentage de chaque segment non nul."""
    total = sum(s["value"] for s in segments)
    for s in segments:
        s["pct"] = round(100 * s["value"] / total, 2) if total else 0
    return {"segments": segments, "total": total}


def _donut(segments, r=42, gap=2.0):
    """Anneau : longueur et décalage du trait de chaque segment (stroke-dasharray)."""
    total = sum(s["value"] for s in segments)
    circ = 2 * math.pi * r
    shown = [s for s in segments if s["value"]]
    off = 0.0
    for s in segments:
        s["pct"] = round(100 * s["value"] / total) if total else 0
        if not s["value"]:
            continue
        full = circ * s["value"] / total
        ln = max(full - (gap if len(shown) > 1 else 0), 0.5)
        s["dash"] = f"{ln:.2f} {circ - ln:.2f}"
        s["offset"] = f"{-off:.2f}"
        off += full
    return {"segments": segments, "total": total, "r": r, "circ": round(circ, 2)}


# --- Pilotage ------------------------------------------------------------------------------
def _watch_rank(k):
    st = k.state
    return (0 if st == "hors_cible" else 1 if st == "alerte" else 2 if k.open_gaps else 3 if k.measurement_due else 4,
            k.ref)


def pilotage():
    kpis = Indicator.query.filter_by(active=True).all()
    states = [k.state for k in kpis]
    obj_url = url_for("objectives.index")
    indicators = _donut([
        _seg("Dans la cible", states.count("ok"), C_OK, obj_url),
        _seg("En alerte", states.count("alerte"), C_WARN, obj_url),
        _seg("Hors cible", states.count("hors_cible"), C_BAD, obj_url),
        _seg("Sans mesure", states.count(None), C_NONE, obj_url),
    ])
    indicators["ok_pct"] = round(100 * states.count("ok") / len(kpis)) if kpis else None
    indicators["due"] = sum(k.measurement_due for k in kpis)
    indicators["gaps"] = sum(len(k.open_gaps) for k in kpis)

    objectives = Objective.query.all()
    obj_colors = {"PLANIFIE": C_LIGHT, "EN_COURS": C_BLUE, "ATTEINT": C_OK, "NON_ATTEINT": C_BAD, "ABANDONNE": C_NONE}
    obj = _bar([_seg(s.label, sum(o.status == s for o in objectives), obj_colors[s.value], obj_url)
                for s in ObjectiveStatus])
    obj["overdue"] = sum(o.is_overdue for o in objectives)
    obj["reached"] = sum(o.status == ObjectiveStatus.ATTEINT for o in objectives)

    reqs = Requirement.query.all()
    req_colors = {"CONFORME": C_OK, "PARTIEL": C_WARN, "NON_CONFORME": C_BAD, "A_EVALUER": C_NONE}
    req = _bar([_seg(s.label, sum(r.status == s for r in reqs), req_colors[s.value],
                     url_for("requirements.index", statut=s.value))
                for s in (ComplianceStatus.CONFORME, ComplianceStatus.PARTIEL, ComplianceStatus.NON_CONFORME,
                          ComplianceStatus.A_EVALUER)])

    sups = [s for s in Supplier.query.all() if s.status == SupplierStatus.ACTIF]
    gaps = sum(bool(s.gaps) for s in sups)
    sup = _bar([_seg("Sans écart", len(sups) - gaps, C_OK, url_for("suppliers.index")),
                _seg("Avec écarts", gaps, C_BAD, url_for("suppliers.index", ecarts=1))])

    watch = sorted((k for k in kpis if k.state in ("hors_cible", "alerte") or k.open_gaps or k.measurement_due),
                   key=_watch_rank)
    if len(watch) < 6:   # compléter avec les autres indicateurs mesurés, pour montrer des tendances
        watch += sorted((k for k in kpis if k not in watch and k.measurements), key=lambda k: k.ref)[:6 - len(watch)]
    return {"indicators": indicators, "objectives": obj, "requirements": req, "suppliers": sup,
            "watch": watch[:6], "watch_total": sum(1 for k in kpis if k.state in ("hors_cible", "alerte"))}


# --- Tendances -----------------------------------------------------------------------------
def _months(n=12, today=None):
    t = today or date.today()
    out = []
    y, m = t.year, t.month
    for _ in range(n):
        out.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return list(reversed(out))


def _key(d):
    return (d.year, d.month) if d else None


def _columns(months, series, data, width=420, height=170, stacked=False, url=None):
    """Histogramme mensuel (groupé ou empilé). series = [(clé, libellé, couleur)], data[clé][(a, m)] = n."""
    left, right, top, bottom = 26, 6, 12, 24
    w, h = width - left - right, height - top - bottom
    per_month = [[data[k].get(mo, 0) for k, _, _ in series] for mo in months]
    peak = max((sum(v) if stacked else max(v)) for v in per_month) if per_month else 0
    step = max(1, math.ceil(peak / 4)) if peak else 1
    top_v = max(step * math.ceil(peak / step), 1)
    y = lambda v: top + h - v / top_v * h  # noqa: E731
    slot = w / len(months)
    bw = slot * (0.56 if stacked else 0.36)
    cols = []
    for k, ((yy, mm), vals) in enumerate(zip(months, per_month)):
        x0 = left + k * slot + (slot - (bw if stacked else bw * len(series) + 2 * (len(series) - 1))) / 2
        bars, base = [], 0
        for j, ((key, label, color), v) in enumerate(zip(series, vals)):
            if not v:
                continue
            if stacked:
                y1, y2 = y(base + v), y(base)
                bars.append({"x": round(x0, 1), "y": round(y1, 1), "w": round(bw, 1),
                             "h": round(max(y2 - y1 - (2 if base else 0), 1), 1), "color": color,
                             "label": label, "value": v})
                base += v
            else:
                y1 = y(v)
                bars.append({"x": round(x0 + j * (bw + 2), 1), "y": round(y1, 1), "w": round(bw, 1),
                             "h": round(top + h - y1, 1), "color": color, "label": label, "value": v})
        cols.append({"label": f"{MONTHS[mm - 1]} {str(yy)[2:]}", "short": MONTHS[mm - 1][:4].rstrip("."),
                     "x": round(left + k * slot + slot / 2, 1), "hx": round(left + k * slot, 1), "hw": round(slot, 1),
                     "bars": bars, "vals": vals, "total": sum(vals), "first_of_year": mm == 1 or k == 0,
                     "year": yy})
    ticks = [{"y": round(y(v), 1), "label": v} for v in range(0, top_v + 1, step)]
    totals = [sum(data[k].values()) for k, _, _ in series]
    return {"width": width, "height": height, "left": left, "right": width - right, "top": top,
            "bottom": top + h, "cols": cols, "ticks": ticks, "url": url,
            "series": [{"key": k, "label": lb, "color": c, "total": t} for (k, lb, c), t in zip(series, totals)],
            "empty": not any(totals)}


def tendances(today=None):
    months = _months(12, today)
    keep = set(months)

    nc = {"ouvertes": {}, "cloturees": {}}
    for n in NonConformity.query.all():
        k = _key(n.detected_at or (n.created_at.date() if n.created_at else None))
        if k in keep:
            nc["ouvertes"][k] = nc["ouvertes"].get(k, 0) + 1
        k = _key(n.closed_at.date() if n.closed_at else None)
        if k in keep:
            nc["cloturees"][k] = nc["cloturees"].get(k, 0) + 1

    inc = {s: {} for s, _, _ in SEV_SERIES}
    for i in Incident.query.all():
        k = _key(i.detected_at or (i.created_at.date() if i.created_at else None))
        if k in keep and i.severity:
            inc[i.severity.value][k] = inc[i.severity.value].get(k, 0) + 1

    plans = []
    for label, items, url, done, ignore in (
            ("Actions correctives", CorrectiveAction.query.all(), url_for("nonconformities.index", statut="ouvertes"),
             (ActionStatus.REALISEE, ActionStatus.VERIFIEE), ()),
            ("Revue de direction", ReviewAction.query.all(), url_for("reviews.index"),
             (ActionStatus.REALISEE, ActionStatus.VERIFIEE), ()),
            ("Traitement des risques", RiskAction.query.all(), url_for("risks.plan"), ("REALISEE",), ("ABANDONNEE",))):
        items = [a for a in items if getattr(a.status, "value", a.status) not in ignore]
        is_done = [a.status in done or getattr(a.status, "value", None) in done for a in items]
        late = sum(a.is_overdue for a in items)
        n_done = sum(is_done)
        late_url = url_for("risks.plan", etat="retard") if label == "Traitement des risques" else url
        bar = _bar([_seg("Réalisées", n_done, C_OK, url),
                    _seg("En cours, dans les délais", len(items) - n_done - late, C_BLUE, url),
                    _seg("En retard", late, C_BAD, late_url)])
        bar.update(label=label, url=url, done_pct=round(100 * n_done / len(items)) if items else None)
        plans.append(bar)

    return {
        "nc": _columns(months, NC_SERIES, nc, url=url_for("nonconformities.index")),
        "incidents": _columns(months, SEV_SERIES, inc, stacked=True, url=url_for("incidents.index")),
        "plans": plans,
        "since": f"{MONTHS[months[0][1] - 1]} {months[0][0]}",
    }
