"""Matrice des habilitations affichée dans l'application (Mon compte > Rôles et droits).

Elle décrit les contrôles réellement appliqués par le code (services/access.py,
décorateurs des blueprints, règles particulières). Toute évolution d'un droit
doit être reportée ici.

Valeurs : True = autorisé, False = refusé, chaîne = autorisé sous condition
(la chaîne est la condition affichée).
"""

ROLES = [
    ("RSSI", "RSSI / Responsable SMSI",
     "Administre l'organisation et le système de management : tout consulter, tout modifier, approuver, "
     "supprimer, paramétrer."),
    ("DIRECTION", "Direction (leadership)",
     "Pilote le système de management (art. 5 et 9.3) : consulte tout, dispose de la vue direction "
     "(avancement vers la certification, objectifs, plans d'action, risques majeurs), tient la revue de "
     "direction et en arrête les décisions. Elle approuve les documents et accepte les risques qui lui sont "
     "confiés, sans modifier les objets opérationnels."),
    ("CONTRIBUTEUR", "Contributeur",
     "Fait vivre le système au quotidien : crée et met à jour les objets opérationnels (risques, actions, "
     "incidents, documents, preuves...). Pour les processus, objectifs et indicateurs, il est limité à son "
     "périmètre : les processus dont il est le pilote, les objectifs dont il est responsable et leurs "
     "indicateurs (réglage de l'organisation, actif par défaut). Il soumet les documents mais ne les "
     "approuve pas, ne supprime pas en masse et n'accède pas à l'administration. Un pilote de processus, "
     "un responsable d'actions ou un correspondant métier reçoit ce rôle."),
    ("AUDITEUR", "Auditeur interne",
     "Regard indépendant : consulte tout, planifie et conduit les audits, enregistre les constats, vérifie "
     "l'efficacité des actions correctives. Il ne modifie pas les objets opérationnels qu'il audite."),
    ("LECTEUR", "Lecteur",
     "Consultation seule de tous les modules et exports (direction, observateur). Il accepte les politiques "
     "qui lui sont destinées."),
]

_ALL = {"RSSI": True, "CONTRIBUTEUR": True, "AUDITEUR": True, "LECTEUR": True}
_EDIT = {"RSSI": True, "CONTRIBUTEUR": True, "AUDITEUR": False, "LECTEUR": False}
_AUDIT = {"RSSI": True, "CONTRIBUTEUR": False, "AUDITEUR": True, "LECTEUR": False}
_RSSI = {"RSSI": True, "CONTRIBUTEUR": False, "AUDITEUR": False, "LECTEUR": False}


def _with(base, **over):
    d = dict(base)
    d.update(over)
    return d


MATRIX = [
    ("Consultation", [
        ("Consulter le tableau de bord, les registres, les fiches et leur historique", _ALL),
        ("Vue direction : avancement vers la certification, objectifs, plans d'action, risques majeurs "
         "(page d'accueil du rôle Direction)", _ALL),
        ("Exporter (Excel, Word, PDF : DdA, registre des risques, inventaire...)", _ALL),
        ("Lire et accepter les politiques qui lui sont destinées", _ALL),
        ("Gérer son compte : mot de passe, double authentification", _ALL),
    ]),
    ("Contexte et planification (art. 4 et 6)", [
        ("Modifier le périmètre : énoncé, interfaces et dépendances, organigramme", _RSSI),
        ("Gérer les orientations stratégiques et les axes de la politique", _RSSI),
        ("Créer et modifier les enjeux (et leurs risques) et les parties intéressées", _EDIT),
        ("Créer et modifier les objectifs, les indicateurs, saisir les mesures",
         _with(_EDIT, CONTRIBUTEUR="Ses objectifs (responsable) et ses indicateurs (responsable, analyste, "
               "ou rattachés à ses objectifs ou processus)")),
        ("Analyser un écart d'indicateur (explication et suite donnée)",
         _with(_EDIT, AUDITEUR="S'il est désigné pour analyser l'indicateur",
               LECTEUR="S'il est désigné pour analyser l'indicateur")),
        ("Créer et modifier les exigences légales et contractuelles", _EDIT),
        ("Processus : fiches, interactions, logigrammes déposés",
         _with(_EDIT, CONTRIBUTEUR="Les processus dont il est le pilote")),
        ("Processus : cartographie générale déposée, imports Excel des processus et des interactions",
         _with(_EDIT, CONTRIBUTEUR="Seulement si le RSSI a désactivé la limitation au périmètre")),
    ]),
    ("Risques et opportunités", [
        ("Créer et modifier les risques, les opportunités et leurs liens", _EDIT),
        ("Gérer le plan de traitement (actions, avancement)", _EDIT),
        ("Importer des scénarios de la bibliothèque ou un fichier Excel", _EDIT),
        ("Accepter formellement un risque résiduel",
         _with(_RSSI, CONTRIBUTEUR="S'il est propriétaire du risque", AUDITEUR="S'il est propriétaire du risque",
               LECTEUR="S'il est propriétaire du risque")),
    ]),
    ("Mesures et documents", [
        ("Mettre à jour la déclaration d'applicabilité (statut des mesures)", _EDIT),
        ("Créer, modifier et soumettre un document à approbation", _EDIT),
        ("Valider un document (séparation des tâches à trois personnes)",
         _with(_EDIT, RSSI="Pas une version qu'il a soumise", CONTRIBUTEUR="Pas une version qu'il a soumise ; "
               "s'il est le validateur désigné quand il y en a un", AUDITEUR="S'il est le validateur désigné",
               LECTEUR="S'il est le validateur désigné")),
        ("Approuver un document",
         _with(_RSSI, RSSI="Sauf approbateur désigné ; selon la séparation des tâches, pas une version qu'il a "
               "soumise ou validée", CONTRIBUTEUR="S'il est l'approbateur désigné", AUDITEUR="S'il est l'approbateur désigné",
               LECTEUR="S'il est l'approbateur désigné (ex. direction)")),
        ("Renvoyer un document en brouillon",
         _with(_RSSI, CONTRIBUTEUR="S'il est validateur ou approbateur désigné", AUDITEUR="S'il est validateur ou "
               "approbateur désigné", LECTEUR="S'il est validateur ou approbateur désigné")),
        ("Rendre un document obsolète", _RSSI),
        ("Diffuser un document approuvé et tracer sa diffusion", _EDIT),
        ("Confirmer la prise de connaissance d'un document diffusé", _ALL),
        ("Ajouter et modifier des preuves", _EDIT),
        ("Déposer des fichiers dans l'espace documentaire et les pièces jointes", _EDIT),
    ]),
    ("Opérations", [
        ("Actifs, fournisseurs, incidents, continuité, compétences, sensibilisation, vie privée, IA, "
         "qualité, services informatiques : créer et modifier", _EDIT),
        ("Demander un changement", _EDIT),
        ("Approuver un changement",
         _with(_RSSI, RSSI="Pas sa propre demande si le risque est moyen ou élevé")),
        ("Revue post-implémentation d'un changement", _AUDIT),
        ("Importer des données depuis Excel", _EDIT),
    ]),
    ("Audits et amélioration (art. 9 et 10)", [
        ("Planifier les audits, gérer le programme, enregistrer et clore les constats", _AUDIT),
        ("Suivre les actions correctives issues d'un audit", _EDIT),
        ("Créer et traiter une non-conformité (analyse des causes, actions)", _EDIT),
        ("Vérifier l'efficacité des actions et clôturer une non-conformité", _AUDIT),
        ("Créer et modifier une revue de direction", _with(_RSSI, DIRECTION=True)),
        ("Arrêter les décisions de la revue et suivre leurs actions", _with(_EDIT, DIRECTION=True)),
    ]),
    ("Actions en masse sur les listes", [
        ("Exporter une sélection, réassigner, changer le statut", _EDIT),
        ("Supprimer une sélection (avec confirmation, copie au journal)", _RSSI),
    ]),
    ("Administration", [
        ("Gérer les utilisateurs et leurs rôles", _RSSI),
        ("Relier l'annuaire de l'entreprise (Active Directory) : groupes et rôles, synchronisation", _RSSI),
        ("Paramètres : messagerie, double authentification obligatoire, déconnexion après inactivité, "
         "non-conformité automatique des indicateurs hors cible", _RSSI),
        ("Critères de risque, référentiels actifs, rappels, assistant IA", _RSSI),
        ("Types de documents, séparation des tâches documentaire, règle de référence des preuves", _RSSI),
        ("Journal d'activité, jetons d'API, connecteurs d'inventaire", _RSSI),
        ("Page de confiance publique : contenu et réponses aux demandes", _RSSI),
    ]),
]

NOTES = [
    "Un compte « lecture seule » (démonstration) ne peut rien modifier, quel que soit son rôle.",
    "Un compte de l'annuaire de l'entreprise reçoit son rôle de ses groupes (Active Directory) : il ne se modifie "
    "pas dans Integra.",
    "Le super-administrateur de la plateforme gère les organisations ; dans une organisation, il dispose des droits de son propre rôle.",
    "Un contributeur modifie les objets opérationnels de toute l'organisation, sauf les processus, objectifs et "
    "indicateurs, limités à son périmètre (réglage « Limiter chaque contributeur » dans Administration > "
    "Paramètres, actif par défaut). La consultation n'est jamais restreinte.",
]


# Direction : mêmes droits que le Lecteur, sauf mention contraire (revue de direction)
for _section, _rows in MATRIX:
    for _action, _rights in _rows:
        _rights.setdefault("DIRECTION", _rights["LECTEUR"])
