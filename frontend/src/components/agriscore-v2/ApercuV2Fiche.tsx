// Aperçu AgriScore v2 (EXPÉRIMENTAL) sur la fiche d'une parcelle.
//
// Rendu seulement pour les comptes habilités (`peut_agriscore_v2`, cf.
// app/parcelles/[slug]/page.tsx qui charge les données côté serveur) : c'est
// un outil interne, jamais montré au public. Affiche la dernière évaluation
// de chaque culture et renvoie vers l'outil complet pour évaluer / détailler.
// Aucune classe n'est recalculée ici : on lit le résumé renvoyé par l'API.

import Link from "next/link";
import { ArrowRight } from "@/components/icons/Icons";
import type { ResumeEvaluationDTO } from "@/lib/agriscore-v2-api";
import { COULEUR_CLASSE, badgeAgriScore, titreResultat } from "@/lib/agriscore-v2-presentation";

export type ApercuV2 = {
  parcelleId: string;
  /** Dernière évaluation par culture (cf. dernieresParCulture). */
  evaluations: ResumeEvaluationDTO[];
  /** code culture → nom affiché (référentiel du moteur). */
  nomsCultures: Record<string, string>;
};

const formatDate = new Intl.DateTimeFormat("fr-MA", { day: "numeric", month: "short", year: "numeric" });

export function ApercuV2Fiche({ apercu }: { apercu: ApercuV2 }) {
  const { parcelleId, evaluations, nomsCultures } = apercu;
  return (
    <section
      aria-labelledby="apercu-v2-titre"
      style={{
        borderRadius: "var(--radius-card)",
        border: "1px dashed var(--color-terre)",
        background: "white",
        padding: "16px 20px",
        display: "flex",
        flexDirection: "column",
        gap: 12,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <h2 id="apercu-v2-titre" style={{ fontSize: 14, fontWeight: 600, color: "var(--color-nuit)", margin: 0 }}>
          Compatibilité des cultures
        </h2>
        <span
          style={{
            fontSize: 11, fontWeight: 600, padding: "2px 8px", borderRadius: 999,
            backgroundColor: "var(--color-terre-fond)", color: "var(--color-terre-texte)",
          }}
        >
          Expérimental · visible en interne uniquement
        </span>
      </div>

      {evaluations.length === 0 ? (
        <p style={{ margin: 0, fontSize: 13, color: "var(--color-secondaire)" }}>
          Aucune évaluation des cultures pour cette parcelle.
        </p>
      ) : (
        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 8 }}>
          {evaluations.map((e) => {
            const couleur = e.classe ? COULEUR_CLASSE[e.classe] : null;
            return (
              <li key={e.id} style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <span
                  style={{
                    minWidth: 52, textAlign: "center", padding: "4px 8px", borderRadius: "var(--radius-sm)",
                    fontSize: 13, fontWeight: 700,
                    backgroundColor: couleur?.fond ?? "var(--color-rosee)",
                    color: couleur?.texte ?? "var(--color-nuit)",
                  }}
                >
                  {badgeAgriScore(e)}
                </span>
                <span style={{ flex: 1, fontSize: 14 }}>
                  <strong>{nomsCultures[e.culture] ?? e.culture}</strong> — {titreResultat(e)}
                  {e.conditionnel && " (sous conditions)"}
                </span>
                <span style={{ fontSize: 12, color: "var(--color-secondaire)", whiteSpace: "nowrap" }}>
                  {formatDate.format(new Date(e.evalue_le))}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      <Link
        href={`/agriscore-v2/${parcelleId}`}
        className="akal-focusable"
        style={{
          alignSelf: "flex-start", display: "flex", alignItems: "center", gap: 6,
          fontSize: 14, fontWeight: 600, color: "var(--color-foret)", textDecoration: "none",
        }}
      >
        {evaluations.length === 0 ? "Évaluer les cultures" : "Ouvrir l'évaluation des cultures"}
        <ArrowRight size={14} />
      </Link>
    </section>
  );
}
