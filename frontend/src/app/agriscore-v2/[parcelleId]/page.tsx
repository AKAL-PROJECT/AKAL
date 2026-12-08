import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { getCurrentUser } from "@/lib/auth-api";
import { getEvaluationV2, getHistoriqueV2, getReferentielV2 } from "@/lib/agriscore-v2-api";
import { AgriScoreV2Screen } from "@/components/agriscore-v2/AgriScoreV2Screen";

export const metadata: Metadata = { title: "Évaluation AgriScore v2 (expérimental) • AKAL" };

export default async function EvaluationParcelleV2Page({ params }: { params: Promise<{ parcelleId: string }> }) {
  const { parcelleId } = await params;
  const utilisateur = await getCurrentUser();
  if (!utilisateur) redirect(`/connexion?next=/agriscore-v2/${parcelleId}`);
  if (!utilisateur.peut_agriscore_v2) redirect("/");

  const [referentiel, historique] = await Promise.all([
    getReferentielV2().catch(() => null),
    getHistoriqueV2(parcelleId).catch(() => null),
  ]);
  if (!referentiel || !historique) notFound();

  // La plus récente est ouverte d'emblée : on reprend là où on s'était arrêté.
  const derniere = historique.evaluations[0]
    ? await getEvaluationV2(historique.evaluations[0].id).catch(() => null)
    : null;

  return (
    <AgriScoreV2Screen
      referentiel={referentiel}
      parcelle={historique.parcelle}
      historique={historique.evaluations}
      evaluationInitiale={derniere}
    />
  );
}
