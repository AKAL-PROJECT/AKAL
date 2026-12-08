import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { getCurrentUser } from "@/lib/auth-api";
import { getHistoriqueV2, getReferentielV2, getSuggestionsV2 } from "@/lib/agriscore-v2-api";
import { AgriScoreV2Screen } from "@/components/agriscore-v2/AgriScoreV2Screen";

export const metadata: Metadata = { title: "Compatibilité des cultures (expérimental) • AKAL" };

export default async function EvaluationParcelleV2Page({ params }: { params: Promise<{ parcelleId: string }> }) {
  const { parcelleId } = await params;
  const utilisateur = await getCurrentUser();
  if (!utilisateur) redirect(`/connexion?next=/agriscore-v2/${parcelleId}`);
  if (!utilisateur.peut_agriscore_v2) redirect("/");

  const [referentiel, historique, analyse] = await Promise.all([
    getReferentielV2().catch(() => null),
    getHistoriqueV2(parcelleId).catch(() => null),
    getSuggestionsV2(parcelleId).catch(() => null),
  ]);
  if (!referentiel || !historique) notFound();

  return (
    <AgriScoreV2Screen
      referentiel={referentiel}
      parcelle={historique.parcelle}
      historique={historique.evaluations}
      analyseInitiale={analyse?.evaluations.length ? analyse : null}
    />
  );
}
