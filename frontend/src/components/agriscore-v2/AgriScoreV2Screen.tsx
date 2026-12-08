"use client";

// AgriScore v2 pour UNE parcelle. AKAL fait le travail, l'investisseur lit :
//   1. il choisit la culture ;
//   2. AKAL collecte lui-même les données disponibles (annonce, cartes de
//      sols, climat, relief — backend agriscore_v2/collecte.py), les qualifie
//      et lance le moteur ;
//   3. le score AgriScore s'affiche en premier, avec sa fiabilité, ses
//      raisons, ce qui manque et la provenance de chaque information.
//
// Une culture déjà évaluée réaffiche sa dernière analyse (pas de nouvelle
// ligne d'historique à chaque clic) ; « Mettre à jour l'analyse » en relance
// une. Compléter les données à la main reste possible, mais replié et
// facultatif (ComplementV2).
import { useMemo, useRef, useState, useTransition } from "react";
import Link from "next/link";
import { chargerEvaluationV2Action, evaluerV2Action } from "@/app/actions/agriscore-v2";
import type {
  CultureDTO,
  EvaluationDTO,
  ObservationDTO,
  ParcelleV2DTO,
  ReferentielDTO,
  ResumeEvaluationDTO,
} from "@/lib/agriscore-v2-api";
import {
  COULEUR_CLASSE,
  DESCRIPTION_CULTURE,
  LIBELLE_PRECISION,
  STATUT_PAR_DEFAUT,
  badgeAgriScore,
  cleDepuisChamp,
  construireCorps,
  libelleFacteur,
  provenance,
  saisieDepuisDonnees,
  saisieVide,
  titreResultat,
  valeursHorsDomaine,
  verdict,
  type LigneSaisie,
  type Saisie,
} from "@/lib/agriscore-v2-presentation";
import { ComplementV2, LIGNE_INCONNUE } from "./ComplementV2";
import { EchelleClasses, ResultatV2 } from "./ResultatV2";
import s from "./agriscore-v2.module.css";

const formatDateHeure = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });

/** Une culture citée par l'annonce (« Blé », « Olivier »…) correspond-elle à ce profil ? */
function citeeParAnnonce(profil: CultureDTO, cultures: string[]): boolean {
  const nom = profil.nom.toLowerCase();
  return cultures.some((c) => c.trim() && nom.startsWith(c.trim().toLowerCase()));
}

function resume(ev: EvaluationDTO): ResumeEvaluationDTO {
  return {
    id: ev.id, culture: ev.culture, evalue_le: ev.evalue_le,
    classe: ev.resultat.classe, plancher: ev.resultat.plancher, plafond: ev.resultat.plafond,
    conditionnel: ev.resultat.conditionnel, referentiel_empreinte: ev.referentiel_empreinte, experimental: ev.experimental,
  };
}

export function AgriScoreV2Screen({
  referentiel,
  parcelle,
  historique: historiqueInitial,
  evaluationInitiale,
}: {
  referentiel: ReferentielDTO;
  parcelle: ParcelleV2DTO;
  historique: ResumeEvaluationDTO[];
  evaluationInitiale: EvaluationDTO | null;
}) {
  const cles = useMemo(() => [...referentiel.facteurs, ...referentiel.annexes], [referentiel]);
  const cultures = useMemo(() => Object.fromEntries(referentiel.cultures.map((c) => [c.code, c])), [referentiel]);
  const sources = referentiel.sources_automatiques;

  const [culture, setCulture] = useState<string | null>(evaluationInitiale?.culture ?? null);
  const [evaluation, setEvaluation] = useState<EvaluationDTO | null>(evaluationInitiale);
  const [saisie, setSaisie] = useState<Saisie>(() =>
    evaluationInitiale ? saisieDepuisDonnees(cles, evaluationInitiale.resultat.donnees_utilisees, sources) : saisieVide(cles),
  );
  const [historique, setHistorique] = useState(historiqueInitial);
  const [erreur, setErreur] = useState<string | null>(null);
  const [erreurComplement, setErreurComplement] = useState<string | null>(null);
  const [erreursLignes, setErreursLignes] = useState<Record<string, string>>({});
  const [avance, setAvance] = useState(false);
  const [complementOuvert, setComplementOuvert] = useState(false);
  const [enCours, demarrer] = useTransition();
  const refResultat = useRef<HTMLDivElement>(null);

  const profil: CultureDTO | null = culture ? cultures[culture] : null;
  // On n'affiche jamais le score d'une autre culture que celle choisie.
  const affichee = evaluation && evaluation.culture === culture ? evaluation : null;

  // Dernier résultat connu par culture (l'historique est du plus récent au plus ancien).
  const dernierParCulture = useMemo(() => {
    const m = new Map<string, ResumeEvaluationDTO>();
    for (const h of historique) if (!m.has(h.culture)) m.set(h.culture, h);
    return m;
  }, [historique]);

  // Ce que l'évaluation affichée sait déjà, hors apports de l'utilisateur.
  const dejaConnu = useMemo(() => {
    const d: Record<string, ObservationDTO | undefined> = {};
    if (!affichee) return d;
    for (const [cle, obs] of Object.entries(affichee.resultat.donnees_utilisees)) {
      const origine = provenance(obs, sources).origine;
      if (origine === "akal" || origine === "annonce") d[cle] = obs;
    }
    return d;
  }, [affichee, sources]);

  function afficher(ev: EvaluationDTO) {
    setEvaluation(ev);
    setCulture(ev.culture);
    setSaisie(saisieDepuisDonnees(cles, ev.resultat.donnees_utilisees, sources));
    setErreursLignes({});
    setErreurComplement(null);
  }

  function signalerErreurs(lignes: Record<string, string>) {
    setErreursLignes(lignes);
    setComplementOuvert(true);
    const premiere = Object.keys(lignes)[0];
    if (premiere) requestAnimationFrame(() => document.getElementById(`v2-${premiere}`)?.focus());
  }

  /** Collecte AKAL + informations de l'utilisateur → nouvelle évaluation. */
  function analyser(code: string, depuisComplement = false) {
    setErreur(null);
    setErreurComplement(null);
    const construit = construireCorps(code, saisie);
    const erreurs = [...construit.erreurs, ...valeursHorsDomaine(construit.corps, cultures[code].criteres)];
    if (erreurs.length) {
      signalerErreurs(Object.fromEntries(erreurs.map((x) => [x.cle, x.message])));
      setErreurComplement(erreurs.length > 1 ? "Certaines valeurs sont à corriger." : "Une valeur est à corriger.");
      return;
    }
    demarrer(async () => {
      const res = await evaluerV2Action(parcelle.id, { ...construit.corps, collecte_automatique: true });
      if (!res.ok) {
        const cle = cleDepuisChamp(res.champ ?? null);
        if (cle) {
          signalerErreurs({ [cle]: res.error });
          setErreurComplement(res.error);
        } else {
          setErreur(res.error);
        }
        return;
      }
      afficher(res.evaluation);
      setHistorique((h) => [resume(res.evaluation), ...h]);
      if (depuisComplement) refResultat.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  function charger(id: string) {
    setErreur(null);
    demarrer(async () => {
      const res = await chargerEvaluationV2Action(id);
      if (res.ok) afficher(res.evaluation);
      else setErreur(res.error);
    });
  }

  function choisirCulture(code: string) {
    if (enCours || (code === culture && affichee)) return;
    setCulture(code);
    setErreur(null);
    const existante = dernierParCulture.get(code);
    if (existante) charger(existante.id);
    else analyser(code);
  }

  function ouvrirHistorique(h: ResumeEvaluationDTO) {
    if (h.id === evaluation?.id) return;
    setCulture(h.culture);
    charger(h.id);
    refResultat.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function modifier(cle: string, patch: Partial<LigneSaisie>) {
    setSaisie((prec) => {
      const ligne = { ...(prec[cle] ?? LIGNE_INCONNUE), ...patch };
      // Une valeur saisie sans précision part comme « non vérifiée ».
      if ("valeur" in patch && patch.valeur && ligne.statut === "inconnu") ligne.statut = STATUT_PAR_DEFAUT;
      if ("valeur" in patch && !patch.valeur) ligne.statut = "inconnu";
      return { ...prec, [cle]: ligne };
    });
    setErreursLignes((e) => {
      if (!(cle in e)) return e;
      const reste = { ...e };
      delete reste[cle];
      return reste;
    });
  }

  const sousTitre = [parcelle.commune, `${Number(parcelle.surface_ha).toLocaleString("fr-FR")} ha`].filter(Boolean).join(" · ");
  const statutLecteur = enCours
    ? "Analyse en cours…"
    : affichee && profil
      ? `AgriScore ${profil.nom} : ${verdict(affichee.resultat).titre}.`
      : "";

  return (
    <div className={s.page}>
      <Link href="/agriscore-v2" className={s.retour}>← Choisir un autre terrain</Link>

      <header className={s.entete}>
        <div>
          <span className={s.surtitre}>
            AgriScore · potentiel agricole <span className={s.pastilleExperimental}>Expérimental</span>
          </span>
          <h1 className={s.titre}>{parcelle.titre ?? "Terrain sans annonce"}</h1>
          <p className={s.sousTitre}>{sousTitre}</p>
          <p className={s.localisation} data-precision={parcelle.precision_localisation}>
            <span aria-hidden="true">⌖</span> {LIBELLE_PRECISION[parcelle.precision_localisation]}
          </p>
        </div>
        {parcelle.annonce_slug && (
          <Link href={`/parcelles/${parcelle.annonce_slug}`} className={s.retour} style={{ fontWeight: 500 }}>
            Voir l&apos;annonce
          </Link>
        )}
      </header>

      {/* ── Culture ─────────────────────────────────────────────── */}
      <section className={s.choixCulture} aria-labelledby="titre-culture">
        <h2 id="titre-culture" className={s.choixCultureTitre}>Quelle culture voulez-vous évaluer ?</h2>
        <div className={s.cultures} role="radiogroup" aria-labelledby="titre-culture">
          {referentiel.cultures.map((c) => {
            const dernier = dernierParCulture.get(c.code);
            return (
              <label key={c.code} className={s.culture} data-culture={c.code}>
                <input
                  type="radio" name="culture" value={c.code} className="sr-only"
                  checked={culture === c.code} onChange={() => choisirCulture(c.code)} disabled={enCours && culture !== c.code}
                />
                <span className={s.cultureLigne}>
                  <span className={s.cultureNom}>{c.nom}</span>
                  {dernier && (
                    <span
                      className={s.cultureScore}
                      style={dernier.classe ? { background: COULEUR_CLASSE[dernier.classe].fond, color: "white" } : undefined}
                      title={`Dernier résultat : ${titreResultat(dernier)}`}
                    >
                      {badgeAgriScore(dernier)}
                    </span>
                  )}
                </span>
                {DESCRIPTION_CULTURE[c.code] && <span className={s.cultureDesc}>{DESCRIPTION_CULTURE[c.code]}</span>}
                {citeeParAnnonce(c, parcelle.cultures_annonce) && <span className={s.cultureCitee}>Citée dans l&apos;annonce</span>}
              </label>
            );
          })}
        </div>
      </section>

      {/* ── Le score ───────────────────────────────────────────── */}
      <div id="resultat" ref={refResultat} className={s.zoneResultat} aria-busy={enCours}>
        <p role="status" className="sr-only">{statutLecteur}</p>
        {erreur && (
          <div role="alert" className={s.alerte}>
            {erreur}{" "}
            {culture && (
              <button type="button" className={s.lienSecondaire} onClick={() => analyser(culture)}>Réessayer</button>
            )}
          </div>
        )}
        {affichee && profil ? (
          <ResultatV2
            evaluation={affichee}
            nomCulture={profil.nom}
            referentiel={referentiel}
            precision={parcelle.precision_localisation}
            onRelancer={() => analyser(profil.code)}
            enCours={enCours}
          />
        ) : enCours ? (
          <div className={`${s.panneau} ${s.analyse}`}>
            <span className={s.analyseSpinner} aria-hidden="true" />
            <h2>AKAL analyse ce terrain{profil ? ` pour ${profil.nom.toLowerCase()}` : ""}…</h2>
            <p>
              Lecture de l&apos;annonce, puis consultation des cartes de sols, du climat et du relief selon la
              précision de la localisation. Chaque information est qualifiée avant le calcul.
            </p>
          </div>
        ) : !erreur ? (
          <div className={`${s.panneau} ${s.vide}`}>
            <h2>Choisissez une culture pour obtenir l&apos;AgriScore de ce terrain</h2>
            <p>
              AKAL réunit lui-même les informations disponibles et calcule le potentiel agricole.
              Vous n&apos;avez rien à renseigner.
            </p>
          </div>
        ) : null}
      </div>

      {/* ── Compléter (facultatif) ─────────────────────────────── */}
      {profil && affichee && (
        <ComplementV2
          cles={cles}
          saisie={saisie}
          profil={profil}
          parcelle={parcelle}
          statuts={referentiel.statuts}
          dejaConnu={dejaConnu}
          avance={avance}
          ouvert={complementOuvert}
          erreurs={erreursLignes}
          erreur={erreurComplement}
          enCours={enCours}
          onOuvrir={setComplementOuvert}
          onAvance={setAvance}
          onChange={modifier}
          onEffacer={() => { setSaisie(saisieVide(cles)); setErreursLignes({}); setErreurComplement(null); }}
          onSubmit={(e) => { e.preventDefault(); analyser(profil.code, true); }}
        />
      )}

      <div className={s.annexesBas}>
        {/* ── Historique ──────────────────────────────────────── */}
        {historique.length > 0 && (
          <section className={`${s.panneau} ${s.historique}`} aria-labelledby="titre-historique">
            <h2 id="titre-historique" className={s.historiqueTitre}>Analyses précédentes ({historique.length})</h2>
            <ul className={s.liste} style={{ gap: 6 }}>
              {historique.map((h) => (
                <li key={h.id}>
                  <button
                    type="button"
                    onClick={() => ouvrirHistorique(h)}
                    aria-current={h.id === affichee?.id ? "true" : undefined}
                    className={s.historiqueBouton}
                  >
                    <span style={{ flex: 1, minWidth: 0 }}>
                      <strong style={{ fontWeight: 600 }}>{cultures[h.culture]?.nom ?? h.culture}</strong>
                      <span style={{ color: "var(--color-tertiaire)" }}> · {formatDateHeure.format(new Date(h.evalue_le))}</span>
                      <span style={{ display: "block", color: "var(--color-secondaire)" }}>{titreResultat(h)}</span>
                    </span>
                    <EchelleClasses plafond={h.plafond} plancher={h.plancher} petite />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* ── D'où viennent les données ───────────────────────── */}
        <details className={`${s.panneau} ${s.sources}`}>
          <summary>Comment AKAL obtient ces informations</summary>
          <p className={s.blocAide}>
            Ces sources sont interrogées automatiquement. Leurs valeurs sont des estimations (cartes et modèles), jamais
            présentées comme des mesures sur la parcelle.
          </p>
          <ul className={s.sourcesListe}>
            {sources.map((src) => (
              <li key={src.code} className={s.source}>
                <strong>{src.libelle}</strong>
                <span className={s.sourceFacteurs}>{src.facteurs.map(libelleFacteur).join(" · ")}</span>
                <span>{src.nature} — {src.resolution}, {src.periode}.</span>
                <span className={s.provenanceDetail}>Limites : {src.limites}</span>
                <span className={s.provenanceDetail}>Conditions d&apos;accès : {src.conditions}</span>
              </li>
            ))}
            <li className={s.source}>
              <strong>Annonce du vendeur</strong>
              <span className={s.sourceFacteurs}>{libelleFacteur("irrigation_disponible")}</span>
              <span className={s.provenanceDetail}>Déclaration non contrôlée.</span>
            </li>
          </ul>
          <h3 className={s.sousTitreBloc}>Ce qu&apos;AKAL ne sait pas encore obtenir</h3>
          <ul className={s.sourcesSans}>
            {Object.entries(referentiel.facteurs_sans_source).map(([nom, pourquoi]) => (
              <li key={nom}><strong>{libelleFacteur(nom)}</strong> — {pourquoi}</li>
            ))}
          </ul>
        </details>
      </div>
    </div>
  );
}
