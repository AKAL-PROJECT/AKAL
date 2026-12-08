// Résultat d'une évaluation AgriScore v2 — l'élément central de l'écran.
//
// Ordre de lecture d'un investisseur :
//   1. le score (badge + verdict + échelle), pour quelle culture ;
//   2. la fiabilité des données sur lesquelles il repose ;
//   3. pourquoi (ce qui joue en faveur / pèse / reste trop incertain) ;
//   4. ce qui manque encore et comment l'obtenir ;
//   5. les risques, à part ;
//   6. les informations utilisées, leur source, leur date, leur fiabilité ;
//   7. mentions, puis le raisonnement détaillé du moteur (replié).
//
// Tout est LU dans la réponse du moteur : aucune classe n'est recalculée et
// un résultat indéterminé reste affiché comme tel.
import type {
  Classe,
  EvaluationDTO,
  PrecisionLocalisation,
  ReferentielDTO,
  ResultatFacteurDTO,
} from "@/lib/agriscore-v2-api";
import {
  CLASSES,
  COULEUR_CLASSE,
  LIBELLE_CLASSE,
  LIBELLE_EFFET,
  LIBELLE_NIVEAU_RISQUE,
  LIBELLE_STATUT,
  POTENTIEL,
  badgeAgriScore,
  effetFacteur,
  fiabilite,
  formaterValeur,
  fraicheur,
  libelleFacteur,
  manques,
  provenance,
  recommandations,
  titreFourchette,
  verdict,
  type Effet,
  type SousCondition,
} from "@/lib/agriscore-v2-presentation";
import s from "./agriscore-v2.module.css";

const formatDateHeure = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });

/** Les 4 classes côte à côte ; celles comprises entre plafond et plancher sont colorées. */
export function EchelleClasses({ plafond, plancher, petite = false }: { plafond: Classe; plancher: Classe; petite?: boolean }) {
  const debut = CLASSES.indexOf(plafond);
  const fin = CLASSES.indexOf(plancher);
  const libelle = plafond === plancher ? `Classe ${plafond}` : `Fourchette de ${plafond} à ${plancher}`;
  return (
    <div role="img" aria-label={libelle} className={petite ? s.echellePetite : s.echelle} data-plafond={plafond} data-plancher={plancher}>
      {CLASSES.map((c, i) => {
        const actif = i >= debut && i <= fin;
        return (
          <div key={c} className={`${s.cran} ${actif ? s.cranActif : ""}`} style={actif ? { backgroundColor: COULEUR_CLASSE[c].fond } : undefined}>
            {c}
            {!petite && <span>{POTENTIEL[c]}</span>}
          </div>
        );
      })}
    </div>
  );
}

// Couleur de chaque statut de preuve (barre de fiabilité, pastilles) —
// volontairement distincte des couleurs de classe.
const COULEUR_STATUT: Record<string, string> = {
  verifie: "var(--color-foret)",
  mesure: "var(--color-foret)",
  observe: "var(--color-info)",
  estime: "var(--color-info)",
  declare: "var(--color-ble)",
  inconnu: "var(--color-bordure)",
};
const ORDRE_STATUT = ["verifie", "mesure", "observe", "estime", "declare", "inconnu"] as const;

function styleBadge(plafond: Classe, plancher: Classe, indetermine: boolean): React.CSSProperties {
  if (indetermine) return { background: "var(--color-fond-input)", color: "var(--color-nuit)" };
  if (plafond === plancher) return { background: COULEUR_CLASSE[plafond].fond, color: "white" };
  return {
    background: `linear-gradient(135deg, ${COULEUR_CLASSE[plafond].fond}, ${COULEUR_CLASSE[plancher].fond})`,
    color: "white",
  };
}

function detailEffet(f: ResultatFacteurDTO, effet: Effet): string {
  const statut = LIBELLE_STATUT[f.statut].toLowerCase();
  if (effet === "defavorable") {
    return `au mieux « ${POTENTIEL[f.plafond].toLowerCase()} » (${f.plafond}) pour ce critère · donnée ${statut}.`;
  }
  if (f.plancher === f.plafond) return `${POTENTIEL[f.plafond].toLowerCase()} (${f.plafond}) · donnée ${statut}.`;
  return `entre « ${POTENTIEL[f.plafond].toLowerCase()} » et « ${POTENTIEL[f.plancher].toLowerCase()} » (${f.plafond} à ${f.plancher}) · donnée ${statut}.`;
}

const PUCE_EFFET: Record<Effet, { classe: string; symbole: string }> = {
  favorable: { classe: s.pucePositive, symbole: "✓" },
  defavorable: { classe: s.puceLimite, symbole: "!" },
  incertain: { classe: s.puceInconnue, symbole: "~" },
  inconnu: { classe: s.puceInconnue, symbole: "?" },
};

export function ResultatV2({
  evaluation,
  nomCulture,
  referentiel,
  precision,
  onRelancer,
  enCours = false,
  sousCondition = null,
}: {
  evaluation: EvaluationDTO;
  nomCulture: string;
  referentiel: Pick<ReferentielDTO, "sources_automatiques" | "facteurs_sans_source">;
  precision: PrecisionLocalisation;
  onRelancer?: () => void;
  enCours?: boolean;
  /** Ce que donneraient les seules données connues, et à quelle condition. */
  sousCondition?: SousCondition | null;
}) {
  const r = evaluation.resultat;
  const v = verdict(r);
  const fiab = fiabilite(r.facteurs);
  const parEffet = (e: Effet) => r.facteurs.filter((f) => effetFacteur(f) === e);
  // Ce qui pèse d'abord, le plus pénalisant en tête ; puis ce qui aide ; puis le flou.
  const expliques = [
    ...parEffet("defavorable").sort((a, b) => CLASSES.indexOf(b.plafond) - CLASSES.indexOf(a.plafond)),
    ...parEffet("favorable"),
    ...parEffet("incertain"),
  ];
  const absents = manques(r.facteurs, referentiel, precision);
  const aFaire = recommandations(evaluation, precision, referentiel.sources_automatiques);
  const sources = referentiel.sources_automatiques;
  // Données annexes (eau d'irrigation, gel…) : lues par le moteur sans être des facteurs classés.
  const nomsFacteurs = new Set(r.facteurs.map((f) => f.nom));
  const annexes = Object.entries(r.donnees_utilisees)
    .filter(([nom, obs]) => !nomsFacteurs.has(nom) && obs.statut !== "inconnu")
    .map(([nom]) => nom);
  const indetermine = v.niveau === "indetermine";
  // Facteurs incertains qui fixent à eux seuls le pire cas global (plancher).
  const bloquants = r.facteurs_incertains
    .map((nom) => r.facteurs.find((f) => f.nom === nom))
    .filter((f): f is ResultatFacteurDTO => !!f && f.plancher === r.plancher);
  const badge = badgeAgriScore(r);

  return (
    <article className={`${s.panneau} ${s.resultat}`} aria-labelledby="titre-resultat" data-niveau={v.niveau}>
      {/* ── 1. Le score ─────────────────────────────────────────────── */}
      <div className={s.hero}>
        <div className={s.badge} style={styleBadge(r.plafond, r.plancher, indetermine)} data-badge={badge}>
          <span className={s.badgeMarque}>AgriScore</span>
          <span className={s.badgeValeur} aria-hidden="true">{badge}</span>
          <span className={s.badgeNiveau}>
            {v.niveau === "etabli" ? "Classe établie" : indetermine ? "Indéterminé" : "Fourchette"}
          </span>
        </div>
        <div className={s.heroTexte}>
          <p className={s.heroCulture}>
            Potentiel agricole pour <strong>{nomCulture}</strong>
          </p>
          <h2 id="titre-resultat" className={s.verdict}>{v.titre}</h2>
          <p className={s.verdictExplication}>{v.explication}</p>
          {sousCondition && (
            <p className={s.sousCondition} data-sous-condition>
              <strong>
                {sousCondition.conditions.map((c) => c.texte).join(" et ").replace(/^s/, "S")} :{" "}
                {titreFourchette(sousCondition.plafond, sousCondition.plancher).toLowerCase()} (
                {sousCondition.plafond === sousCondition.plancher ? sousCondition.plafond : `${sousCondition.plafond} à ${sousCondition.plancher}`}).
              </strong>{" "}
              {sousCondition.conditions.map((c) => c.detail).filter(Boolean).map((d) => `Cette culture reste ${d}.`).join(" ")}{" "}
              Le pire cas ci-dessous reste affiché tant que l&apos;information manque.
            </p>
          )}
          {bloquants.length > 0 && (
            <p className={s.bloquants}>
              <strong>Ce qui empêche de conclure :</strong>{" "}
              {bloquants.map((f) => `${libelleFacteur(f.nom).toLowerCase()} (${f.statut === "inconnu" ? "inconnue" : LIBELLE_STATUT[f.statut].toLowerCase()})`).join(", ")}.
            </p>
          )}
        </div>
      </div>

      <EchelleClasses plafond={r.plafond} plancher={r.plancher} />
      <div className={s.echelleLegende} aria-hidden="true">
        <span>Meilleur</span>
        <span>Moins bon</span>
      </div>

      {/* ── 2. Fiabilité des données ────────────────────────────────── */}
      <div className={s.fiabilite} data-fiabilite={fiab.niveau}>
        <div className={s.fiabiliteTete}>
          <span className={s.fiabiliteLibelle}>Fiabilité des données</span>
          <strong>{fiab.titre}</strong>
        </div>
        <div className={s.fiabiliteBarre} aria-hidden="true">
          {ORDRE_STATUT.flatMap((st) =>
            Array.from({ length: fiab.parStatut[st] ?? 0 }, (_, i) => (
              <span key={`${st}-${i}`} style={{ background: COULEUR_STATUT[st] }} title={LIBELLE_STATUT[st]} />
            )),
          )}
        </div>
        <p className={s.fiabiliteDetail}>{fiab.detail}</p>
      </div>

      <div className={s.meta}>
        <span>Analyse du {formatDateHeure.format(new Date(evaluation.evalue_le))}</span>
        {onRelancer && (
          <button type="button" className={s.lienSecondaire} onClick={onRelancer} disabled={enCours}>
            {enCours ? "Analyse en cours…" : "Mettre à jour l'analyse"}
          </button>
        )}
      </div>

      <div className={s.colonnes}>
        {/* ── 3. Pourquoi ce résultat ──────────────────────────────── */}
        <section className={s.bloc} aria-labelledby="bloc-pourquoi">
          <h3 id="bloc-pourquoi" className={s.blocTitre}>Pourquoi ce résultat</h3>
          {expliques.length === 0 ? (
            <p className={s.blocAide}>Aucune information exploitable pour l&apos;instant : rien ne permet encore de juger ce terrain.</p>
          ) : (
            <ul className={s.liste}>
              {expliques.map((f) => {
                const effet = effetFacteur(f);
                return (
                  <li key={f.nom} className={s.item} data-effet={effet}>
                    <span className={`${s.puce} ${PUCE_EFFET[effet].classe}`} aria-hidden="true">{PUCE_EFFET[effet].symbole}</span>
                    <span className={s.itemTexte}>
                      <span>
                        <span className={s.itemTitre}>{libelleFacteur(f.nom)}</span> · {formaterValeur(f.nom, f.valeur)}
                        {r.facteurs_limitants.includes(f.nom) && <span className={s.etiquette}>facteur limitant</span>}
                      </span>
                      <span className={s.itemDetail}>
                        <span className={s.effet}>{LIBELLE_EFFET[effet]}</span> : {detailEffet(f, effet)}
                      </span>
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        {/* ── 4. Ce qui manque ─────────────────────────────────────── */}
        <section className={s.bloc} aria-labelledby="bloc-manque">
          <h3 id="bloc-manque" className={s.blocTitre}>
            {absents.length ? `Ce qui manque encore (${absents.length})` : "Ce qui manque encore"}
          </h3>
          {absents.length === 0 ? (
            <p className={s.blocAide}>Toutes les informations utilisées par AgriScore sont renseignées.</p>
          ) : (
            <ul className={s.liste}>
              {absents.map((m) => (
                <li key={m.nom} className={s.item}>
                  <span className={`${s.puce} ${s.puceInconnue}`} aria-hidden="true">?</span>
                  <span className={s.itemTexte}>
                    <span className={s.itemTitre}>{libelleFacteur(m.nom)}</span>
                    <span className={s.itemDetail}>{m.pourquoi}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}

          {aFaire.length > 0 && (
            <>
              <h4 className={s.sousTitreBloc}>Pour affiner l&apos;évaluation</h4>
              <ol className={s.liste}>
                {aFaire.map((vf, i) => (
                  <li key={vf.cle} className={s.item}>
                    <span className={`${s.puce} ${s.puceAction}`} aria-hidden="true">{i + 1}</span>
                    <span className={s.itemTexte}>
                      <span className={s.itemTitre}>{vf.titre}</span>
                      <span className={s.itemDetail}>
                        {vf.detail}
                        {vf.facteurs.length > 0 && ` Précise : ${vf.facteurs.map((f) => libelleFacteur(f).toLowerCase()).join(", ")}.`}
                      </span>
                    </span>
                  </li>
                ))}
              </ol>
            </>
          )}
        </section>
      </div>

      {/* ── 5. Risques (indépendants du score) ──────────────────────── */}
      {r.risques.length > 0 && (
        <section className={s.bloc} aria-labelledby="bloc-risques">
          <h3 id="bloc-risques" className={s.blocTitre}>Risques à prendre en compte</h3>
          <p className={s.blocAide}>Ils ne changent pas le score : ce sont des points de vigilance.</p>
          <ul className={s.liste}>
            {r.risques.map((risque) => (
              <li
                key={risque.code}
                className={`${s.risque} ${risque.niveau === "eleve" ? s.risqueEleve : risque.niveau === "info" ? s.risqueInfo : ""}`}
              >
                <span className={s.risqueNiveau}>{LIBELLE_NIVEAU_RISQUE[risque.niveau]}</span>
                <span>{risque.message}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* ── 6. Informations utilisées ──────────────────────────────── */}
      <section className={s.bloc} aria-labelledby="bloc-donnees">
        <h3 id="bloc-donnees" className={s.blocTitre}>Informations utilisées</h3>
        <p className={s.blocAide}>
          Ce qu&apos;AKAL a réuni pour ce terrain, d&apos;où cela vient et à quel point on peut s&apos;y fier.
        </p>
        <table className={s.donnees}>
          <thead>
            <tr>
              <th scope="col">Information</th>
              <th scope="col">Valeur</th>
              <th scope="col">Provenance</th>
              <th scope="col">Fiabilité</th>
              <th scope="col">Effet</th>
            </tr>
          </thead>
          <tbody>
            {[...r.facteurs.map((f) => f.nom), ...annexes].map((nom) => {
              const facteur = r.facteurs.find((f) => f.nom === nom);
              const obs = r.donnees_utilisees[nom];
              const prov = provenance(obs, sources);
              const date = fraicheur(obs, sources);
              const statut = obs?.statut ?? "inconnu";
              return (
                <tr key={nom} data-facteur={nom} data-origine={prov.origine}>
                  <th scope="row" data-label="Information">{libelleFacteur(nom)}</th>
                  <td data-label="Valeur"><div>{statut === "inconnu" ? "—" : formaterValeur(nom, obs.valeur)}</div></td>
                  <td data-label="Provenance"><div>
                    <span className={s.provenance}>
                      {prov.origine === "akal" && <span className={s.marqueAkal}>AKAL</span>}
                      {prov.libelle}
                    </span>
                    {prov.detail && <span className={s.provenanceDetail}>{prov.detail}</span>}
                    {date && <span className={s.provenanceDetail}>{date}</span>}
                  </div></td>
                  <td data-label="Fiabilité">
                    <div><span className={s.statut} style={{ borderColor: COULEUR_STATUT[statut] }}>{LIBELLE_STATUT[statut]}</span></div>
                  </td>
                  <td data-label="Effet"><div>{facteur ? LIBELLE_EFFET[effetFacteur(facteur)] : "Information complémentaire"}</div></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>

      {/* ── 7. Mentions ─────────────────────────────────────────────── */}
      <div className={s.mentions}>
        {evaluation.avertissements.map((a) => (
          <p key={a} className={s.mentionExperimentale} style={{ margin: 0 }} role="note">⚠ {a}</p>
        ))}
        <p style={{ margin: 0 }}>
          AgriScore évalue l&apos;aptitude agronomique du terrain pour une culture. Il ne dit rien du rendement,
          des prix ni de la rentabilité d&apos;un investissement.
        </p>
      </div>

      {/* Raisonnement complet du moteur, pour qui veut comprendre */}
      <details className={s.detail}>
        <summary>Voir le raisonnement détaillé</summary>
        <ul className={s.detailListe}>
          {r.facteurs.map((f) => {
            const source = r.donnees_utilisees[f.nom]?.source;
            return (
              <li key={f.nom} className={s.detailLigne}>
                <span className={s.detailNom}>
                  {libelleFacteur(f.nom)}
                  <span className={s.detailMeta} style={{ fontWeight: 400 }}>
                    {" — "}{formaterValeur(f.nom, f.valeur)} · {LIBELLE_STATUT[f.statut].toLowerCase()}{source ? ` · ${source}` : ""}
                  </span>
                </span>
                <EchelleClasses plafond={f.plafond} plancher={f.plancher} petite />
                <span className={s.detailRaison}>
                  {f.raison}
                  {f.plafond === f.plancher ? ` — ${LIBELLE_CLASSE[f.plafond]}` : ""}
                  {!f.seuil_valide && " · seuil non validé"}
                </span>
              </li>
            );
          })}
        </ul>
        {evaluation.notes_entree.length > 0 && (
          <ul className={s.notes}>
            {evaluation.notes_entree.map((n) => <li key={n}>{n}</li>)}
          </ul>
        )}
        <p className={s.trace}>
          Moteur {evaluation.moteur_version} · profils {evaluation.profil_version} · référentiel{" "}
          <code title={evaluation.referentiel_empreinte}>{evaluation.referentiel_empreinte.slice(0, 12)}</code> · évaluation{" "}
          <code data-evaluation-id={evaluation.id}>{evaluation.id.slice(0, 8)}</code>
        </p>
      </details>
    </article>
  );
}
