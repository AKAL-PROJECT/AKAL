import type { Metadata } from "next";
import { notFound } from "next/navigation";
import RapportAgriScoreScreen from "@/components/parcelles/rapport/RapportAgriScoreScreen";
import { getRapportAgriScore } from "@/lib/rapport-agriscore";

// Rapport AgriScore A–E — annonces de DÉMONSTRATION uniquement (le backend
// renvoie 404 pour toute annonce réelle ou si la démonstration est désactivée).
export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }): Promise<Metadata> {
  const { slug } = await params;
  const rapport = await getRapportAgriScore(slug);
  if (!rapport) return { title: "AKAL" };
  return {
    title: `Rapport AgriScore (démonstration) — ${rapport.sections.A.annonce} — AKAL`,
    description: "Rapport AgriScore d'une parcelle de démonstration : données entièrement fictives.",
    robots: { index: false, follow: false },
  };
}

export default async function RapportAgriScorePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const rapport = await getRapportAgriScore(slug);
  if (!rapport) notFound();
  return <RapportAgriScoreScreen rapport={rapport} />;
}
