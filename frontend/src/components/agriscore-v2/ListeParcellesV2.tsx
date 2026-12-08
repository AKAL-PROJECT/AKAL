// AgriScore v2 — choix du terrain à évaluer (étape 0 du parcours).
// Server Component : la recherche est un simple formulaire GET (?q=).
import Link from "next/link";
import { EtatVide } from "@/components/EtatVide";
import { BandeauExperimental } from "./BandeauExperimental";
import type { ParcelleListeV2DTO } from "@/lib/agriscore-v2-api";
import { LIBELLE_PRECISION } from "@/lib/agriscore-v2-presentation";
import s from "./agriscore-v2.module.css";

const formatDate = new Intl.DateTimeFormat("fr-MA", { dateStyle: "medium" });
const LIBELLE_EAU = { irriguee: "Irriguée", bour: "Non irriguée (bour)", mixte: "Eau : mixte" } as const;

export function ListeParcellesV2({ parcelles, q }: { parcelles: ParcelleListeV2DTO[]; q: string }) {
  return (
    <div className={s.page} style={{ maxWidth: 860 }}>
      <span className={s.surtitre}>
        AgriScore · potentiel agricole <span className={s.pastilleExperimental}>Expérimental</span>
      </span>
      <h1 className={s.titre}>Quel terrain voulez-vous évaluer ?</h1>
      <p className={s.sousTitre} style={{ marginBottom: 18, lineHeight: 1.55 }}>
        Choisissez un terrain puis une culture (blé, olivier, agrumes…) : AKAL réunit lui-même les informations disponibles
        sur le sol, le climat, le relief et l&apos;eau, et calcule l&apos;AgriScore. Vous n&apos;avez rien à renseigner.
      </p>
      <BandeauExperimental />

      <form method="get" role="search" className={s.recherche}>
        <label htmlFor="q" className="sr-only">Rechercher un terrain</label>
        <input id="q" name="q" defaultValue={q} placeholder="Titre d'annonce ou commune…" className="input" />
        <button type="submit" className="btn-primary">Rechercher</button>
      </form>

      {parcelles.length === 0 ? (
        <EtatVide titre="Aucun terrain" description={q ? `Aucun résultat pour « ${q} ».` : "Aucun terrain disponible."} />
      ) : (
        <ul className={s.listeParcelles}>
          {parcelles.map((p) => (
            <li key={p.id}>
              <Link href={`/agriscore-v2/${p.id}`} className={`${s.parcelle} akal-focusable`}>
                <div style={{ flex: "1 1 260px", minWidth: 0, display: "flex", flexDirection: "column", gap: 4 }}>
                  <span style={{ fontSize: 16, fontWeight: 600, color: "var(--color-nuit)" }}>{p.titre ?? "Terrain sans annonce"}</span>
                  <span style={{ fontSize: 13.5, color: "var(--color-secondaire)" }}>
                    {[p.commune, `${Number(p.surface_ha).toLocaleString("fr-FR")} ha`, p.acces_eau && LIBELLE_EAU[p.acces_eau]].filter(Boolean).join(" · ")}
                  </span>
                  {p.precision_localisation !== "parcelle" && (
                    <span style={{ fontSize: 12.5, color: "var(--color-terre-texte)" }}>
                      {LIBELLE_PRECISION[p.precision_localisation]} : analyse automatique limitée
                    </span>
                  )}
                </div>
                <span style={{ fontSize: 13, color: "var(--color-tertiaire)" }}>
                  {p.nb_evaluations === 0 || !p.derniere_evaluation
                    ? "Pas encore évalué"
                    : `${p.nb_evaluations} évaluation${p.nb_evaluations > 1 ? "s" : ""} · dernière le ${formatDate.format(new Date(p.derniere_evaluation))}`}
                </span>
                <span style={{ fontSize: 14, color: "var(--color-foret)", fontWeight: 600 }}>Voir l&apos;AgriScore →</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
