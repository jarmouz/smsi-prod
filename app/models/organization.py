from datetime import datetime

from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declared_attr

from app.extensions import db


class Organization(db.Model):
    """Organisation cliente (tenant). Toutes les données du SMSI lui sont
    rattachées ; le filtrage est automatique (voir app.services.tenancy)."""

    __tablename__ = "organizations"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    slug = db.Column(db.String(64), unique=True, nullable=False, index=True)
    # Dossier racine Nextcloud du module Docs (défaut : <NEXTCLOUD_DOCS_FOLDER>/<slug>)
    docs_folder = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    # Plateforme Kaizen (3.31) : organisation Nexus reliée (flask kaizen link-org)
    platform_org_id = db.Column(UUID(as_uuid=False), nullable=True)

    def __repr__(self):
        return f"<Organization {self.slug}>"


class KaizenKV(db.Model):
    """Table de kaizen-auth (SQLStore) : créée ici pour les nouvelles installations (db.create_all)."""
    __tablename__ = "kz_kv"
    __table_args__ = (db.Index("kz_kv_exp_idx", "exp"),)   # même nom que dans UPGRADE_DDL
    k = db.Column(db.String(300), primary_key=True)
    v = db.Column(db.Text, nullable=False)
    exp = db.Column(db.Float(precision=53), nullable=False)


class TenantMixin:
    """Rattache un modèle à une organisation. Les requêtes sont filtrées et
    organization_id est renseigné automatiquement à l'insertion."""

    @declared_attr
    def organization_id(cls):
        return db.Column(db.Integer, db.ForeignKey("organizations.id"),
                         nullable=False, index=True)
