// Rapport AgriScore (sections A–E) d'une annonce de DÉMONSTRATION.
// GET /api/annonces/<slug>/rapport-agriscore/ — 404 pour toute annonce réelle.
// Le rapport est généré côté serveur (agriscore_v2/demo/rapport.py) : le front
// ne fait que l'afficher, sans rien recalculer.

import { apiFetch } from "@/lib/api";

export type Statut = "verifie" | "mesure" | "observe" | "estime" | "declare" | "inconnu";

export type DimensionRapport = {
  code: "sol" | "climat" | "topo" | "ndvi" | "acces";
  libelle: string;
  groupe: "potentiel_agronomique" | "etat_vegetation" | "accessibilite";
  statut: string;
  sous_score: number | null;
  appreciation: string;
  confiance: number | null;
  valeur: { libelle: string; valeur: number | string | null; unite: string };
  source: string | null;
  nature: string | null;
};

export type FacteurCulture = {
  facteur: string;
  libelle: string;
  valeur: string;
  statut: Statut;
  effet: "favorable" | "defavorable" | "incertain" | "inconnu";
  effet_libelle: string;
  au_mieux: string;
  au_pire: string;
  seuil_experimental: boolean;
};

export type CultureRapport = {
  culture: string;
  nom: string;
  verdict: { niveau: "etabli" | "fourchette" | "indetermine"; titre: string; explication: string };
  au_mieux: string;
  au_pire: string;
  facteurs: FacteurCulture[];
  facteurs_limitants: string[];
  facteurs_incertains: string[];
  risques: { niveau: string; message: string }[];
  verifications: { cle: string; titre: string; detail: string; facteurs: string[] }[];
  seuils_experimentaux: boolean;
};

export type Constat = {
  facteur: string;
  libelle: string;
  valeur: string;
  statut: Statut;
  statut_libelle: string;
  inconnu: boolean;
  note?: string;
};

export type RapportAgriScore = {
  annonce_slug: string;
  genere_le: string;
  version_rapport: string;
  empreinte_contenu: string;
  empreinte_observations: string;
  demonstration: true;
  mention: string;
  sections: {
    A: {
      titre: string;
      mention: string;
      localisation: string;
      annonce: string;
      scenario: string;
      surface_ha: number;
      prix_mad: number;
      region: string | null;
      commune: string | null;
      eau: string | null;
    };
    B: {
      titre: string;
      score: number | null;
      appreciation: string;
      fiabilite: number;
      score_plancher: number | null;
      score_plafond: number | null;
      score_provisoire: boolean;
      potentiel_agronomique: { score: number | null; plancher: number | null; plafond: number | null; partiel: boolean };
      groupes: Record<string, string>;
      dimensions: DimensionRapport[];
      facteurs_favorables: string[];
      facteurs_limitants: string[];
      donnees_manquantes: string[];
      lecture: string;
    };
    C: { titre: string; constats: Constat[]; remarques: string[]; inconnus: string[] };
    D: { titre: string; avertissement: string; cultures: CultureRapport[] };
    E: {
      titre: string;
      synthese: string[];
      points_forts: string[];
      points_attention: string[];
      donnees_a_completer: string[];
      prochaines_etapes: { titre: string; detail: string }[];
      avertissement: string;
    };
  };
  provenance: Record<string, unknown>;
};

export async function getRapportAgriScore(slug: string): Promise<RapportAgriScore | null> {
  try {
    return await apiFetch<RapportAgriScore>(`/annonces/${slug}/rapport-agriscore/`);
  } catch (err) {
    if (err instanceof Error && "status" in err && (err as { status: number }).status === 404) return null;
    throw err;
  }
}
