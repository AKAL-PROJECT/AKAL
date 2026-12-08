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
  type CorpsEvaluation,
  type EvaluationDTO,
} from "@/lib/agriscore-v2-api";

export type ResultatActionV2 =
  | { ok: true; evaluation: EvaluationDTO }
  | { ok: false; error: string; champ?: string | null };

function erreur(err: unknown): ResultatActionV2 {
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
