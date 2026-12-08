"""
Persistance des évaluations AgriScore v2 (expérimental).

Une ligne = une évaluation d'UNE parcelle pour UNE culture, à un instant
donné. Les lignes sont en ajout seul : une évaluation n'est jamais réécrite,
une nouvelle évaluation crée une nouvelle ligne (historique conservé).
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class EvaluationAgriScoreV2(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    parcelle = models.ForeignKey(
        'annonces.Parcelle', on_delete=models.CASCADE,
        related_name='evaluations_agriscore_v2',
    )
    # Code de profil du moteur (agriscore.v2.profiles.PROFILS) — volontairement
    # sans `choices` : ajouter une culture au moteur ne doit pas exiger de
    # migration. La validité est contrôlée par le service à l'écriture.
    culture = models.CharField(max_length=32)
    evalue_le = models.DateTimeField(default=timezone.now, editable=False)
    # Analyse groupée : une seule collecte pour le terrain, puis toutes les
    # cultures évaluées sur les MÊMES données. Les évaluations d'un même lot
    # partagent cet identifiant (null : évaluation d'une culture isolée).
    lot = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    # Qui a déclenché l'évaluation (accès interne uniquement). SET_NULL : la
    # suppression d'un compte ne doit pas effacer l'historique agronomique.
    evalue_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    moteur_version = models.CharField(max_length=64)
    profil_version = models.CharField(max_length=64)
    # Instantané de tout ce qui détermine le calcul pour cette culture (seuils,
    # domaines, paramètres d'eau, marges par statut de preuve) et son SHA-256
    # (agriscore_v2/empreinte.py) : l'évaluation reste rejouable et
    # interprétable même après une modification ultérieure des profils.
    referentiel = models.JSONField()
    referentiel_empreinte = models.CharField(max_length=64, db_index=True)

    # Résultat complet de ResultatAgriScoreV2.to_dict(). Les données d'entrée
    # y figurent déjà (clé "donnees_utilisees", avec statut de preuve et
    # source) : pas de second champ qui les dupliquerait.
    resultat = models.JSONField()
    # Remarques sur la construction de l'entrée (donnée de la parcelle non
    # convertible, valeur fournie qui remplace une valeur de la parcelle…).
    notes_entree = models.JSONField(default=list, blank=True)

    # Toujours vrai tant que les seuils ne sont pas validés par un agronome.
    experimental = models.BooleanField(default=True)

    class Meta:
        db_table = 'agriscore_v2_evaluation'
        verbose_name = 'évaluation AgriScore v2 (expérimental)'
        verbose_name_plural = 'évaluations AgriScore v2 (expérimental)'
        ordering = ['-evalue_le', 'id']
        indexes = [
            models.Index(fields=['parcelle', 'culture', '-evalue_le'], name='agriscore_v2_parc_cult_idx'),
        ]

    def __str__(self) -> str:
        return f"AgriScore v2 — {self.culture} — parcelle {self.parcelle_id} — {self.evalue_le:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Une évaluation AgriScore v2 n'est jamais modifiée : en créer une nouvelle.")
        super().save(*args, **kwargs)

    @property
    def donnees_entree(self) -> dict:
        return self.resultat.get('donnees_utilisees', {})
