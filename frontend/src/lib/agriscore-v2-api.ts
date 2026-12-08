// Client de l'outil interne AgriScore v2 (/agriscore-v2) — côté serveur
// uniquement (Server Components / Server Actions), même raison que
// lib/moderation-api.ts : les cookies d'auth httpOnly ne sont lisibles que
// via next/headers.
//
// EXPÉRIMENTAL : l'API backend répond 404 tant que AGRISCORE_V2_ACTIF est
// faux, 403 sans la permission agriscore_v2.view/add. Les pages gardent
// l'accès via `peut_agriscore_v2` (/auth/me), le backend reste la barrière.

import { cookies } from "next/headers";
import { ApiError, lireErreur } from "./api";
import { API_URL } from "./api-base";
import { entetesBackendRequete } from "./entetes-backend-serveur";
import { fetchWithAuth } from "./fetchWithAuth";

export type Classe = "S1" | "S2" | "S3" | "N";
export type Statut = "verifie" | "mesure" | "observe" | "estime" | "declare" | "inconnu";

// Nombre, ou "inf" / "-inf" (JSON n'a pas d'infini, cf. agriscore_v2/empreinte.py).
export type Borne = number | "inf" | "-inf";

export type CritereNumeriqueDTO = {
  type: "numerique";
  bandes: [Classe, Borne, Borne][];
  domaine: [Borne, Borne];
  valide: boolean;
};

export type CritereCategorielDTO = {
  type: "categoriel";
  classes: Record<string, Classe>;
  valide: boolean;
};

export type CultureDTO = {
  code: string;
  nom: string;
  irrigation_attendue: boolean;
  besoin_irrigation_m3_ha_an: Borne;
  ecw_max_dsm: number;
  sources: string[];
  criteres: Record<string, CritereNumeriqueDTO | CritereCategorielDTO>;
};

/** Source de données qu'AKAL interroge lui-même (agriscore_v2/collecte.py). */
export type SourceAutomatiqueDTO = {
  code: string;
  /** Libellé posé dans ObservationDTO.source (éventuellement suivi d'un suffixe). */
  libelle: string;
  fournisseur: string;
  nature: string;
  resolution: string;
  periode: string;
  limites: string;
  conditions: string;
  statut_attribue: Statut;
  precision_requise: PrecisionLocalisation;
  facteurs: string[];
};

export type ReferentielDTO = {
  cultures: CultureDTO[];
  marges_par_statut: Record<string, [number, number]>;
  statuts: Statut[];
  facteurs: string[];
  annexes: string[];
  sources_automatiques: SourceAutomatiqueDTO[];
  /** Facteur → pourquoi AKAL ne sait pas encore le renseigner. */
  facteurs_sans_source: Record<string, string>;
};

export type PrecisionLocalisation = "parcelle" | "commune" | "region" | "absente";

export type ParcelleV2DTO = {
  id: string;
  titre: string | null;
  annonce_slug: string | null;
  commune: string | null;
  surface_ha: string;
  acces_eau: "irriguee" | "bour" | "mixte" | null;
  topographie: "plat" | "pentu" | "vallonne" | null;
  latitude: number | null;
  longitude: number | null;
  precision_localisation: PrecisionLocalisation;
  cultures_annonce: string[];
};

export type ParcelleListeV2DTO = ParcelleV2DTO & {
  nb_evaluations: number;
  derniere_evaluation: string | null;
};

export type ResumeEvaluationDTO = {
  id: string;
  culture: string;
  evalue_le: string;
  /** Analyse groupée (une collecte, toutes les cultures) ; null pour une culture isolée. */
  lot: string | null;
  classe: Classe | null;
  plancher: Classe;
  plafond: Classe;
  conditionnel: boolean;
  referentiel_empreinte: string;
  experimental: boolean;
};

export type HistoriqueDTO = {
  parcelle_id: string;
  parcelle: ParcelleV2DTO;
  evaluations: ResumeEvaluationDTO[];
};

export type ObservationDTO = {
  valeur: number | string | boolean | null;
  statut: Statut;
  source: string;
  unite: string;
  incertitude: number | null;
  date: string | null;
};

export type ResultatFacteurDTO = {
  nom: string;
  plancher: Classe;
  plafond: Classe;
  statut: Statut;
  valeur: number | string | boolean | null;
  raison: string;
  seuil_valide: boolean;
};

export type RisqueDTO = {
  code: string;
  niveau: "info" | "attention" | "eleve";
  message: string;
  facteur: string | null;
};

export type EvaluationDTO = {
  id: string;
  parcelle_id: string;
  lot: string | null;
  culture: string;
  evalue_le: string;
  experimental: boolean;
  avertissements: string[];
  moteur_version: string;
  profil_version: string;
  referentiel_empreinte: string;
  notes_entree: string[];
  resultat: {
    classe: Classe | null;
    plancher: Classe;
    plafond: Classe;
    conditionnel: boolean;
    facteurs_limitants: string[];
    facteurs_incertains: string[];
    facteurs: ResultatFacteurDTO[];
    risques: RisqueDTO[];
    donnees_utilisees: Record<string, ObservationDTO>;
    seuils_non_valides: string[];
  };
};

export type ObservationSaisie = {
  valeur: number | string | boolean;
  statut: Exclude<Statut, "inconnu">;
  source?: string;
  unite?: string;
  incertitude?: number;
};

export type CorpsEvaluation = {
  culture: string;
  observations: Record<string, ObservationSaisie>;
  /** AKAL collecte d'abord les données disponibles (sources automatiques). */
  collecte_automatique?: boolean;
};

/** Analyse groupée : sans culture, toutes sont évaluées sur les mêmes données. */
export type CorpsSuggestions = Omit<CorpsEvaluation, "culture">;

/** Un lot : toutes les cultures évaluées sur une même collecte. */
export type SuggestionsDTO = {
  lot: string | null;
  evalue_le: string | null;
  evaluations: EvaluationDTO[];
};

/** Erreur de saisie renvoyée par le backend : {detail, code, champ}. */
export class ErreurSaisieV2 extends ApiError {
  readonly champ: string | null;
  constructor(status: number, message: string, champ: string | null) {
    super(status, message, null, "saisie_invalide");
    this.champ = champ;
  }
}

async function cookieHeader(): Promise<string> {
  const jar = await cookies();
  return jar.getAll().map((c) => `${c.name}=${c.value}`).join("; ");
}

async function lire<T>(chemin: string): Promise<T | null> {
  const res = await fetch(`${API_URL}${chemin}`, {
    headers: { Cookie: await cookieHeader(), ...(await entetesBackendRequete()) },
    cache: "no-store",
  });
  if (res.status === 404) return null;
  if (!res.ok) {
    const { message, fieldErrors } = await lireErreur(res);
    throw new ApiError(res.status, message, fieldErrors);
  }
  return (await res.json()) as T;
}

export async function getReferentielV2(): Promise<ReferentielDTO | null> {
  return lire<ReferentielDTO>("/agriscore-v2/referentiel/");
}

export async function getParcellesV2(q = ""): Promise<ParcelleListeV2DTO[] | null> {
  const qs = q ? `?q=${encodeURIComponent(q)}` : "";
  const data = await lire<{ parcelles: ParcelleListeV2DTO[] }>(`/agriscore-v2/parcelles/${qs}`);
  return data?.parcelles ?? null;
}

export async function getHistoriqueV2(parcelleId: string): Promise<HistoriqueDTO | null> {
  return lire<HistoriqueDTO>(`/agriscore-v2/parcelles/${encodeURIComponent(parcelleId)}/evaluations/`);
}

export async function getEvaluationV2(id: string): Promise<EvaluationDTO | null> {
  return lire<EvaluationDTO>(`/agriscore-v2/evaluations/${encodeURIComponent(id)}/`);
}

async function poster<T>(chemin: string, corps: unknown): Promise<T> {
  const res = await fetchWithAuth(`${API_URL}${chemin}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corps),
  });
  if (!res.ok) {
    let corpsErreur: { detail?: unknown; champ?: unknown } = {};
    try {
      corpsErreur = await res.json();
    } catch {
      // corps non JSON : message générique ci-dessous
    }
    const message = typeof corpsErreur.detail === "string" ? corpsErreur.detail : `Erreur ${res.status}`;
    const champ = typeof corpsErreur.champ === "string" ? corpsErreur.champ : null;
    throw new ErreurSaisieV2(res.status, message, champ);
  }
  return (await res.json()) as T;
}

export async function evaluerV2(parcelleId: string, corps: CorpsEvaluation): Promise<EvaluationDTO> {
  return poster<EvaluationDTO>(`/agriscore-v2/parcelles/${encodeURIComponent(parcelleId)}/evaluations/`, corps);
}

/** Le lot demandé, ou le plus récent du terrain. */
export async function getSuggestionsV2(parcelleId: string, lot?: string): Promise<SuggestionsDTO | null> {
  const qs = lot ? `?lot=${encodeURIComponent(lot)}` : "";
  return lire<SuggestionsDTO>(`/agriscore-v2/parcelles/${encodeURIComponent(parcelleId)}/suggestions/${qs}`);
}

/** Une collecte pour le terrain, puis toutes les cultures évaluées dessus. */
export async function suggererV2(parcelleId: string, corps: CorpsSuggestions): Promise<SuggestionsDTO> {
  return poster<SuggestionsDTO>(`/agriscore-v2/parcelles/${encodeURIComponent(parcelleId)}/suggestions/`, corps);
}
