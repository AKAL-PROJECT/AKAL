// Rapport AgriScore A–E d'une annonce de DÉMONSTRATION — composant serveur,
// affichage seul : tous les libellés (verdicts, effets, vérifications) sont
// déjà produits par le backend à partir des résultats v1/v2. Aucun calcul ici.

import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";
import type { CultureRapport, DimensionRapport, RapportAgriScore } from "@/lib/rapport-agriscore";

const formatMAD = new Intl.NumberFormat("fr-MA", { maximumFractionDigits: 0 });
const formatDate = new Intl.DateTimeFormat("fr-MA", { day: "numeric", month: "long", year: "numeric" });

const TON_APPRECIATION: Record<string, string> = {
  "élevé": "var(--color-foret)",
  moyen: "var(--color-ble-texte, var(--color-secondaire))",
  "limité": "var(--color-terre-texte)",
  indisponible: "var(--color-tertiaire)",
};

const TON_EFFET: Record<string, { fond: string; texte: string }> = {
  favorable: { fond: "var(--color-rosee, #EAF4EE)", texte: "var(--color-foret)" },
  defavorable: { fond: "var(--color-terre-fond)", texte: "var(--color-terre-texte)" },
  incertain: { fond: "var(--color-fond-input)", texte: "var(--color-secondaire)" },
  inconnu: { fond: "var(--color-fond-input)", texte: "var(--color-tertiaire)" },
};

const TON_VERDICT: Record<string, string> = {
  etabli: "var(--color-foret)",
  fourchette: "var(--color-nuit)",
  indetermine: "var(--color-tertiaire)",
};

const carte: CSSProperties = {
  backgroundColor: "white",
  border: "1px solid var(--color-bordure)",
  borderRadius: "var(--radius-card)",
  boxShadow: "var(--shadow-card)",
  padding: "20px",
  breakInside: "avoid",
};

function Section({ lettre, titre, children }: { lettre: string; titre: string; children: ReactNode }) {
  return (
    <section aria-labelledby={`section-${lettre}`} style={{ marginBottom: "32px" }}>
      <h2
        id={`section-${lettre}`}
        className="fiche-section-titre"
        style={{ display: "flex", alignItems: "center", gap: "10px" }}
      >
        <span
          aria-hidden
          style={{
            width: "28px",
            height: "28px",
            borderRadius: "var(--radius-full)",
            backgroundColor: "var(--color-foret)",
            color: "white",
            fontSize: "13px",
            fontWeight: 700,
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            flexShrink: 0,
          }}
        >
          {lettre}
        </span>
        {titre}
      </h2>
      {children}
    </section>
  );
}

function Pastille({ texte, ton }: { texte: string; ton: { fond: string; texte: string } }) {
  return (
    <span
      style={{
        display: "inline-block",
        fontSize: "11.5px",
        fontWeight: 600,
        padding: "2px 9px",
        borderRadius: "var(--radius-full)",
        backgroundColor: ton.fond,
        color: ton.texte,
        whiteSpace: "nowrap",
      }}
    >
      {texte}
    </span>
  );
}

function Liste({ elements, vide }: { elements: string[]; vide: string }) {
  if (!elements.length) return <p style={{ margin: 0, fontSize: "13.5px", color: "var(--color-tertiaire)" }}>{vide}</p>;
  return (
    <ul style={{ margin: 0, paddingLeft: "18px", fontSize: "13.5px", lineHeight: 1.7, color: "var(--color-secondaire)" }}>
      {elements.map((e) => (
        <li key={e}>{e}</li>
      ))}
    </ul>
  );
}

function valeurDimension(d: DimensionRapport): string {
  const v = d.valeur.valeur;
  if (v === null || v === undefined) return "Indisponible";
  return `${typeof v === "number" ? v.toLocaleString("fr-MA") : v}${d.valeur.unite ? ` ${d.valeur.unite}` : ""}`;
}

function CarteCulture({ c }: { c: CultureRapport }) {
  return (
    <article style={{ ...carte, display: "flex", flexDirection: "column", gap: "12px" }} data-testid={`culture-${c.culture}`}>
      <header>
        <h3 style={{ margin: 0, fontSize: "16px", fontWeight: 600, color: "var(--color-nuit)" }}>{c.nom}</h3>
        <div style={{ marginTop: "4px", fontSize: "14px", fontWeight: 600, color: TON_VERDICT[c.verdict.niveau] }}>
          {c.verdict.titre}
        </div>
        <p style={{ margin: "4px 0 0", fontSize: "13px", lineHeight: 1.55, color: "var(--color-secondaire)" }}>
          {c.verdict.explication}
        </p>
      </header>

      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12.5px" }}>
        <caption className="sr-only">Facteurs évalués pour {c.nom}</caption>
        <thead>
          <tr style={{ textAlign: "left", color: "var(--color-tertiaire)" }}>
            <th scope="col" style={{ fontWeight: 500, padding: "4px 6px 4px 0" }}>Facteur</th>
            <th scope="col" style={{ fontWeight: 500, padding: "4px 6px" }}>Valeur</th>
            <th scope="col" style={{ fontWeight: 500, padding: "4px 0 4px 6px" }}>Effet</th>
          </tr>
        </thead>
        <tbody>
          {c.facteurs.map((f) => (
            <tr key={f.facteur} style={{ borderTop: "1px solid var(--color-fond-input)" }}>
              <td style={{ padding: "6px 6px 6px 0", color: "var(--color-texte)" }}>{f.libelle}</td>
              <td style={{ padding: "6px", color: f.statut === "inconnu" ? "var(--color-tertiaire)" : "var(--color-secondaire)" }}>
                {f.valeur}
                {f.statut !== "inconnu" && (
                  <span style={{ color: "var(--color-tertiaire)" }}> · {f.statut === "estime" ? "estimé" : f.statut === "declare" ? "déclaré" : f.statut}</span>
                )}
              </td>
              <td style={{ padding: "6px 0 6px 6px" }}>
                <Pastille texte={f.effet_libelle} ton={TON_EFFET[f.effet]} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {c.facteurs_limitants.length > 0 && (
        <p style={{ margin: 0, fontSize: "13px", color: "var(--color-terre-texte)" }}>
          <strong>Facteurs limitants :</strong> {c.facteurs_limitants.join(", ")}.
        </p>
      )}
      {c.risques.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: "18px", fontSize: "13px", color: "var(--color-secondaire)" }}>
          {c.risques.map((r) => (
            <li key={r.message}>{r.message}</li>
          ))}
        </ul>
      )}
      {c.verifications.length > 0 && (
        <details style={{ fontSize: "13px", color: "var(--color-secondaire)" }}>
          <summary style={{ cursor: "pointer", fontWeight: 600, color: "var(--color-foret)" }}>
            Ajustements et vérifications ({c.verifications.length})
          </summary>
          <ul style={{ margin: "8px 0 0", paddingLeft: "18px", lineHeight: 1.6 }}>
            {c.verifications.map((v) => (
              <li key={v.cle}>
                <strong>{v.titre}.</strong> {v.detail}
              </li>
            ))}
          </ul>
        </details>
      )}
      {c.seuils_experimentaux && (
        <p style={{ margin: 0, fontSize: "11.5px", color: "var(--color-tertiaire)" }}>Seuils expérimentaux — hypothèse de travail.</p>
      )}
    </article>
  );
}

export default function RapportAgriScoreScreen({ rapport }: { rapport: RapportAgriScore }) {
  const { A, B, C, D, E } = rapport.sections;
  const groupes = ["potentiel_agronomique", "etat_vegetation", "accessibilite"] as const;

  return (
    <div style={{ maxWidth: "1100px", margin: "0 auto", padding: "24px 20px 64px" }}>
      <nav aria-label="Fil d'Ariane" style={{ display: "flex", gap: "6px", fontSize: "13px", color: "var(--color-tertiaire)", marginBottom: "16px", flexWrap: "wrap" }}>
        <Link href="/parcelles" style={{ color: "var(--color-tertiaire)", textDecoration: "none" }}>Catalogue</Link>
        <span>/</span>
        <Link href={`/parcelles/${rapport.annonce_slug}`} style={{ color: "var(--color-tertiaire)", textDecoration: "none" }}>{A.annonce}</Link>
        <span>/</span>
        <span style={{ color: "var(--color-texte)" }}>Rapport AgriScore</span>
      </nav>

      <div
        role="note"
        data-testid="mention-fictive"
        style={{
          padding: "12px 16px",
          marginBottom: "20px",
          borderRadius: "var(--radius-card)",
          border: "1px solid var(--color-terre)",
          backgroundColor: "var(--color-terre-fond)",
          color: "var(--color-terre-texte)",
          fontSize: "14px",
          fontWeight: 600,
        }}
      >
        {rapport.mention}
      </div>

      <header style={{ marginBottom: "28px" }}>
        <div style={{ fontSize: "12px", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--color-tertiaire)" }}>
          Rapport AgriScore · généré le {formatDate.format(new Date(rapport.genere_le))}
        </div>
        <h1 style={{ margin: "6px 0 0", fontSize: "clamp(22px, 3vw, 30px)", fontWeight: 600, color: "var(--color-nuit)", lineHeight: 1.25 }}>
          {A.scenario}
        </h1>
      </header>

      <Section lettre="A" titre={A.titre}>
        <div style={{ ...carte, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "14px" }}>
          {[
            ["Annonce", A.annonce],
            ["Surface", `${A.surface_ha} ha`],
            ["Prix affiché (fictif)", `${formatMAD.format(A.prix_mad)} MAD`],
            ["Zone", [A.commune, A.region].filter(Boolean).join(", ") || "—"],
            ["Localisation", A.localisation],
            ["Eau", A.eau ?? "Non renseignée"],
          ].map(([t, v]) => (
            <div key={t}>
              <div style={{ fontSize: "12px", color: "var(--color-tertiaire)" }}>{t}</div>
              <div style={{ fontSize: "14px", color: "var(--color-texte)", marginTop: "2px", lineHeight: 1.45 }}>{v}</div>
            </div>
          ))}
        </div>
      </Section>

      <Section lettre="B" titre={B.titre}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "16px" }}>
          <div style={{ ...carte, display: "flex", flexDirection: "column", gap: "8px" }}>
            <div style={{ fontSize: "13px", color: "var(--color-tertiaire)" }}>Score AgriScore</div>
            <div style={{ fontSize: "44px", fontWeight: 600, lineHeight: 1, color: TON_APPRECIATION[B.appreciation], fontVariantNumeric: "tabular-nums" }}>
              {B.score === null ? "—" : Math.round(B.score)}
              <span style={{ fontSize: "18px", color: "var(--color-tertiaire)" }}> / 100</span>
            </div>
            <div style={{ fontSize: "14px", color: "var(--color-secondaire)" }}>
              Potentiel {B.appreciation} · fiabilité des données {Math.round(B.fiabilite)} %
            </div>
            {B.score_provisoire && B.score_plancher !== null && B.score_plafond !== null && (
              <div style={{ fontSize: "13px", color: "var(--color-terre-texte)" }}>
                Score provisoire : entre {Math.round(B.score_plancher)} et {Math.round(B.score_plafond)} selon les données manquantes.
              </div>
            )}
            {B.potentiel_agronomique?.score !== null && B.potentiel_agronomique?.score !== undefined && (
              <div style={{ fontSize: "13px", color: "var(--color-secondaire)" }}>
                Potentiel agronomique seul (sol, climat, relief) : {Math.round(B.potentiel_agronomique.score)} / 100
              </div>
            )}
          </div>
          <div style={{ ...carte, display: "grid", gap: "12px" }}>
            <div>
              <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-foret)", marginBottom: "4px" }}>Points favorables</div>
              <Liste elements={B.facteurs_favorables} vide="Aucune dimension au niveau « élevé »." />
            </div>
            <div>
              <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-terre-texte)", marginBottom: "4px" }}>Points limitants</div>
              <Liste elements={B.facteurs_limitants} vide="Aucune dimension au niveau « limité »." />
            </div>
            <div>
              <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-secondaire)", marginBottom: "4px" }}>Données manquantes</div>
              <Liste elements={B.donnees_manquantes} vide="Toutes les dimensions sont renseignées." />
            </div>
          </div>
        </div>

        <div style={{ ...carte, marginTop: "16px", overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "13px", minWidth: "560px" }}>
            <caption className="sr-only">Détail des dimensions AgriScore</caption>
            <thead>
              <tr style={{ textAlign: "left", color: "var(--color-tertiaire)" }}>
                <th scope="col" style={{ fontWeight: 500, padding: "6px 8px 6px 0" }}>Dimension</th>
                <th scope="col" style={{ fontWeight: 500, padding: "6px 8px" }}>Donnée</th>
                <th scope="col" style={{ fontWeight: 500, padding: "6px 8px" }}>Note</th>
                <th scope="col" style={{ fontWeight: 500, padding: "6px 8px" }}>Confiance</th>
                <th scope="col" style={{ fontWeight: 500, padding: "6px 0 6px 8px" }}>Lecture</th>
              </tr>
            </thead>
            {groupes.map((g) => (
              <tbody key={g}>
                <tr>
                  <th colSpan={5} scope="colgroup" style={{ textAlign: "left", padding: "12px 0 4px", fontSize: "12px", color: "var(--color-foret)", fontWeight: 600 }}>
                    {B.groupes[g]}
                  </th>
                </tr>
                {B.dimensions.filter((d) => d.groupe === g).map((d) => (
                  <tr key={d.code} style={{ borderTop: "1px solid var(--color-fond-input)" }}>
                    <td style={{ padding: "8px 8px 8px 0", color: "var(--color-texte)", fontWeight: 500 }}>{d.libelle}</td>
                    <td style={{ padding: "8px", color: "var(--color-secondaire)" }}>
                      {d.valeur.libelle} : {valeurDimension(d)}
                    </td>
                    <td style={{ padding: "8px", fontVariantNumeric: "tabular-nums", color: TON_APPRECIATION[d.appreciation] }}>
                      {d.sous_score === null ? "—" : Math.round(d.sous_score)}
                    </td>
                    <td style={{ padding: "8px", fontVariantNumeric: "tabular-nums", color: "var(--color-secondaire)" }}>
                      {d.confiance === null ? "—" : `${Math.round(d.confiance * 100)} %`}
                    </td>
                    <td style={{ padding: "8px 0 8px 8px", color: "var(--color-secondaire)" }}>{d.appreciation}</td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
          <p style={{ margin: "12px 0 0", fontSize: "12.5px", lineHeight: 1.6, color: "var(--color-tertiaire)" }}>{B.lecture}</p>
        </div>
      </Section>

      <Section lettre="C" titre={C.titre}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "12px" }}>
          {C.constats.map((k) => (
            <div key={k.facteur} style={{ ...carte, padding: "14px 16px", borderStyle: k.inconnu ? "dashed" : "solid" }} data-inconnu={k.inconnu || undefined}>
              <div style={{ fontSize: "12.5px", color: "var(--color-tertiaire)" }}>{k.libelle}</div>
              <div style={{ fontSize: "16px", fontWeight: 600, marginTop: "2px", color: k.inconnu ? "var(--color-tertiaire)" : "var(--color-nuit)" }}>
                {k.valeur}
              </div>
              <div style={{ fontSize: "12px", marginTop: "2px", color: k.inconnu ? "var(--color-terre-texte)" : "var(--color-tertiaire)" }}>
                {k.inconnu ? "Donnée inconnue — non remplacée" : `Donnée ${k.statut_libelle}`}
              </div>
              {k.note && <p style={{ margin: "6px 0 0", fontSize: "12px", lineHeight: 1.5, color: "var(--color-tertiaire)" }}>{k.note}</p>}
            </div>
          ))}
        </div>
        {C.remarques.length > 0 && (
          <div style={{ ...carte, marginTop: "12px" }}>
            <Liste elements={C.remarques} vide="" />
          </div>
        )}
      </Section>

      <Section lettre="D" titre={D.titre}>
        <p style={{ margin: "0 0 14px", fontSize: "13px", color: "var(--color-terre-texte)" }}>{D.avertissement}</p>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: "16px" }}>
          {D.cultures.map((c) => (
            <CarteCulture key={c.culture} c={c} />
          ))}
        </div>
      </Section>

      <Section lettre="E" titre={E.titre}>
        <div style={{ ...carte, display: "flex", flexDirection: "column", gap: "14px" }}>
          <div style={{ fontSize: "14.5px", lineHeight: 1.7, color: "var(--color-texte)" }}>
            {E.synthese.map((p) => (
              <p key={p} style={{ margin: "0 0 6px" }}>{p}</p>
            ))}
          </div>
          {E.donnees_a_completer.length > 0 && (
            <div>
              <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-secondaire)", marginBottom: "4px" }}>Données à compléter</div>
              <Liste elements={E.donnees_a_completer} vide="" />
            </div>
          )}
          {E.prochaines_etapes.length > 0 && (
            <div>
              <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-secondaire)", marginBottom: "4px" }}>Prochaines vérifications</div>
              <Liste elements={E.prochaines_etapes.map((e) => `${e.titre} — ${e.detail}`)} vide="" />
            </div>
          )}
          <p
            data-testid="avertissement-final"
            style={{ margin: 0, padding: "12px 14px", borderRadius: "var(--radius-sm)", backgroundColor: "var(--color-fond-input)", fontSize: "12.5px", lineHeight: 1.6, color: "var(--color-secondaire)" }}
          >
            {E.avertissement}
          </p>
        </div>
      </Section>

      <footer style={{ fontSize: "11.5px", color: "var(--color-tertiaire)", lineHeight: 1.6, wordBreak: "break-all" }}>
        Version {rapport.version_rapport} · empreinte du rapport {rapport.empreinte_contenu.slice(0, 16)}… · empreinte des
        observations {rapport.empreinte_observations.slice(0, 16)}… · moteur {String(rapport.provenance.moteur_v2 ?? "")} ·
        profils {String(rapport.provenance.profils_cultures ?? "")} · aucune collecte externe.
      </footer>
    </div>
  );
}
