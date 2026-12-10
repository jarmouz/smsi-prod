"""Périmètre du Contributeur (3.29) : ses propres processus, objectifs et indicateurs.

Quand le paramètre d'organisation « contrib_scope » est actif (par défaut), un Contributeur ne crée et ne modifie
que :
- les processus dont il est le pilote (fiche, interactions qui partent ou arrivent chez lui, logigramme) ;
- les objectifs dont il est responsable ;
- les indicateurs dont il est responsable ou analyste désigné, ou rattachés à l'un de ses objectifs ou processus
  (fiche et saisie des mesures).
La cartographie générale et les imports de processus et d'interactions restent au RSSI. La consultation n'est pas
restreinte. Le RSSI garde tous les droits ; les autres modules ne changent pas.
"""
from flask_login import current_user

from app.models import Role

KEY = "contrib_scope"


def enabled():
    from app.services import settings as settings_svc
    return settings_svc.get_bool(KEY, True)


def _user(u):
    return u if u is not None else current_user


def is_rssi(u=None):
    u = _user(u)
    return bool(u and u.is_authenticated and u.role == Role.RSSI and not u.is_readonly)


def scoped(u=None):
    """Le compte est-il limité à son périmètre ?"""
    u = _user(u)
    return bool(u and u.is_authenticated and u.can_edit and u.role != Role.RSSI and enabled())


def own_process(p, u=None):
    u = _user(u)
    if not (u and u.is_authenticated and u.can_edit):
        return False
    return not scoped(u) or (p is not None and p.pilot_id == u.id)


def own_objective(o, u=None):
    u = _user(u)
    if not (u and u.is_authenticated and u.can_edit):
        return False
    return not scoped(u) or (o is not None and o.owner_id == u.id)


def own_indicator(k, u=None):
    u = _user(u)
    if not (u and u.is_authenticated and u.can_edit):
        return False
    if not scoped(u):
        return True
    if k is None:
        return False
    if k.owner_id == u.id or u in k.analysts or (k.objective is not None and k.objective.owner_id == u.id):
        return True
    from app.models import QmsProcess
    from app.models.quality import qms_process_indicators as t
    return QmsProcess.query.join(t, t.c.process_id == QmsProcess.id).filter(
        t.c.indicator_id == k.id, QmsProcess.pilot_id == u.id).first() is not None


def can_create(u=None):
    """Créer un processus, un objectif ou un indicateur : tout éditeur ; dans le périmètre, l'objet créé doit
    être le sien (contrôlé à l'enregistrement)."""
    u = _user(u)
    return bool(u and u.is_authenticated and u.can_edit)


def init_app(app):
    @app.context_processor
    def _inject():
        return {"own_process": own_process, "own_objective": own_objective, "own_indicator": own_indicator,
                "scope_rssi": is_rssi, "scope_limited": scoped}
