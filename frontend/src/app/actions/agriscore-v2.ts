"use server";

// Server Actions de l'outil interne AgriScore v2 (/agriscore-v2/[parcelleId]).
// Toutes les règles (validation, calcul, permissions) vivent côté backend
// (agriscore_v2/) : ici on relaie et on rafraîchit la page.

import { revalidatePath } from "next/cache";
import { ApiError } from "@/lib/api";
import {
  ErreurSaisieV2,
  evaluerV2,
  getEvaluationV2,
  getSuggestionsV2,
  suggererV2,
  type CorpsEvaluation,
  type CorpsSuggestions,
  type EvaluationDTO,
  type SuggestionsDTO,
} from "@/lib/agriscore-v2-api";

export type ResultatActionV2 =
  | { ok: true; evaluation: EvaluationDTO }
  | { ok: false; error: string; champ?: string | null };

export type ResultatSuggestionsV2 =
  | { ok: true; suggestions: SuggestionsDTO }
  | { ok: false; error: string; champ?: string | null };

function erreur(err: unknown): { ok: false; error: string; champ?: string | null } {
  if (err instanceof ErreurSaisieV2) return { ok: false, error: err.message, champ: err.champ };
  if (err instanceof ApiError) return { ok: false, error: err.message };
  return { ok: false, error: "Une erreur est survenue. Réessayez." };
}

export async function evaluerV2Action(parcelleId: string, corps: CorpsEvaluation): Promise<ResultatActionV2> {
  try {
    const evaluation = await evaluerV2(parcelleId, corps);
    revalidatePath(`/agriscore-v2/${parcelleId}`);
    revalidatePath("/agriscore-v2");
    return { ok: true, evaluation };
  } catch (err) {
    return erreur(err);
  }
}

export async function chargerEvaluationV2Action(id: string): Promise<ResultatActionV2> {
  try {
    const evaluation = await getEvaluationV2(id);
    return evaluation ? { ok: true, evaluation } : { ok: false, error: "Évaluation introuvable." };
  } catch (err) {
    return erreur(err);
  }
}

/** Analyse du terrain : une collecte, toutes les cultures. */
export async function suggererV2Action(parcelleId: string, corps: CorpsSuggestions): Promise<ResultatSuggestionsV2> {
  try {
    const suggestions = await suggererV2(parcelleId, corps);
    revalidatePath(`/agriscore-v2/${parcelleId}`);
    revalidatePath("/agriscore-v2");
    return { ok: true, suggestions };
  } catch (err) {
    return erreur(err);
  }
}

/** Réouvre une analyse précédente (toutes ses cultures). */
export async function chargerSuggestionsV2Action(parcelleId: string, lot: string): Promise<ResultatSuggestionsV2> {
  try {
    const suggestions = await getSuggestionsV2(parcelleId, lot);
    return suggestions?.evaluations.length ? { ok: true, suggestions } : { ok: false, error: "Analyse introuvable." };
  } catch (err) {
    return erreur(err);
  }
}
