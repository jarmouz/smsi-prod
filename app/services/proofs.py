"""Exigences propres à une norme (chapitres 6 et 8 de l'ISO/IEC 27001 et de l'ISO/IEC 42001) :
modules de l'application qui en apportent la preuve, avec un indicateur tiré des données.

Lecture seule : rien n'est calculé ni recopié dans l'évaluation de l'exigence, la fiche
affiche seulement où se trouve la preuve et son état.
"""
from flask import url_for
from werkzeug.routing import BuildError

from app.models import Control, Risk

# (code de la norme, réf. de l'exigence) -> modules de preuve
_MAP = {
    ("ISO27001", "6.1.2"): ("criteres", "registre"),
    ("ISO27001", "8.2"): ("registre", "reevaluation", "export_registre"),
    ("ISO27001", "6.1.3"): ("plan", "actions", "dda", "acceptation"),
    ("ISO27001", "8.3"): ("plan", "actions", "traitement", "acceptation"),
    ("ISO42001", "6.1.2"): ("criteres", "registre", "systemes_ia"),
    ("ISO42001", "8.2"): ("registre", "reevaluation", "systemes_ia"),
    ("ISO42001", "6.1.3"): ("plan", "actions", "dda", "acceptation"),
    ("ISO42001", "8.3"): ("plan", "actions", "traitement", "acceptation"),
    ("ISO42001", "6.1.4"): ("etudes_impact",),
    # Socle commun (3.10) : politique communiquée et personnes conscientes de la politique
    ("SMI", "5.2"): ("politiques",),
    ("SMI", "7.3"): ("politiques",),
    ("ISO42001", "8.4"): ("etudes_impact", "systemes_ia"),
}


# Exigences communes à toutes les normes (structure harmonisée), quelle que soit la norme (3.26)
_HLS = {"4.1": ("enjeux",), "4.2": ("parties",), "4.2.1": ("parties",), "4.3": ("perimetre",),
        "4.3.1": ("perimetre",), "4.4": ("processus",), "4.4.1": ("processus",), "6.2": ("objectifs",), "6.2.1": ("objectifs",), "6.2.2": ("objectifs",),
        "9.1": ("indicateurs",), "9.1.1": ("indicateurs",)}


def _concerning(model, code, inherit=None):
    from app.services import frameworks as fw_svc
    return fw_svc.filter_by_code(model.query.all(), code, fw_svc.codes_map(model), inherit)


def _risks(code):
    """Risques du registre (hors opportunités) qui concernent la norme : par leur domaine
    ou par un rattachement explicite (3.6)."""
    return [r for r in Risk.query.all() if not r.is_opportunity and r.concerns(code)]


def _ai():
    from app.models.ai_system import AiSystem, AiLifecycle, AiRiskLevel
    live = [s for s in AiSystem.query.all() if s.lifecycle != AiLifecycle.RETIRE]
    return live, AiRiskLevel


def _dda(code):
    allc = Control.of(code, "control").all()
    appl = [c for c in allc if c.applicable]
    nojust = [c for c in allc if not (c.justification or "").strip()]
    return len(allc), len(appl), len(allc) - len(appl), len(nojust)


def _item(key, code):
    if key == "enjeux":
        from app.models import ContextIssue
        rows = [i for i in _concerning(ContextIssue, code) if i.active]
        linked = sum(1 for i in rows if i.risks)
        return {"label": "Enjeux internes et externes", "url": url_for("context.index", norme=None if code == "SMI" else code)
                + "#enjeux", "info": f"{len(rows)} enjeu(x) d'actualité, {linked} relié(s) à des risques",
                "warn": not rows}
    if key == "parties":
        from app.models import InterestedParty
        rows = _concerning(InterestedParty, code)
        kept = [p for p in rows if p.retained]
        mon = sum(1 for p in kept if p.monitoring)
        return {"label": "Parties intéressées et leurs exigences",
                "url": url_for("context.index", norme=None if code == "SMI" else code) + "#parties",
                "info": f"{len(rows)} partie(s) intéressée(s), {len(kept)} dont les exigences sont retenues, "
                        f"{mon} avec un mode de surveillance", "warn": not rows}
    if key == "perimetre":
        from app.services import settings as settings_svc
        from app.models import ScopeInterface
        stmt = settings_svc.get("scope_statement", "", inherit=False)
        n_itf = ScopeInterface.query.count()
        return {"label": "Périmètre, interfaces et dépendances", "url": url_for("context.index"),
                "info": ("énoncé du périmètre rédigé" if stmt else "énoncé du périmètre à rédiger")
                        + f", {n_itf} interface(s) recensée(s)", "warn": not stmt}
    if key == "objectifs":
        from app.models import Objective
        rows = _concerning(Objective, code)
        measured = sum(1 for o in rows if o.indicators)
        late = sum(1 for o in rows if o.is_overdue)
        return {"label": "Objectifs et leur planification",
                "url": url_for("objectives.index", norme=None if code == "SMI" else code),
                "info": f"{len(rows)} objectif(s), {measured} mesuré(s) par un indicateur" + (f", {late} en retard" if late else ""),
                "warn": not rows or measured < len(rows) or bool(late)}
    if key == "indicateurs":
        from app.models import Indicator, Objective
        from app.services import frameworks as fw_svc
        fw_obj = fw_svc.codes_map(Objective)
        rows = [k for k in _concerning(Indicator, code, lambda k: fw_obj.get(k.objective_id)) if k.active]
        due = sum(1 for k in rows if k.measurement_late)
        gaps = sum(len(k.open_gaps) for k in rows)
        return {"label": "Indicateurs de surveillance et de mesure",
                "url": url_for("objectives.index", norme=None if code == "SMI" else code),
                "info": f"{len(rows)} indicateur(s) suivi(s), {due} mesure(s) en retard, {gaps} écart(s) à analyser",
                "warn": not rows or bool(due or gaps)}
    if key == "processus":
        from app.models.quality import QmsProcess, QmsProcessStatus, ProcessInteraction
        live = [p for p in QmsProcess.query.all() if p.status != QmsProcessStatus.RETIRE]
        gaps = sum(1 for p in live if p.gaps)
        n_int = ProcessInteraction.query.count()
        return {"label": "Cartographie, fiches et interactions des processus", "url": url_for("quality.index"),
                "info": f"{len(live)} processus décrit(s), {n_int} interaction(s), {gaps} fiche(s) avec des points à traiter",
                "warn": not live or bool(gaps)}
    if key == "criteres":
        return {"label": "Critères de risque (acceptation, échelles)", "url": url_for("admin.risk_criteria_page"),
                "info": "vraisemblance, impact et seuil d'acceptation de l'organisation"}
    if key == "registre":
        rs = _risks(code)
        own = sum(1 for r in rs if r.owner_id)
        return {"label": "Registre des risques", "url": url_for("risks.index", norme=code, nature="risques"),
                "info": f"{len(rs)} risque(s) identifié(s) et coté(s), {own} avec un propriétaire",
                "warn": not rs}
    if key == "export_registre":
        return {"label": "Registre des risques (export Excel)",
                "url": url_for("soa.export", kind="registre-risques", fmt="xlsx"),
                "info": "information documentée des résultats de l'appréciation"}
    if key == "plan":
        return {"label": "Plan de traitement des risques (export Excel)",
                "url": url_for("soa.export", kind="plan-traitement", fmt="xlsx"),
                "info": "options de traitement, mesures retenues, propriétaires, risques résiduels"}
    if key == "politiques":
        from app.services import policies
        ps = policies.summary()
        return {"label": "Lecture et acceptation des politiques", "url": url_for("documents.acceptances"),
                "info": (f"{len(ps['rows'])} document(s) à faire accepter, {ps['rate']} % d'acceptations "
                         f"({ps['done']}/{ps['expected']}), {ps['overdue']} hors délai") if ps["rows"]
                else "aucun document n'est soumis à acceptation", "warn": bool(ps["overdue"] or not ps["rows"])}
    if key == "reevaluation":
        rs = [r for r in _risks(code) if r.status.is_open]
        todo = [r for r in rs if r.reassess_at]
        linked = sum(1 for r in rs if r.links)
        return {"label": "Réévaluation après incident, non-conformité ou changement",
                "url": url_for("risks.index", statut="a_reevaluer", norme=code),
                "info": (f"{len(todo)} risque(s) à réévaluer" if todo else "aucune réévaluation en attente")
                        + f" ; {linked} risque(s) reliés aux autres modules", "warn": bool(todo)}
    if key == "actions":
        rs = _risks(code)
        acts = [a for r in rs for a in r.actions]
        open_ = sum(a.status.is_open for a in acts)
        late = sum(a.is_overdue for a in acts)
        noplan = sum(1 for r in rs if r.status.value in ("IDENTIFIE", "EN_TRAITEMENT")
                     and r.treatment.value in ("REDUIRE", "EVITER", "PARTAGER") and not r.actions)
        info = f"{len(acts)} action(s) datée(s), {open_} ouverte(s), {late} en retard"
        if noplan:
            info += f" ; {noplan} risque(s) à traiter sans action"
        return {"label": "Actions du plan de traitement", "url": url_for("risks.plan", norme=code, etat="toutes"),
                "info": info, "warn": bool(late or noplan)}
    if key == "traitement":
        rs = [r for r in _risks(code) if r.treatment.value == "REDUIRE"]
        own = [r for r in rs if any(c.framework.code == code for c in r.controls)]
        done = sum(1 for r in rs if r.controls)
        return {"label": "Risques à réduire traités par des mesures", "url": url_for("risks.index", norme=code, nature="risques"),
                "info": f"{done} / {len(rs)} risque(s) à réduire rattaché(s) à au moins une mesure"
                        + (f", dont {len(own)} par une mesure de l'Annexe A de la norme" if code != "ISO27001" else ""),
                "warn": done < len(rs)}
    if key == "acceptation":
        rs = _risks(code)
        todo = sum(1 for r in rs if r.acceptance_state in ("required", "expired", "outdated"))
        return {"label": "Acceptation des risques résiduels", "url": url_for("risks.index", acceptation="a_faire", norme=code),
                "info": f"{todo} acceptation(s) par le propriétaire du risque à obtenir" if todo
                else "aucune acceptation en attente", "warn": bool(todo)}
    if key == "dda":
        total, appl, excl, nojust = _dda(code)
        label = "Déclaration d'applicabilité" + (" (Annexe A ISO/IEC 27001)" if code == "ISO27001" else " (Annexe A ISO/IEC 42001)")
        return {"label": label, "url": url_for("soa.index", norme=None if code == "ISO27001" else code),
                "info": f"{total} mesures : {appl} retenue(s), {excl} exclue(s), {nojust} sans justification",
                "warn": bool(nojust)}
    if key == "systemes_ia":
        live, lvl = _ai()
        high = sum(1 for s in live if s.risk_level in (lvl.ELEVE, lvl.INACCEPTABLE))
        return {"label": "Inventaire des systèmes d'IA", "url": url_for("aisystems.index"),
                "info": f"{len(live)} système(s) en service, {high} à risque élevé ou inacceptable"}
    if key == "etudes_impact":
        live, _ = _ai()
        todo = sum(1 for s in live if any("étude d'impact" in g for g in s.gaps))
        if not live:
            return {"label": "Études d'impact des systèmes d'IA", "url": url_for("aisystems.index"),
                    "info": "aucun système d'IA inventorié : commencer par l'inventaire", "warn": True}
        return {"label": "Études d'impact des systèmes d'IA", "url": url_for("aisystems.index", ecarts=1),
                "info": f"{len(live) - todo} / {len(live)} système(s) avec une étude d'impact à jour",
                "warn": bool(todo)}
    return None


def for_control(c):
    """Modules de preuve d'une exigence propre (liste vide pour toute autre exigence ou mesure)."""
    if not c.is_clause or c.framework is None:
        return []
    keys = _MAP.get((c.framework.code, c.ref), ()) or _HLS.get(c.ref, ())
    out = []
    for k in keys:
        try:
            it = _item(k, c.framework.code)
        except BuildError:         # module absent de cette installation : repère omis
            it = None
        if it:
            out.append(it)
    return out
