"use client";

// AgriScore v2 pour UN terrain : « que puis-je cultiver ici ? ».
//   1. AKAL collecte UNE fois les données du terrain (annonce, cartes de sols,
//      climat, relief — backend agriscore_v2/collecte.py) ;
//   2. toutes les cultures sont évaluées sur ces MÊMES données (un « lot ») :
//      aucune culture n'est jugée sur des données plus anciennes qu'une autre ;
//   3. les cultures s'affichent de la plus à la moins adaptée. Quand une seule
//      inconnue (la salinité) empêche de conclure, on dit à quelle condition
//      le résultat tient ; le moteur garde son pire cas ;
//   4. le détail de la culture choisie (score, raisons, provenance) suit.
//
// Compléter les données à la main reste possible, replié et facultatif
// (ComplementV2) : cela relance l'analyse de toutes les cultures.
import { useMemo, useRef, useState, useTransition } from "react";
import Link from "next/link";
import {
  chargerEvaluationV2Action,
  chargerSuggestionsV2Action,
  suggererV2Action,
} from "@/app/actions/agriscore-v2";
import type {
  CultureDTO,
  EvaluationDTO,
  ObservationDTO,
  ParcelleV2DTO,
  ReferentielDTO,
  ResumeEvaluationDTO,
  SuggestionsDTO,
} from "@/lib/agriscore-v2-api";
import {
  COULEUR_CLASSE,
  LIBELLE_PRECISION,
  STATUT_PAR_DEFAUT,
  analysesPassees,
  badgeSuggestion,
  classerSuggestions,
  cleDepuisChamp,
  construireCorps,
  libelleFacteur,
  provenance,
  saisieDepuisDonnees,
  saisieVide,
  titreResultat,
  titreSuggestion,
  valeursHorsDomaine,
  type AnalysePassee,
  type LigneSaisie,
  type Saisie,
  type Suggestion,
} from "@/lib/agriscore-v2-presentation";
import { ComplementV2, LIGNE_INCONNUE } from "./ComplementV2";
import { EchelleClasses, ResultatV2 } from "./ResultatV2";
import s from "./agriscore-v2.module.css";

const formatDateHeure = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });
const formatDateLongue = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });

/** Une culture citée par l'annonce (« Blé », « Olivier »…) correspond-elle à ce profil ? */
function citeeParAnnonce(profil: CultureDTO, cultures: string[]): boolean {
  const nom = profil.nom.toLowerCase();
  return cultures.some((c) => c.trim() && nom.startsWith(c.trim().toLowerCase()));
}

function resume(ev: EvaluationDTO): ResumeEvaluationDTO {
  return {
    id: ev.id, culture: ev.culture, evalue_le: ev.evalue_le, lot: ev.lot,
    classe: ev.resultat.classe, plancher: ev.resultat.plancher, plafond: ev.resultat.plafond,
    conditionnel: ev.resultat.conditionnel, referentiel_empreinte: ev.referentiel_empreinte, experimental: ev.experimental,
  };
}

/** Identifiant d'une analyse affichée : son lot, ou l'évaluation isolée d'avant les lots. */
const cleAnalyse = (evaluations: EvaluationDTO[]) => evaluations[0]?.lot ?? evaluations[0]?.id ?? null;

function styleBadge(sug: Suggestion): React.CSSProperties {
  if (sug.plafond === "S1" && sug.plancher === "N") return { background: "var(--color-fond-input)", color: "var(--color-nuit)" };
  if (sug.plafond === sug.plancher) return { background: COULEUR_CLASSE[sug.plafond].fond, color: "white" };
  return { background: `linear-gradient(135deg, ${COULEUR_CLASSE[sug.plafond].fond}, ${COULEUR_CLASSE[sug.plancher].fond})`, color: "white" };
}

const RANG = { S1: 0, S2: 1, S3: 2, N: 3 } as const;

/** Résumés d'un lot, du meilleur au moins bon résultat du moteur (pour l'historique). */
function classerResumes(resumes: ResumeEvaluationDTO[]): ResumeEvaluationDTO[] {
  return [...resumes].sort((a, b) => RANG[a.plafond] - RANG[b.plafond] || RANG[a.plancher] - RANG[b.plancher]);
}

export function AgriScoreV2Screen({
  referentiel,
  parcelle,
  historique: historiqueInitial,
  analyseInitiale,
}: {
  referentiel: ReferentielDTO;
  parcelle: ParcelleV2DTO;
  historique: ResumeEvaluationDTO[];
  /** Le dernier lot du terrain (toutes les cultures), s'il existe. */
  analyseInitiale: SuggestionsDTO | null;
}) {
  const cles = useMemo(() => [...referentiel.facteurs, ...referentiel.annexes], [referentiel]);
  const sources = referentiel.sources_automatiques;

  const [analyse, setAnalyse] = useState<EvaluationDTO[]>(analyseInitiale?.evaluations ?? []);
  const suggestions = useMemo(() => classerSuggestions(analyse, referentiel.cultures), [analyse, referentiel.cultures]);
  const [culture, setCulture] = useState<string | null>(() =>
    classerSuggestions(analyseInitiale?.evaluations ?? [], referentiel.cultures)[0]?.culture.code ?? null);
  const [saisie, setSaisie] = useState<Saisie>(() =>
    analyseInitiale?.evaluations[0]
      ? saisieDepuisDonnees(cles, analyseInitiale.evaluations[0].resultat.donnees_utilisees, sources)
      : saisieVide(cles),
  );
  const [historique, setHistorique] = useState(historiqueInitial);
  const [erreur, setErreur] = useState<string | null>(null);
  const [erreurComplement, setErreurComplement] = useState<string | null>(null);
  const [erreursLignes, setErreursLignes] = useState<Record<string, string>>({});
  const [avance, setAvance] = useState(false);
  const [complementOuvert, setComplementOuvert] = useState(false);
  const [enCours, demarrer] = useTransition();
  const refResultat = useRef<HTMLDivElement>(null);

  const choisie = suggestions.find((x) => x.culture.code === culture) ?? suggestions[0] ?? null;
  const affichee = choisie?.evaluation ?? null;
  const profil = choisie?.culture ?? null;
  const analyseCourante = cleAnalyse(analyse);
  const passees = useMemo(() => analysesPassees(historique), [historique]);

  // Ce que l'analyse affichée sait déjà, hors apports de l'utilisateur.
  const dejaConnu = useMemo(() => {
    const d: Record<string, ObservationDTO | undefined> = {};
    if (!affichee) return d;
    for (const [cle, obs] of Object.entries(affichee.resultat.donnees_utilisees)) {
      const origine = provenance(obs, sources).origine;
      if (origine === "akal" || origine === "annonce") d[cle] = obs;
    }
    return d;
  }, [affichee, sources]);

  function afficher(evaluations: EvaluationDTO[]) {
    setAnalyse(evaluations);
    const classees = classerSuggestions(evaluations, referentiel.cultures);
    // On garde la culture regardée si elle fait partie de l'analyse.
    setCulture((c) => (c && classees.some((x) => x.culture.code === c) ? c : classees[0]?.culture.code ?? null));
    if (evaluations[0]) setSaisie(saisieDepuisDonnees(cles, evaluations[0].resultat.donnees_utilisees, sources));
    setErreursLignes({});
    setErreurComplement(null);
  }

  function signalerErreurs(lignes: Record<string, string>) {
    setErreursLignes(lignes);
    setComplementOuvert(true);
    const premiere = Object.keys(lignes)[0];
    if (premiere) requestAnimationFrame(() => document.getElementById(`v2-${premiere}`)?.focus());
  }

  /** Collecte AKAL + informations de l'utilisateur → toutes les cultures évaluées. */
  function analyser(depuisComplement = false) {
    setErreur(null);
    setErreurComplement(null);
    const construit = construireCorps(profil?.code ?? "", saisie);
    // Les domaines physiques (pH 0–14, pente ≥ 0…) sont les mêmes pour toutes les cultures.
    const criteres = (profil ?? referentiel.cultures[0]).criteres;
    const erreurs = [...construit.erreurs, ...valeursHorsDomaine(construit.corps, criteres)];
    if (erreurs.length) {
      signalerErreurs(Object.fromEntries(erreurs.map((x) => [x.cle, x.message])));
      setErreurComplement(erreurs.length > 1 ? "Certaines valeurs sont à corriger." : "Une valeur est à corriger.");
      return;
    }
    demarrer(async () => {
      const res = await suggererV2Action(parcelle.id, { observations: construit.corps.observations, collecte_automatique: true });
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
      afficher(res.suggestions.evaluations);
      setHistorique((h) => [...res.suggestions.evaluations.map(resume), ...h]);
      if (depuisComplement) refResultat.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  function ouvrirAnalyse(a: AnalysePassee) {
    if (a.cle === analyseCourante || enCours) return;
    setErreur(null);
    demarrer(async () => {
      if (a.lot) {
        const res = await chargerSuggestionsV2Action(parcelle.id, a.lot);
        if (res.ok) afficher(res.suggestions.evaluations);
        else setErreur(res.error);
      } else {
        // Ancienne évaluation d'une seule culture, d'avant les analyses groupées.
        const res = await chargerEvaluationV2Action(a.resumes[0].id);
        if (res.ok) afficher([res.evaluation]);
        else setErreur(res.error);
      }
      refResultat.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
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
    : suggestions[0]
      ? `Culture la plus adaptée : ${suggestions[0].culture.nom}, ${titreSuggestion(suggestions[0])}.`
      : "";
  const analyseIsolee = analyse.length > 0 && !analyse[0].lot;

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

      {/* ── Que cultiver ici ? ─────────────────────────────────── */}
      <div ref={refResultat} className={s.zoneResultat} aria-busy={enCours}>
        <p role="status" className="sr-only">{statutLecteur}</p>
        {erreur && (
          <div role="alert" className={s.alerte}>
            {erreur}{" "}
            <button type="button" className={s.lienSecondaire} onClick={() => analyser()}>Réessayer</button>
          </div>
        )}

        {suggestions.length > 0 ? (
          <section className={`${s.panneau} ${s.suggestions}`} aria-labelledby="titre-suggestions">
            <div className={s.suggestionsTete}>
              <h2 id="titre-suggestions" className={s.choixCultureTitre}>Que cultiver sur ce terrain ?</h2>
              <div className={s.meta}>
                {analyse[0] && <span>Analyse du {formatDateLongue.format(new Date(analyse[0].evalue_le))}</span>}
                <button type="button" className={s.lienSecondaire} onClick={() => analyser()} disabled={enCours}>
                  {enCours ? "Analyse en cours…" : "Mettre à jour l'analyse"}
                </button>
              </div>
            </div>
            <p className={s.blocAide}>
              {analyseIsolee
                ? "Ancienne analyse d'une seule culture. Mettez à jour l'analyse pour comparer toutes les cultures sur les mêmes données."
                : "Toutes les cultures sont évaluées sur les mêmes données du terrain, de la plus à la moins adaptée."}
            </p>
            <div className={s.suggestionsListe} role="radiogroup" aria-labelledby="titre-suggestions">
              {suggestions.map((sug, i) => {
                const conditions = sug.sousCondition?.conditions ?? [];
                return (
                  <label key={sug.culture.code} className={s.suggestion} data-culture={sug.culture.code}>
                    <input
                      type="radio" name="culture" value={sug.culture.code} className="sr-only"
                      checked={choisie?.culture.code === sug.culture.code}
                      onChange={() => setCulture(sug.culture.code)}
                    />
                    <span className={s.suggestionRang} aria-hidden="true">{i + 1}</span>
                    <span className={s.suggestionBadge} style={styleBadge(sug)} data-badge={badgeSuggestion(sug)}>
                      {badgeSuggestion(sug)}
                    </span>
                    <span className={s.suggestionTexte}>
                      <span className={s.cultureNom}>{sug.culture.nom}</span>
                      <span className={s.suggestionTitre}>
                        {titreSuggestion(sug)}
                        {conditions.length > 0 && ` ${conditions.map((c) => c.texte).join(" et ")}`}
                      </span>
                      {conditions.some((c) => c.detail) && (
                        <span className={s.cultureDesc}>{conditions.map((c) => c.detail).filter(Boolean).join(" · ")}</span>
                      )}
                      {citeeParAnnonce(sug.culture, parcelle.cultures_annonce) && <span className={s.cultureCitee}>Citée dans l&apos;annonce</span>}
                    </span>
                  </label>
                );
              })}
            </div>
          </section>
        ) : enCours ? (
          <div className={`${s.panneau} ${s.analyse}`}>
            <span className={s.analyseSpinner} aria-hidden="true" />
            <h2>AKAL analyse ce terrain…</h2>
            <p>
              Lecture de l&apos;annonce, puis consultation des cartes de sols, du climat et du relief selon la
              précision de la localisation. Chaque information est qualifiée, puis toutes les cultures sont évaluées
              sur ces mêmes données.
            </p>
          </div>
        ) : !erreur ? (
          <div className={`${s.panneau} ${s.vide}`}>
            <h2>Que peut-on cultiver sur ce terrain ?</h2>
            <p>
              AKAL réunit lui-même les informations disponibles, puis compare {referentiel.cultures.length} cultures
              sur ces mêmes données. Vous n&apos;avez rien à renseigner.
            </p>
            <button type="button" className="btn-primary" onClick={() => analyser()}>Analyser ce terrain</button>
          </div>
        ) : null}

        {/* ── Détail de la culture choisie ────────────────────────── */}
        {affichee && profil && (
          <ResultatV2
            evaluation={affichee}
            nomCulture={profil.nom}
            referentiel={referentiel}
            precision={parcelle.precision_localisation}
            sousCondition={choisie?.sousCondition ?? null}
            enCours={enCours}
          />
        )}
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
          onSubmit={(e) => { e.preventDefault(); analyser(true); }}
        />
      )}

      <div className={s.annexesBas}>
        {/* ── Historique ──────────────────────────────────────── */}
        {passees.length > 0 && (
          <section className={`${s.panneau} ${s.historique}`} aria-labelledby="titre-historique">
            <h2 id="titre-historique" className={s.historiqueTitre}>Analyses précédentes ({passees.length})</h2>
            <ul className={s.liste} style={{ gap: 6 }}>
              {passees.map((a) => {
                const meilleure = a.lot
                  ? classerResumes(a.resumes)[0]
                  : a.resumes[0];
                const nom = (code: string) => referentiel.cultures.find((c) => c.code === code)?.nom ?? code;
                return (
                  <li key={a.cle}>
                    <button
                      type="button"
                      onClick={() => ouvrirAnalyse(a)}
                      aria-current={a.cle === analyseCourante ? "true" : undefined}
                      className={s.historiqueBouton}
                    >
                      <span style={{ flex: 1, minWidth: 0 }}>
                        <strong style={{ fontWeight: 600 }}>
                          {a.lot ? `${a.resumes.length} cultures comparées` : nom(a.resumes[0].culture)}
                        </strong>
                        <span style={{ color: "var(--color-tertiaire)" }}> · {formatDateHeure.format(new Date(a.evalue_le))}</span>
                        <span style={{ display: "block", color: "var(--color-secondaire)" }}>
                          {a.lot ? `En tête : ${nom(meilleure.culture)} — ` : ""}{titreResultat(meilleure)}
                        </span>
                      </span>
                      <EchelleClasses plafond={meilleure.plafond} plancher={meilleure.plancher} petite />
                    </button>
                  </li>
                );
              })}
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
