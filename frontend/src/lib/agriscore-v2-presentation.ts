// Logique de présentation de l'outil AgriScore v2 — pure (aucun appel
// réseau), partagée par les écrans et testée seule.
//
// Rien ici ne recalcule une classe : le moteur (backend/agriscore/v2) reste
// la seule source. On ne fait que libeller, décrire les seuils renvoyés par
// /referentiel/ et convertir le formulaire en corps de requête.

import type {
  Borne,
  Classe,
  CorpsEvaluation,
  CritereCategorielDTO,
  CritereNumeriqueDTO,
  CultureDTO,
  ObservationDTO,
  EvaluationDTO,
  ObservationSaisie,
  PrecisionLocalisation,
  ReferentielDTO,
  ResultatFacteurDTO,
  ResumeEvaluationDTO,
  RisqueDTO,
  SourceAutomatiqueDTO,
  Statut,
} from "./agriscore-v2-api";

export const CLASSES: Classe[] = ["S1", "S2", "S3", "N"];

// Libellés FAO (vocabulaire technique, gardé pour le raisonnement détaillé).
export const LIBELLE_CLASSE: Record<Classe, string> = {
  S1: "Très apte",
  S2: "Moyennement apte",
  S3: "Marginalement apte",
  N: "Inapte",
};

// Même classe, en langage courant : c'est ce qu'on montre d'abord. On parle
// de conditions agronomiques, jamais de rendement ni de rentabilité.
export const POTENTIEL: Record<Classe, string> = {
  S1: "Très favorable",
  S2: "Favorable avec contraintes",
  S3: "Peu favorable",
  N: "Défavorable",
};

export const EXPLICATION_POTENTIEL: Record<Classe, string> = {
  S1: "Les conditions du terrain conviennent bien à cette culture.",
  S2: "La culture est possible, mais certaines conditions réduisent son potentiel.",
  S3: "La culture n'est possible qu'avec de fortes contraintes.",
  N: "Les conditions du terrain ne conviennent pas à cette culture.",
};

// Du vert (S1) au rouge (N), avec les tokens existants de globals.css.
export const COULEUR_CLASSE: Record<Classe, { fond: string; texte: string }> = {
  S1: { fond: "var(--color-foret)", texte: "white" },
  S2: { fond: "var(--color-prairie)", texte: "white" },
  S3: { fond: "var(--color-terre)", texte: "white" },
  N: { fond: "var(--color-erreur)", texte: "white" },
};

// Statut de preuve du moteur, formulé comme l'« origine » de l'information.
export const LIBELLE_STATUT: Record<Statut, string> = {
  verifie: "Vérifiée par un tiers",
  mesure: "Mesurée",
  observe: "Constatée sur place",
  estime: "Estimée",
  declare: "Non vérifiée",
  inconnu: "Inconnue",
};

export const AIDE_STATUT: Record<Statut, string> = {
  verifie: "Contrôlée par un tiers : laboratoire agréé, agronome.",
  mesure: "Mesure avec un instrument : analyse, relevé GPS.",
  observe: "Constatée à l'œil sur le terrain.",
  estime: "Estimée par un modèle ou une carte, pas mesurée sur le terrain.",
  declare: "Déclarée (vendeur, annonce, vous-même) sans contrôle.",
  inconnu: "Aucune information.",
};

export type DefinitionFacteur = {
  /** Libellé en langage courant. */
  libelle: string;
  /** Nom technique, montré dans les paramètres avancés et le détail. */
  technique: string;
  unite: string;
  type: "nombre" | "categorie" | "booleen";
  /** Ce que c'est et pourquoi ça compte (1 à 2 phrases). */
  description: string;
  /** Où trouver l'information. */
  ouTrouver: string;
  /** essentiel = facile à connaître, affiché d'emblée ; sinon replié. */
  groupe: "essentiel" | "complementaire";
};

export const FACTEURS: Record<string, DefinitionFacteur> = {
  texture_sol: {
    libelle: "Type de sol", technique: "Texture du sol", unite: "", type: "categorie", groupe: "essentiel",
    description: "La nature de la terre. Elle décide de la façon dont le sol retient l'eau et se travaille.",
    ouTrouver: "Visible en prenant une poignée de terre sur place, ou indiqué dans une analyse de sol.",
  },
  pente_pct: {
    libelle: "Pente du terrain", technique: "Pente", unite: "%", type: "nombre", groupe: "essentiel",
    description: "Une forte pente gêne le passage des engins et favorise l'érosion. 10 % = 10 m de dénivelé sur 100 m.",
    ouTrouver: "Carte topographique, application GPS, ou relevé d'un géomètre.",
  },
  pluviometrie_mm: {
    libelle: "Pluie annuelle moyenne", technique: "Pluviométrie annuelle", unite: "mm", type: "nombre", groupe: "essentiel",
    description: "L'eau reçue naturellement chaque année. Déterminante pour les cultures sans irrigation.",
    ouTrouver: "Station météo la plus proche, ou relevés des exploitants voisins.",
  },
  irrigation_disponible: {
    libelle: "Accès à l'eau d'irrigation", technique: "Irrigation disponible", unite: "", type: "booleen", groupe: "essentiel",
    description: "Un puits, un forage ou un réseau permet de compléter la pluie quand elle ne suffit pas.",
    ouTrouver: "Annonce, vendeur ou visite. Les droits d'eau se vérifient à part.",
  },
  profondeur_sol_cm: {
    libelle: "Profondeur de terre cultivable", technique: "Profondeur du sol", unite: "cm", type: "nombre", groupe: "complementaire",
    description: "L'épaisseur de terre que les racines peuvent explorer avant la roche. Les arbres en demandent davantage.",
    ouTrouver: "Fosse ou sondage à la tarière, étude de sol.",
  },
  ph_eau: {
    libelle: "Acidité du sol (pH)", technique: "pH (eau)", unite: "", type: "nombre", groupe: "complementaire",
    description: "De 0 (très acide) à 14 (très calcaire), 7 étant neutre. Un pH extrême empêche la plante d'absorber ses nutriments.",
    ouTrouver: "Analyse de sol en laboratoire.",
  },
  salinite_ece_dsm: {
    libelle: "Salinité du sol", technique: "Salinité du sol (ECe)", unite: "dS/m", type: "nombre", groupe: "complementaire",
    description: "La quantité de sel dans la terre. Trop de sel freine la croissance ; certaines cultures y sont très sensibles.",
    ouTrouver: "Analyse de sol en laboratoire (mesure « ECe »).",
  },
  eau_volume_m3_ha_an: {
    libelle: "Volume d'eau d'irrigation", technique: "Volume d'eau mobilisable", unite: "m³/ha/an", type: "nombre", groupe: "complementaire",
    description: "L'eau d'irrigation réellement disponible chaque année, par hectare.",
    ouTrouver: "Débit du forage, autorisation de prélèvement, office régional (ORMVA).",
  },
  ecw_irrigation_dsm: {
    libelle: "Salinité de l'eau d'irrigation", technique: "Salinité de l'eau (ECw)", unite: "dS/m", type: "nombre", groupe: "complementaire",
    description: "Une eau d'irrigation salée finit par saler le sol.",
    ouTrouver: "Analyse de l'eau en laboratoire (mesure « ECw »).",
  },
  jours_gel_printemps: {
    libelle: "Gelées de printemps", technique: "Jours de gel printanier", unite: "jours/an", type: "nombre", groupe: "complementaire",
    description: "Jours de gel par an pendant la floraison. Signalé comme un risque, sans changer le potentiel.",
    ouTrouver: "Historique météo local, agriculteurs voisins.",
  },
};

export function libelleFacteur(cle: string): string {
  return FACTEURS[cle]?.libelle ?? cle;
}

export const LIBELLE_TEXTURE: Record<string, string> = {
  franc: "Franche",
  limoneux: "Limoneuse",
  argileux: "Argileuse",
  sableux: "Sableuse",
};

export const AIDE_TEXTURE: Record<string, string> = {
  franc: "Équilibrée, ni lourde ni légère",
  limoneux: "Fine et douce au toucher",
  argileux: "Lourde, colle quand elle est mouillée",
  sableux: "Légère, sèche vite",
};

// Présentation courte des cultures (indépendante des seuils, qui restent
// ceux du moteur). Une culture ajoutée au moteur sans description s'affiche
// quand même, avec son seul nom.
export const DESCRIPTION_CULTURE: Record<string, string> = {
  ble_dur: "Céréale cultivée sans irrigation",
  orge: "Céréale rustique, tolère sécheresse et sel",
  olivier: "Arbre méditerranéen, résiste à la sécheresse",
  amandier: "Arbre fruitier, sensible au gel et au sel",
  agrumes: "Arbres fruitiers conduits en irrigué",
  tomate: "Maraîchage conduit en irrigué",
};

// ── Seuils ────────────────────────────────────────────────────────────

function nombre(b: Borne): number {
  if (b === "inf") return Infinity;
  if (b === "-inf") return -Infinity;
  return b;
}

const fmt = (n: number) => n.toLocaleString("fr-FR", { maximumFractionDigits: 2 });

/** "≥ 100", "≤ 8", "400–800" — une bande telle que le moteur l'applique. */
export function decrireIntervalle(lo: Borne, hi: Borne): string {
  const a = nombre(lo);
  const b = nombre(hi);
  if (b === Infinity) return `≥ ${fmt(a)}`;
  if (a <= 0) return `≤ ${fmt(b)}`;
  return `${fmt(a)}–${fmt(b)}`;
}

export type SeuilAffiche = { classe: Classe; texte: string };

/** Seuils d'un critère, du meilleur au pire, N compris (« sinon »). */
export function decrireSeuils(critere: CritereNumeriqueDTO | CritereCategorielDTO): SeuilAffiche[] {
  if (critere.type === "categoriel") {
    return CLASSES.map((classe) => ({
      classe,
      texte: Object.entries(critere.classes)
        .filter(([, c]) => c === classe)
        .map(([cat]) => LIBELLE_TEXTURE[cat] ?? cat)
        .join(", "),
    })).filter((s) => s.texte);
  }
  const seuils: SeuilAffiche[] = critere.bandes.map(([classe, lo, hi]) => ({ classe, texte: decrireIntervalle(lo, hi) }));
  seuils.push({ classe: "N", texte: "sinon" });
  return seuils;
}

// ── Formulaire ────────────────────────────────────────────────────────

export type LigneSaisie = {
  valeur: string; // texte brut du champ ("" = non renseigné)
  statut: Statut;
  incertitude: string;
  source: string;
};

export type Saisie = Record<string, LigneSaisie>;

export const LIGNE_VIDE: LigneSaisie = { valeur: "", statut: "inconnu", incertitude: "", source: "" };

/** Source posée par le backend quand l'irrigation vient de la parcelle. */
export const SOURCE_PARCELLE = "annonces.Parcelle.acces_eau";

export function saisieVide(cles: string[]): Saisie {
  return Object.fromEntries(cles.map((c) => [c, { ...LIGNE_VIDE }]));
}

/**
 * Pré-remplit le formulaire avec les données d'une évaluation précédente.
 * Ce qu'AKAL a obtenu lui-même (annonce, sources automatiques) n'est PAS
 * recopié : ces données sont collectées à nouveau à la prochaine évaluation,
 * le formulaire ne porte que ce que l'utilisateur a apporté.
 */
export function saisieDepuisDonnees(
  cles: string[],
  donnees: Record<string, ObservationDTO>,
  sources: SourceAutomatiqueDTO[] = [],
): Saisie {
  const saisie = saisieVide(cles);
  for (const [cle, obs] of Object.entries(donnees)) {
    if (!(cle in saisie) || obs.statut === "inconnu" || obs.source === SOURCE_PARCELLE) continue;
    if (sourceAutomatique(obs.source, sources)) continue;
    saisie[cle] = {
      valeur: obs.valeur === null ? "" : typeof obs.valeur === "boolean" ? (obs.valeur ? "oui" : "non") : String(obs.valeur),
      statut: obs.statut,
      incertitude: obs.incertitude === null ? "" : String(obs.incertitude),
      source: obs.source ?? "",
    };
  }
  return saisie;
}

/** Statut proposé quand on saisit une valeur sur une ligne « inconnu » : le plus prudent. */
export const STATUT_PAR_DEFAUT: Exclude<Statut, "inconnu"> = "declare";

export type ErreurLigne = { cle: string; message: string };

function lireNombre(texte: string): number | null {
  const t = texte.trim().replace(",", ".");
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : NaN;
}

/**
 * Formulaire → corps de POST. Une ligne sans valeur est omise (= inconnue
 * pour le moteur), jamais envoyée avec une valeur par défaut.
 */
export function construireCorps(
  culture: string,
  saisie: Saisie,
): { corps: CorpsEvaluation; erreurs: ErreurLigne[] } {
  const observations: Record<string, ObservationSaisie> = {};
  const erreurs: ErreurLigne[] = [];

  for (const [cle, ligne] of Object.entries(saisie)) {
    const def = FACTEURS[cle];
    if (!def || !ligne.valeur.trim() || ligne.statut === "inconnu") continue;

    let valeur: number | string | boolean;
    if (def.type === "nombre") {
      const n = lireNombre(ligne.valeur);
      if (n === null || Number.isNaN(n)) {
        erreurs.push({ cle, message: "Nombre attendu." });
        continue;
      }
      valeur = n;
    } else if (def.type === "booleen") {
      valeur = ligne.valeur === "oui";
    } else {
      valeur = ligne.valeur.trim();
    }

    const obs: ObservationSaisie = { valeur, statut: ligne.statut };
    if (ligne.source.trim()) obs.source = ligne.source.trim();
    if (def.unite) obs.unite = def.unite;
    if (ligne.incertitude.trim()) {
      const u = lireNombre(ligne.incertitude);
      if (def.type !== "nombre" || u === null || Number.isNaN(u) || u < 0) {
        erreurs.push({ cle, message: "Marge d'erreur : nombre positif attendu." });
        continue;
      }
      obs.incertitude = u;
    }
    observations[cle] = obs;
  }
  return { corps: { culture, observations }, erreurs };
}

/**
 * Valeurs hors du domaine physique d'un critère (pH > 14, pente < 0…),
 * repérées avant l'envoi pour pointer la bonne ligne — le moteur les refuse
 * de toute façon (ValueError), mais sans dire quel facteur est en cause.
 */
export function valeursHorsDomaine(
  corps: CorpsEvaluation,
  criteres: Record<string, CritereNumeriqueDTO | CritereCategorielDTO>,
): ErreurLigne[] {
  const erreurs: ErreurLigne[] = [];
  for (const [cle, obs] of Object.entries(corps.observations)) {
    const critere = criteres[cle];
    if (critere?.type !== "numerique" || typeof obs.valeur !== "number") continue;
    const [mini, maxi] = critere.domaine.map(nombre);
    if (obs.valeur < mini || obs.valeur > maxi) {
      erreurs.push({
        cle,
        message: maxi === Infinity
          ? `Valeur impossible : doit être ≥ ${fmt(mini)}.`
          : `Valeur impossible : doit être comprise entre ${fmt(mini)} et ${fmt(maxi)}.`,
      });
    }
  }
  return erreurs;
}

/** Clé de facteur visée par le champ d'erreur backend (« observations.pente_pct.statut » → « pente_pct »). */
export function cleDepuisChamp(champ: string | null): string | null {
  if (!champ?.startsWith("observations.")) return null;
  return champ.split(".")[1] ?? null;
}

// ── Résultat ──────────────────────────────────────────────────────────

type Fourchette = { classe: Classe | null; plancher: Classe; plafond: Classe };

/** Titre court d'un résultat (historique) : la classe, la fourchette, ou indéterminé. */
export function titreResultat(r: Fourchette): string {
  if (r.classe) return `${POTENTIEL[r.classe]} (${r.classe})`;
  if (r.plafond === "S1" && r.plancher === "N") return "Indéterminé (S1 à N)";
  return `Entre ${r.plafond} et ${r.plancher}`;
}

/** Ce qu'affiche le grand badge : « S2 », « S1–S3 », ou « ? » si rien n'est exclu. */
export function badgeAgriScore(r: Fourchette): string {
  if (r.classe) return r.classe;
  if (r.plafond === "S1" && r.plancher === "N") return "?";
  return `${r.plafond}–${r.plancher}`;
}

export type Verdict = {
  niveau: "etabli" | "fourchette" | "indetermine";
  titre: string;
  explication: string;
};

/**
 * Le résultat du moteur dit en une phrase. Ne fait que lire classe /
 * plancher / plafond : aucune nouvelle classe n'est calculée ici.
 */
export function verdict(r: Fourchette): Verdict {
  if (r.classe) {
    return { niveau: "etabli", titre: POTENTIEL[r.classe], explication: EXPLICATION_POTENTIEL[r.classe] };
  }
  if (r.plafond === "S1" && r.plancher === "N") {
    return {
      niveau: "indetermine",
      titre: "AgriScore indéterminé",
      explication: "Les données disponibles ne permettent pas encore de conclure : selon ce qui reste inconnu, le terrain peut aller de très favorable à défavorable pour cette culture.",
    };
  }
  return {
    niveau: "fourchette",
    titre: `Entre « ${POTENTIEL[r.plafond]} » et « ${POTENTIEL[r.plancher]} »`,
    explication: `Au mieux ${POTENTIEL[r.plafond].toLowerCase()}, au pire ${POTENTIEL[r.plancher].toLowerCase()} : tout dépend des informations encore manquantes ou non vérifiées.`,
  };
}

const ORDRE: Record<Classe, number> = { S1: 0, S2: 1, S3: 2, N: 3 };

export type Verification = { cle: string; titre: string; detail: string; facteurs: string[] };

const VERIFICATIONS: Record<string, { titre: string; detail: string }> = {
  analyse_sol: { titre: "Faire réaliser une analyse de sol", detail: "Un laboratoire mesure le type de sol, l'acidité (pH) et la salinité à partir d'un échantillon de terre." },
  profondeur: { titre: "Mesurer la profondeur de terre", detail: "Une fosse ou un sondage à la tarière montre jusqu'où les racines peuvent descendre." },
  pente: { titre: "Mesurer la pente", detail: "Relevé GPS, carte topographique ou géomètre." },
  pluie: { titre: "Vérifier la pluie de la zone", detail: "Relevés d'une station météo proche ou des exploitants voisins : les cartes climatiques consultées par AKAL couvrent plusieurs kilomètres." },
  eau: { titre: "Vérifier l'accès réel à l'eau", detail: "Droits d'eau, débit du forage et volume disponible chaque année." },
  analyse_eau: { titre: "Faire analyser l'eau d'irrigation", detail: "Une eau trop salée abîme le sol avec le temps." },
  erosion: { titre: "Prévoir les aménagements contre l'érosion", detail: "Terrasses, haies ou cultures en courbes de niveau selon la pente." },
  gel: { titre: "Se renseigner sur les gelées de printemps", detail: "Historique météo local et expérience des exploitants voisins." },
  declarations: { titre: "Faire vérifier les informations déclarées", detail: "Plusieurs données reposent sur une simple déclaration." },
};

const VERIFICATION_PAR_FACTEUR: Record<string, string> = {
  texture_sol: "analyse_sol", ph_eau: "analyse_sol", salinite_ece_dsm: "analyse_sol",
  profondeur_sol_cm: "profondeur", pente_pct: "pente", pluviometrie_mm: "pluie",
};

const VERIFICATION_PAR_RISQUE: Record<string, string> = {
  droit_eau_non_verifie: "eau", salinisation_eau: "analyse_eau", ecw_non_convertie: "analyse_sol",
  erosion: "erosion", gel_printanier: "gel", donnees_declaratives: "declarations",
};

/**
 * Ce qu'il faudrait vérifier avant de décider : d'abord ce qui lève les
 * incertitudes (dans l'ordre du moteur), puis ce que signalent les risques.
 * Une même vérification couvrant plusieurs facteurs n'apparaît qu'une fois.
 */
export function verificationsRecommandees(incertains: string[], risques: RisqueDTO[]): Verification[] {
  const resultat = new Map<string, Verification>();
  const ajouter = (cle: string | undefined, facteur: string | null) => {
    if (!cle) return;
    const v = resultat.get(cle) ?? { cle, ...VERIFICATIONS[cle], facteurs: [] };
    if (facteur && !v.facteurs.includes(facteur)) v.facteurs.push(facteur);
    resultat.set(cle, v);
  };
  for (const nom of incertains) ajouter(VERIFICATION_PAR_FACTEUR[nom], nom);
  for (const r of risques) ajouter(VERIFICATION_PAR_RISQUE[r.code], null);
  return [...resultat.values()];
}

export const LIBELLE_NIVEAU_RISQUE: Record<RisqueDTO["niveau"], string> = {
  eleve: "Important",
  attention: "À surveiller",
  info: "À noter",
};

export function formaterValeur(cle: string, valeur: ObservationDTO["valeur"]): string {
  if (valeur === null || valeur === undefined) return "—";
  if (typeof valeur === "boolean") return valeur ? "Oui" : "Non";
  if (cle === "texture_sol" && typeof valeur === "string") return LIBELLE_TEXTURE[valeur] ?? valeur;
  const unite = FACTEURS[cle]?.unite;
  const texte = typeof valeur === "number" ? fmt(valeur) : valeur;
  return unite ? `${texte} ${unite}` : texte;
}

// ── Lecture du résultat pour un non-spécialiste ──────────────────────
//
// Toutes ces fonctions RANGENT ce que le moteur a renvoyé (plancher/plafond
// de chaque facteur, statut de preuve, source) : elles ne calculent aucune
// classe et ne modifient aucune borne.

export type Effet = "favorable" | "defavorable" | "incertain" | "inconnu";

export const LIBELLE_EFFET: Record<Effet, string> = {
  favorable: "Joue en faveur",
  defavorable: "Pèse sur le résultat",
  incertain: "Trop incertain pour conclure",
  inconnu: "Inconnu",
};

/**
 * Effet d'un facteur sur le résultat, lu dans ses bornes :
 * - même dans le meilleur cas, il n'atteint pas S1 → il pèse ;
 * - au pire, il reste S1 ou S2 → il joue en faveur ;
 * - connu mais avec une fourchette qui va jusqu'à S3/N → trop incertain ;
 * - sans donnée → inconnu.
 */
export function effetFacteur(f: ResultatFacteurDTO): Effet {
  if (f.statut === "inconnu") return "inconnu";
  if (f.plafond !== "S1") return "defavorable";
  if (ORDRE[f.plancher] <= ORDRE.S2) return "favorable";
  return "incertain";
}

export type Fiabilite = {
  niveau: "etablie" | "indicative" | "partielle" | "faible";
  titre: string;
  detail: string;
  /** Nombre de facteurs du moteur par statut de preuve. */
  parStatut: Partial<Record<Statut, number>>;
};

const pluriel = (n: number, mot: string, motPluriel = `${mot}s`) => `${n} ${n > 1 ? motPluriel : mot}`;

/**
 * Fiabilité des DONNÉES de l'évaluation (pas une note du terrain), d'après
 * les statuts de preuve des facteurs :
 * - établie   : tout est mesuré ou vérifié ;
 * - indicative: tout est connu, mais au moins une donnée est estimée, déclarée ou observée ;
 * - partielle : au moins une donnée inconnue ;
 * - faible    : la moitié ou plus des données sont inconnues.
 */
export function fiabilite(facteurs: ResultatFacteurDTO[]): Fiabilite {
  const parStatut: Partial<Record<Statut, number>> = {};
  for (const f of facteurs) parStatut[f.statut] = (parStatut[f.statut] ?? 0) + 1;
  const total = facteurs.length;
  const inconnus = parStatut.inconnu ?? 0;
  const solides = (parStatut.mesure ?? 0) + (parStatut.verifie ?? 0);
  const estimes = parStatut.estime ?? 0;
  const declares = (parStatut.declare ?? 0) + (parStatut.observe ?? 0);

  const morceaux = [
    solides && `${pluriel(solides, "mesurée")} ou vérifiée${solides > 1 ? "s" : ""}`,
    estimes && `${pluriel(estimes, "estimée")} par modèle`,
    declares && `${pluriel(declares, "déclarée")} sans contrôle`,
    inconnus && pluriel(inconnus, "inconnue"),
  ].filter(Boolean);
  const detail = `Sur ${total} informations : ${morceaux.join(", ")}.`;

  if (inconnus * 2 >= total) return { niveau: "faible", titre: "Données très incomplètes", detail, parStatut };
  if (inconnus > 0) return { niveau: "partielle", titre: "Données incomplètes", detail, parStatut };
  if (solides < total) return { niveau: "indicative", titre: "Données indicatives", detail, parStatut };
  return { niveau: "etablie", titre: "Données mesurées ou vérifiées", detail, parStatut };
}

/** Source automatique dont le libellé ouvre ``source`` (suffixe « — centre de la commune » toléré). */
export function sourceAutomatique(source: string | null | undefined, sources: SourceAutomatiqueDTO[]): SourceAutomatiqueDTO | null {
  if (!source) return null;
  return sources.find((s) => source === s.libelle || source.startsWith(`${s.libelle} — `)) ?? null;
}

export type Provenance = {
  /** Qui a fourni l'information, en clair. */
  origine: "akal" | "annonce" | "utilisateur" | "aucune";
  libelle: string;
  detail: string | null;
};

export function provenance(obs: ObservationDTO | undefined, sources: SourceAutomatiqueDTO[]): Provenance {
  if (!obs || obs.statut === "inconnu") return { origine: "aucune", libelle: "Aucune source", detail: null };
  if (obs.source === SOURCE_PARCELLE) {
    return { origine: "annonce", libelle: "Annonce du vendeur", detail: "Déclaration non contrôlée" };
  }
  const auto = sourceAutomatique(obs.source, sources);
  if (auto) {
    const zone = obs.source.endsWith("centre de la commune") ? " · lue au centre de la commune" : "";
    return { origine: "akal", libelle: auto.libelle, detail: `${auto.nature} · ${auto.resolution}${zone}` };
  }
  return { origine: "utilisateur", libelle: obs.source || "Saisie manuelle", detail: "Apportée lors de l'évaluation" };
}

const formatJour = new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium" });

/** Date et fraîcheur d'une information, quand elles sont connues. */
export function fraicheur(obs: ObservationDTO | undefined, sources: SourceAutomatiqueDTO[]): string | null {
  if (!obs || obs.statut === "inconnu") return null;
  const auto = sourceAutomatique(obs.source, sources);
  const morceaux: string[] = [];
  if (auto) morceaux.push(auto.periode.charAt(0).toUpperCase() + auto.periode.slice(1));
  if (obs.date) {
    const d = new Date(obs.date);
    if (!Number.isNaN(d.getTime())) morceaux.push(`obtenue le ${formatJour.format(d)}`);
  }
  return morceaux.length ? morceaux.join(" · ") : null;
}

export type Manque = { nom: string; pourquoi: string };

/**
 * Facteurs restés inconnus et POURQUOI : aucune source n'existe encore, la
 * position du terrain est trop imprécise pour la source, ou la source n'a
 * pas répondu.
 */
export function manques(
  facteurs: ResultatFacteurDTO[],
  referentiel: Pick<ReferentielDTO, "sources_automatiques" | "facteurs_sans_source">,
  precision: PrecisionLocalisation,
): Manque[] {
  return facteurs.filter((f) => f.statut === "inconnu").map((f) => {
    const source = referentiel.sources_automatiques.find((s) => s.facteurs.includes(f.nom));
    let pourquoi: string;
    if (!source) {
      pourquoi = referentiel.facteurs_sans_source[f.nom] ?? "AKAL ne dispose pas encore de source pour cette information.";
    } else if (precision === "absente") {
      pourquoi = "La position du terrain n'est pas connue : AKAL ne peut pas consulter les cartes.";
    } else if (RANG_PRECISION[precision] > RANG_PRECISION[source.precision_requise]) {
      pourquoi = `Le terrain n'est situé qu'au ${precision === "commune" ? "centre de sa commune" : "centre de sa région"} : trop imprécis pour la carte ${source.libelle} (${source.resolution}).`;
    } else {
      pourquoi = `${source.libelle} n'a pas fourni cette information lors de l'analyse.`;
    }
    return { nom: f.nom, pourquoi };
  });
}

const RANG_PRECISION: Record<PrecisionLocalisation, number> = { parcelle: 0, commune: 1, region: 2, absente: 3 };

export const LIBELLE_PRECISION: Record<PrecisionLocalisation, string> = {
  parcelle: "Position du terrain indiquée dans l'annonce",
  commune: "Seul le centre de la commune est connu",
  region: "Seul le centre de la région est connu",
  absente: "Position du terrain inconnue",
};

/**
 * Vérifications recommandées, précédées — si la position est imprécise —
 * de ce qui débloquerait la collecte automatique : localiser le terrain.
 */
export function recommandations(
  evaluation: Pick<EvaluationDTO, "resultat">,
  precision: PrecisionLocalisation,
  sources: SourceAutomatiqueDTO[],
): Verification[] {
  const r = evaluation.resultat;
  const liste = verificationsRecommandees(r.facteurs_incertains, r.risques);
  if (precision === "parcelle") return liste;
  const bloques = sources
    .filter((s) => RANG_PRECISION[precision] > RANG_PRECISION[s.precision_requise])
    .flatMap((s) => s.facteurs)
    .filter((nom) => r.facteurs.some((f) => f.nom === nom && f.statut === "inconnu"));
  if (!bloques.length && precision !== "absente") return liste;
  return [
    {
      cle: "localisation",
      titre: "Localiser précisément le terrain",
      detail: "Avec la position exacte de la parcelle, AKAL peut lire lui-même les cartes de sols et de relief.",
      facteurs: bloques,
    },
    ...liste,
  ];
}

/**
 * Aperçu de la fiche parcelle : la plus récente évaluation de chaque culture.
 * L'historique du backend est déjà trié du plus récent au plus ancien ; on
 * re-trie quand même par date pour ne pas dépendre de cet ordre.
 */
export function dernieresParCulture(historique: ResumeEvaluationDTO[]): ResumeEvaluationDTO[] {
  const parCulture = new Map<string, ResumeEvaluationDTO>();
  for (const e of historique) {
    const actuelle = parCulture.get(e.culture);
    if (!actuelle || e.evalue_le > actuelle.evalue_le) parCulture.set(e.culture, e);
  }
  return [...parCulture.values()].sort((a, b) => (a.evalue_le < b.evalue_le ? 1 : -1));
}

// ── Suggestions : que cultiver sur ce terrain ? ───────────────────────
//
// Toutes les cultures sont évaluées sur la MÊME collecte (un « lot »). On
// les range de la plus à la moins adaptée. Quand UNE seule inconnue (en
// pratique la salinité) empêche de conclure, on dit à quelle condition le
// résultat tient, au lieu d'afficher « Indéterminé » partout. Le moteur, lui,
// garde N comme pire cas : rien n'est recalculé, on relit seulement les
// bornes par facteur qu'il a renvoyées (classe globale = pire facteur).

/** Au-delà, la condition ne dirait plus rien d'utile : le résultat reste indéterminé. */
export const MAX_CONDITIONS = 1;

const pire = (a: Classe, b: Classe): Classe => (ORDRE[a] >= ORDRE[b] ? a : b);

export type Condition = {
  facteur: string;
  /** « si le sol n'est pas salé » */
  texte: string;
  /** « très favorable jusqu'à 6 dS/m » */
  detail: string | null;
};

export type SousCondition = { plafond: Classe; plancher: Classe; conditions: Condition[] };

/** Valeur jusqu'à laquelle un critère décroissant reste S1 (sel, pente…), si elle est finie. */
export function seuilTresFavorable(culture: Pick<CultureDTO, "criteres">, facteur: string): number | null {
  const critere = culture.criteres[facteur];
  if (critere?.type !== "numerique") return null;
  const bande = critere.bandes.find(([c, lo]) => c === "S1" && nombre(lo) <= 0);
  if (!bande) return null;
  const haut = nombre(bande[2]);
  return Number.isFinite(haut) ? haut : null;
}

function condition(facteur: string, culture: Pick<CultureDTO, "criteres">): Condition {
  if (facteur === "salinite_ece_dsm") {
    const seuil = seuilTresFavorable(culture, facteur);
    return {
      facteur,
      texte: "si le sol n'est pas salé",
      detail: seuil === null ? null : `très favorable jusqu'à ${fmt(seuil)} dS/m de sel`,
    };
  }
  return { facteur, texte: `si ${libelleFacteur(facteur).toLowerCase()} ne pose pas de problème`, detail: null };
}

/**
 * La fourchette que donneraient les seules données connues, et à quelles
 * conditions elle tient. ``null`` si le résultat est déjà établi, si aucune
 * inconnue ne le change, ou s'il y a trop d'inconnues pour conclure.
 */
export function resultatSousCondition(
  evaluation: Pick<EvaluationDTO, "resultat">,
  culture: Pick<CultureDTO, "criteres">,
): SousCondition | null {
  const r = evaluation.resultat;
  if (r.classe) return null;
  const inconnus = r.facteurs.filter((f) => f.statut === "inconnu");
  const connus = r.facteurs.filter((f) => f.statut !== "inconnu");
  if (!inconnus.length || inconnus.length > MAX_CONDITIONS || !connus.length) return null;
  const plafond = connus.map((f) => f.plafond).reduce(pire);
  const plancher = connus.map((f) => f.plancher).reduce(pire);
  if (plafond === r.plafond && plancher === r.plancher) return null;
  return { plafond, plancher, conditions: inconnus.map((f) => condition(f.nom, culture)) };
}

/** « Très favorable », « Favorable » (S1 à S2) ou « Entre … et … ». */
export function titreFourchette(plafond: Classe, plancher: Classe): string {
  if (plafond === plancher) return POTENTIEL[plafond];
  if (plafond === "S1" && plancher === "S2") return "Favorable";
  return `Entre « ${POTENTIEL[plafond]} » et « ${POTENTIEL[plancher]} »`;
}

export type Suggestion = {
  culture: CultureDTO;
  evaluation: EvaluationDTO;
  sousCondition: SousCondition | null;
  /** Fourchette affichée et triée : celle sous condition quand elle existe. */
  plafond: Classe;
  plancher: Classe;
  /** Sel toléré en restant très favorable (dS/m) : départage les ex aequo. */
  toleranceSel: number | null;
};

/**
 * Les cultures de la plus à la moins adaptée : meilleur cas, puis pire cas,
 * puis les résultats sans condition avant ceux sous condition, puis — à
 * égalité — la culture qui tolère le plus le sel, que l'inconnue menace le moins.
 */
export function classerSuggestions(evaluations: EvaluationDTO[], cultures: CultureDTO[]): Suggestion[] {
  const parCode = new Map(cultures.map((c) => [c.code, c]));
  const suggestions: Suggestion[] = [];
  for (const evaluation of evaluations) {
    const culture = parCode.get(evaluation.culture);
    if (!culture) continue;
    const sousCondition = resultatSousCondition(evaluation, culture);
    suggestions.push({
      culture,
      evaluation,
      sousCondition,
      plafond: sousCondition?.plafond ?? evaluation.resultat.plafond,
      plancher: sousCondition?.plancher ?? evaluation.resultat.plancher,
      toleranceSel: seuilTresFavorable(culture, "salinite_ece_dsm"),
    });
  }
  return suggestions.sort((a, b) =>
    ORDRE[a.plafond] - ORDRE[b.plafond]
    || ORDRE[a.plancher] - ORDRE[b.plancher]
    || Number(!!a.sousCondition) - Number(!!b.sousCondition)
    || (b.toleranceSel ?? -Infinity) - (a.toleranceSel ?? -Infinity)
    || a.culture.nom.localeCompare(b.culture.nom, "fr"));
}

/** Titre d'une suggestion : « Favorable (S1 à S2) », sinon le titre du moteur. */
export function titreSuggestion(s: Suggestion): string {
  if (!s.sousCondition) return titreResultat(s.evaluation.resultat);
  const { plafond, plancher } = s.sousCondition;
  return `${titreFourchette(plafond, plancher)} (${plafond === plancher ? plafond : `${plafond} à ${plancher}`})`;
}

/** Badge d'une suggestion, lu sur la fourchette affichée. */
export function badgeSuggestion(s: Suggestion): string {
  return badgeAgriScore({ classe: s.plafond === s.plancher ? s.plafond : null, plafond: s.plafond, plancher: s.plancher });
}

export type AnalysePassee = { cle: string; lot: string | null; evalue_le: string; resumes: ResumeEvaluationDTO[] };

/**
 * Historique regroupé par analyse : un lot = une ligne. Les anciennes
 * évaluations d'une culture isolée (sans lot) restent une ligne chacune.
 */
export function analysesPassees(historique: ResumeEvaluationDTO[]): AnalysePassee[] {
  const groupes = new Map<string, AnalysePassee>();
  for (const h of historique) {
    const cle = h.lot ?? h.id;
    const g = groupes.get(cle) ?? { cle, lot: h.lot, evalue_le: h.evalue_le, resumes: [] };
    g.resumes.push(h);
    groupes.set(cle, g);
  }
  return [...groupes.values()].sort((a, b) => (a.evalue_le < b.evalue_le ? 1 : -1));
}
