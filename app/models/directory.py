"""Annuaire d'entreprise (3.30) : Active Directory local ou autre annuaire LDAP.

Un annuaire par organisation : connexion des utilisateurs avec leur mot de passe de l'annuaire,
rôles déduits des groupes, comptes créés, mis à jour et désactivés par synchronisation
(app/services/directory.py).
"""
from datetime import datetime

from app.extensions import db
from app.models.organization import TenantMixin


class Directory(TenantMixin, db.Model):
    __tablename__ = "directories"
    __table_args__ = (db.UniqueConstraint("organization_id", name="uq_directories_org"),)

    id = db.Column(db.Integer, primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)      # connexion par l'annuaire active
    url = db.Column(db.String(255), nullable=False, default="")          # ldaps://dc1.exemple.local:636
    starttls = db.Column(db.Boolean, nullable=False, default=False)      # ldap:// + StartTLS
    base_dn = db.Column(db.String(500), nullable=False, default="")
    bind_dn = db.Column(db.String(500), nullable=False, default="")       # compte de service (lecture)
    secret_enc = db.Column(db.Text, nullable=True)                        # mot de passe du compte de service, chiffré
    user_filter = db.Column(db.String(500), nullable=True)
    domains = db.Column(db.String(500), nullable=True)                    # suffixes UPN / e-mail, séparés par des virgules
    ca_cert = db.Column(db.Text, nullable=True)                           # autorité de certification interne (PEM)
    group_map = db.Column(db.JSON, nullable=True)                         # [{"dn": ..., "role": "CONTRIBUTEUR"}]
    auto_create = db.Column(db.Boolean, nullable=False, default=True)     # créer le compte à la première connexion
    deactivate_missing = db.Column(db.Boolean, nullable=False, default=True)
    auto = db.Column(db.Boolean, nullable=False, default=False)           # synchronisation nocturne (flask sync-directory)
    last_sync_at = db.Column(db.DateTime, nullable=True)
    last_status = db.Column(db.String(10), nullable=True)                 # ok | erreur
    last_summary = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def domain_list(self):
        return [d.strip().lower().lstrip("@") for d in (self.domains or "").split(",") if d.strip()]
