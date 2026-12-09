"""Déconnexion automatique après une période d'inactivité.

L'heure de la dernière activité est gardée dans la session (cookie signé).
Chaque page ouverte ou enregistrée la remet à jour ; au-delà du délai fixé par
l'organisation (Administration > Paramètres, 30 min par défaut), la requête
suivante déconnecte l'utilisateur et le renvoie à la connexion.

Côté navigateur (base.html), un avertissement apparaît deux minutes avant
l'échéance avec un bouton « Rester connecté » qui appelle /session/maintenir ;
à l'échéance la page est remplacée par l'écran de connexion. L'activité est
partagée entre les onglets d'un même navigateur (localStorage).
"""
import time

from flask import flash, jsonify, redirect, request, session, url_for
from flask_login import current_user, logout_user


KEY = "last_seen"
DEFAULT_MINUTES = 30
MIN_MINUTES, MAX_MINUTES = 5, 480
# Requêtes qui ne comptent pas comme une activité de l'utilisateur
_PASSIVE = ("static", "healthz", "session_idle.status")


def idle_minutes():
    from app.services import settings as settings_svc
    m = settings_svc.get_int("session_idle_minutes", DEFAULT_MINUTES)
    return min(max(m, MIN_MINUTES), MAX_MINUTES)


def clamp(value):
    """Valeur saisie en administration -> minutes valides (défaut si illisible)."""
    try:
        return min(max(int(value), MIN_MINUTES), MAX_MINUTES)
    except (TypeError, ValueError):
        return DEFAULT_MINUTES


def mark_login():
    session[KEY] = int(time.time())


def _check():
    """before_request : déconnecte la session inactive depuis trop longtemps."""
    ep = request.endpoint or ""
    if ep in ("static", "healthz") or ep.startswith(("api.", "onlyoffice.")):
        return None
    if not current_user.is_authenticated:
        return None
    now = int(time.time())
    last = session.get(KEY)
    # Session sans heure d'activité : ouverte avant cette version, ou restaurée
    # par un ancien cookie « Rester connecté » : nouvelle connexion exigée.
    if last is None or now - int(last) > idle_minutes() * 60:
        from app.services.audit_trail import log_event
        from app.services.tenancy import SESSION_KEY
        log_event("logout", "Déconnexion automatique après inactivité")
        logout_user()
        session.pop(SESSION_KEY, None)
        session.pop(KEY, None)
        if ep == "session_idle.status" or request.accept_mimetypes.best == "application/json":
            return jsonify({"active": False}), 401
        flash("Session expirée après une période d'inactivité : reconnectez-vous.", "warning")
        nxt = request.full_path if request.method == "GET" else None
        if nxt and nxt.endswith("?"):
            nxt = nxt[:-1]
        return redirect(url_for("auth.login", next=nxt) if nxt and ep != "auth.logout" else url_for("auth.login"))
    if ep not in _PASSIVE:
        session[KEY] = now
    return None


def init_app(app):
    from flask import Blueprint
    bp = Blueprint("session_idle", __name__)

    @bp.route("/session/etat")
    def status():
        """Temps restant, sans prolonger la session (appelé par la page)."""
        if not current_user.is_authenticated:
            return jsonify({"active": False}), 401
        left = idle_minutes() * 60 - (int(time.time()) - int(session.get(KEY, 0)))
        return jsonify({"active": True, "remaining": max(left, 0), "timeout": idle_minutes() * 60})

    @bp.route("/session/maintenir", methods=["POST"])
    def keep_alive():
        """Bouton « Rester connecté » : l'appel compte comme une activité."""
        if not current_user.is_authenticated:
            return jsonify({"active": False}), 401
        return jsonify({"active": True, "timeout": idle_minutes() * 60})

    app.register_blueprint(bp)
    app.before_request(_check)

    @app.context_processor
    def _idle_ctx():
        try:
            secs = idle_minutes() * 60 if current_user.is_authenticated else 0
        except Exception:  # noqa: BLE001 - base indisponible
            secs = 0
        return {"session_idle_seconds": secs}
