import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { getCurrentUser } from "@/lib/auth-api";
import { getParcellesV2 } from "@/lib/agriscore-v2-api";
import { ListeParcellesV2 } from "@/components/agriscore-v2/ListeParcellesV2";

export const metadata: Metadata = {
  title: "Compatibilité des cultures (expérimental) • AKAL",
  description: "Outil interne : aptitude FAO S1/S2/S3/N des parcelles.",
};

export default async function AgriScoreV2Page({ searchParams }: { searchParams: Promise<{ q?: string }> }) {
  const { q = "" } = await searchParams;
  const utilisateur = await getCurrentUser();
  if (!utilisateur) redirect("/connexion?next=/agriscore-v2");
  if (!utilisateur.peut_agriscore_v2) redirect("/");

  const parcelles = await getParcellesV2(q).catch(() => null);
  if (parcelles === null) notFound();

  return <ListeParcellesV2 parcelles={parcelles} q={q} />;
}
