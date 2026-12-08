import { describe, expect, it } from "vitest";
import type {
  Classe,
  CritereCategorielDTO,
  CritereNumeriqueDTO,
  CultureDTO,
  EvaluationDTO,
  ObservationDTO,
  ResultatFacteurDTO,
  ResumeEvaluationDTO,
  RisqueDTO,
  SourceAutomatiqueDTO,
  Statut,
} from "./agriscore-v2-api";
import {
  analysesPassees,
  badgeAgriScore,
  badgeSuggestion,
  classerSuggestions,
  resultatSousCondition,
  seuilTresFavorable,
  titreFourchette,
  titreSuggestion,
  cleDepuisChamp,
  effetFacteur,
  fiabilite,
  fraicheur,
  manques,
  provenance,
  recommandations,
  verdict,
  verificationsRecommandees,
  construireCorps,
  decrireIntervalle,
  decrireSeuils,
  dernieresParCulture,
  formaterValeur,
  saisieDepuisDonnees,
  saisieVide,
  titreResultat,
  valeursHorsDomaine,
} from "./agriscore-v2-presentation";

const CLES = ["profondeur_sol_cm", "texture_sol", "pente_pct", "irrigation_disponible"];

const obs = (o: Partial<ObservationDTO>): ObservationDTO => ({
  valeur: null, statut: "inconnu", source: "", unite: "", incertitude: null, date: null, ...o,
});

describe("decrireSeuils", () => {
  it("décrit un critère croissant comme le moteur l'applique, N en « sinon »", () => {
    const profondeur: CritereNumeriqueDTO = {
      type: "numerique", valide: false, domaine: [0, "inf"],
      bandes: [["S1", 100, "inf"], ["S2", 60, 100], ["S3", 40, 60]],
    };
    expect(decrireSeuils(profondeur)).toEqual([
      { classe: "S1", texte: "≥ 100" },
      { classe: "S2", texte: "60–100" },
      { classe: "S3", texte: "40–60" },
      { classe: "N", texte: "sinon" },
    ]);
  });

  it("décrit un critère décroissant par « ≤ »", () => {
    expect(decrireIntervalle(0, 8)).toBe("≤ 8");
  });

  it("regroupe les catégories par classe et omet les classes vides", () => {
    const texture: CritereCategorielDTO = {
      type: "categoriel", valide: false,
      classes: { argileux: "S2", franc: "S1", limoneux: "S1", sableux: "S2" },
    };
    expect(decrireSeuils(texture)).toEqual([
      { classe: "S1", texte: "Franche, Limoneuse" },
      { classe: "S2", texte: "Argileuse, Sableuse" },
    ]);
  });
});

describe("construireCorps", () => {
  it("omet les lignes vides : une donnée absente reste inconnue", () => {
    const { corps, erreurs } = construireCorps("olivier", saisieVide(CLES));
    expect(erreurs).toEqual([]);
    expect(corps).toEqual({ culture: "olivier", observations: {} });
  });

  it("convertit nombres (virgule acceptée), catégories et booléens, avec unité et source", () => {
    const saisie = saisieVide(CLES);
    saisie.profondeur_sol_cm = { valeur: "80", statut: "mesure", incertitude: "", source: " fosse " };
    saisie.pente_pct = { valeur: "4,5", statut: "estime", incertitude: "1", source: "" };
    saisie.texture_sol = { valeur: "limoneux", statut: "observe", incertitude: "", source: "" };
    saisie.irrigation_disponible = { valeur: "non", statut: "declare", incertitude: "", source: "" };
    const { corps, erreurs } = construireCorps("olivier", saisie);
    expect(erreurs).toEqual([]);
    expect(corps.observations).toEqual({
      profondeur_sol_cm: { valeur: 80, statut: "mesure", unite: "cm", source: "fosse" },
      pente_pct: { valeur: 4.5, statut: "estime", unite: "%", incertitude: 1 },
      texture_sol: { valeur: "limoneux", statut: "observe" },
      irrigation_disponible: { valeur: false, statut: "declare" },
    });
  });

  it("signale un nombre illisible ou une marge négative au lieu de les envoyer", () => {
    const saisie = saisieVide(CLES);
    saisie.profondeur_sol_cm = { valeur: "beaucoup", statut: "mesure", incertitude: "", source: "" };
    saisie.pente_pct = { valeur: "3", statut: "mesure", incertitude: "-1", source: "" };
    const { corps, erreurs } = construireCorps("orge", saisie);
    expect(erreurs.map((e) => e.cle)).toEqual(["profondeur_sol_cm", "pente_pct"]);
    expect(corps.observations).toEqual({});
  });
});

describe("saisieDepuisDonnees", () => {
  it("reprend les données saisies mais pas celles tirées de l'annonce", () => {
    const saisie = saisieDepuisDonnees(CLES, {
      profondeur_sol_cm: obs({ valeur: 80, statut: "mesure", incertitude: 5, source: "labo" }),
      irrigation_disponible: obs({ valeur: true, statut: "declare", source: "annonces.Parcelle.acces_eau" }),
      inconnue_du_formulaire: obs({ valeur: 1, statut: "mesure" }),
    });
    expect(saisie.profondeur_sol_cm).toEqual({ valeur: "80", statut: "mesure", incertitude: "5", source: "labo" });
    expect(saisie.irrigation_disponible.statut).toBe("inconnu");
    expect(saisie).not.toHaveProperty("inconnue_du_formulaire");
  });

  it("ne reprend pas les données collectées automatiquement par AKAL", () => {
    const saisie = saisieDepuisDonnees(CLES, {
      pente_pct: obs({ valeur: 2, statut: "estime", source: "Copernicus GLO-90 via Open-Meteo" }),
      texture_sol: obs({ valeur: "franc", statut: "estime", source: "SoilGrids 2.0 (ISRIC) — centre de la commune" }),
      profondeur_sol_cm: obs({ valeur: 90, statut: "mesure", source: "fosse" }),
    }, SOURCES);
    expect(saisie.pente_pct.statut).toBe("inconnu");
    expect(saisie.texture_sol.statut).toBe("inconnu");
    expect(saisie.profondeur_sol_cm.valeur).toBe("90");
  });

  it("remet un booléen saisi sous la forme attendue par le sélecteur", () => {
    const saisie = saisieDepuisDonnees(CLES, { irrigation_disponible: obs({ valeur: true, statut: "mesure" }) });
    expect(saisie.irrigation_disponible.valeur).toBe("oui");
    expect(construireCorps("olivier", saisie).corps.observations.irrigation_disponible.valeur).toBe(true);
  });
});

describe("libellés", () => {
  it("titre : classe définitive ou fourchette", () => {
    expect(titreResultat({ classe: "S2", plancher: "S2", plafond: "S2" })).toBe("Favorable avec contraintes (S2)");
    expect(titreResultat({ classe: null, plancher: "N", plafond: "S2" })).toBe("Entre S2 et N");
    expect(titreResultat({ classe: null, plancher: "N", plafond: "S1" })).toBe("Indéterminé (S1 à N)");
  });

  it("badge : classe, fourchette, ou « ? » quand rien n'est exclu", () => {
    expect(badgeAgriScore({ classe: "S2", plancher: "S2", plafond: "S2" })).toBe("S2");
    expect(badgeAgriScore({ classe: null, plancher: "S3", plafond: "S1" })).toBe("S1–S3");
    expect(badgeAgriScore({ classe: null, plancher: "N", plafond: "S1" })).toBe("?");
  });

  it("champ d'erreur backend → facteur", () => {
    expect(cleDepuisChamp("observations.pente_pct.statut")).toBe("pente_pct");
    expect(cleDepuisChamp("culture")).toBeNull();
    expect(cleDepuisChamp(null)).toBeNull();
  });

  it("formate valeurs avec unité, texture et booléen", () => {
    expect(formaterValeur("pente_pct", 4.5)).toMatch(/^4,5\s%$/);
    expect(formaterValeur("texture_sol", "franc")).toBe("Franche");
    expect(formaterValeur("irrigation_disponible", false)).toBe("Non");
    expect(formaterValeur("ph_eau", null)).toBe("—");
  });
});

describe("valeursHorsDomaine", () => {
  const criteres: Record<string, CritereNumeriqueDTO> = {
    ph_eau: { type: "numerique", valide: false, domaine: [0, 14], bandes: [["S1", 6, 8]] },
    pente_pct: { type: "numerique", valide: false, domaine: [0, "inf"], bandes: [["S1", 0, 8]] },
  };

  it("pointe le facteur hors domaine physique, pas les autres", () => {
    const erreurs = valeursHorsDomaine(
      { culture: "olivier", observations: {
        ph_eau: { valeur: 20, statut: "mesure" },
        pente_pct: { valeur: 45, statut: "mesure" },
        eau_volume_m3_ha_an: { valeur: -3, statut: "mesure" }, // annexe : contrôlée par le backend
      } },
      criteres,
    );
    expect(erreurs).toEqual([{ cle: "ph_eau", message: "Valeur impossible : doit être comprise entre 0 et 14." }]);
  });

  it("borne ouverte : message « ≥ »", () => {
    const [e] = valeursHorsDomaine({ culture: "orge", observations: { pente_pct: { valeur: -1, statut: "mesure" } } }, criteres);
    expect(e.message).toBe("Valeur impossible : doit être ≥ 0.");
  });
});

// ── Interprétation du résultat : lecture seule de la sortie du moteur ──

const f = (o: Partial<ResultatFacteurDTO> & { nom: string }): ResultatFacteurDTO => ({
  plancher: "S1", plafond: "S1", statut: "mesure", valeur: 1, raison: "", seuil_valide: false, ...o,
});

// Sortie réelle du moteur (olivier, profondeur 80 cm mesurée, pluie estimée,
// salinité et pH inconnus) — cf. l'évaluation faite en développement.
const FACTEURS_OLIVIER: ResultatFacteurDTO[] = [
  f({ nom: "profondeur_sol_cm", plancher: "S2", plafond: "S2", valeur: 80 }),
  f({ nom: "texture_sol", plancher: "S2", plafond: "S1", statut: "observe", valeur: "limoneux" }),
  f({ nom: "pente_pct", valeur: 4 }),
  f({ nom: "salinite_ece_dsm", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null }),
  f({ nom: "pluviometrie_mm", plancher: "S3", plafond: "S1", statut: "estime", valeur: 420 }),
  f({ nom: "ph_eau", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null }),
];

describe("verdict", () => {
  it("classe établie : libellé courant de la classe", () => {
    expect(verdict({ classe: "S1", plancher: "S1", plafond: "S1" })).toMatchObject({ niveau: "etabli", titre: "Très favorable" });
  });
  it("fourchette complète : indéterminé, sans prétendre à une classe", () => {
    expect(verdict({ classe: null, plancher: "N", plafond: "S1" })).toMatchObject({ niveau: "indetermine", titre: "AgriScore indéterminé" });
  });
  it("fourchette partielle : meilleur et pire cas, dans l'ordre du moteur", () => {
    const v = verdict({ classe: null, plancher: "N", plafond: "S2" });
    expect(v.niveau).toBe("fourchette");
    expect(v.titre).toBe("Entre « Favorable avec contraintes » et « Défavorable »");
  });
});

describe("lecture des facteurs", () => {
  it("effet lu dans les bornes du moteur, sans recalcul", () => {
    expect(FACTEURS_OLIVIER.map((x) => [x.nom, effetFacteur(x)])).toEqual([
      ["profondeur_sol_cm", "defavorable"], // au mieux S2
      ["texture_sol", "favorable"],         // au pire S2
      ["pente_pct", "favorable"],
      ["salinite_ece_dsm", "inconnu"],
      ["pluviometrie_mm", "incertain"],     // S1…S3
      ["ph_eau", "inconnu"],
    ]);
  });

  it("fiabilité des données d'après les statuts de preuve", () => {
    expect(fiabilite(FACTEURS_OLIVIER)).toMatchObject({
      niveau: "partielle",
      detail: "Sur 6 informations : 2 mesurées ou vérifiées, 1 estimée par modèle, 1 déclarée sans contrôle, 2 inconnues.",
    });
    expect(fiabilite(FACTEURS_OLIVIER.map((x) => ({ ...x, statut: "inconnu" as const }))).niveau).toBe("faible");
    expect(fiabilite(FACTEURS_OLIVIER.map((x) => ({ ...x, statut: "estime" as const }))).niveau).toBe("indicative");
    expect(fiabilite(FACTEURS_OLIVIER.map((x) => ({ ...x, statut: "mesure" as const }))).niveau).toBe("etablie");
  });
});

const SOURCES: SourceAutomatiqueDTO[] = [
  {
    code: "soilgrids", libelle: "SoilGrids 2.0 (ISRIC)", fournisseur: "ISRIC", nature: "Carte des sols", resolution: "maille de 250 m",
    periode: "carte publiée en 2020", limites: "", conditions: "", statut_attribue: "estime", precision_requise: "parcelle", facteurs: ["ph_eau", "texture_sol"],
  },
  {
    code: "era5", libelle: "ERA5 via Open-Meteo", fournisseur: "ECMWF", nature: "Réanalyse climatique", resolution: "maille ≈ 11 km",
    periode: "moyenne annuelle 1991–2020", limites: "", conditions: "", statut_attribue: "estime", precision_requise: "commune", facteurs: ["pluviometrie_mm"],
  },
  {
    code: "glo90", libelle: "Copernicus GLO-90 via Open-Meteo", fournisseur: "ESA", nature: "MNT", resolution: "maille de 90 m",
    periode: "2011–2015", limites: "", conditions: "", statut_attribue: "estime", precision_requise: "parcelle", facteurs: ["pente_pct"],
  },
];
const REF = { sources_automatiques: SOURCES, facteurs_sans_source: { salinite_ece_dsm: "Aucune source de salinité." } };

describe("provenance et fraîcheur", () => {
  it("distingue AKAL, l'annonce, l'utilisateur et l'absence de source", () => {
    expect(provenance(obs({ valeur: 7, statut: "estime", source: "SoilGrids 2.0 (ISRIC)" }), SOURCES))
      .toEqual({ origine: "akal", libelle: "SoilGrids 2.0 (ISRIC)", detail: "Carte des sols · maille de 250 m" });
    expect(provenance(obs({ valeur: 400, statut: "estime", source: "ERA5 via Open-Meteo — centre de la commune" }), SOURCES).detail)
      .toBe("Réanalyse climatique · maille ≈ 11 km · lue au centre de la commune");
    expect(provenance(obs({ valeur: true, statut: "declare", source: "annonces.Parcelle.acces_eau" }), SOURCES).origine).toBe("annonce");
    expect(provenance(obs({ valeur: 7, statut: "mesure", source: "Labo" }), SOURCES)).toMatchObject({ origine: "utilisateur", libelle: "Labo" });
    expect(provenance(undefined, SOURCES).origine).toBe("aucune");
  });

  it("une source dont le nom ressemble sans correspondre n'est pas prise pour AKAL", () => {
    expect(provenance(obs({ valeur: 7, statut: "mesure", source: "SoilGrids 2.0 (ISRIC) maison" }), SOURCES).origine).toBe("utilisateur");
  });

  it("date d'obtention et période de la donnée", () => {
    const t = fraicheur(obs({ valeur: 400, statut: "estime", source: "ERA5 via Open-Meteo", date: "2026-12-07T20:42:39+00:00" }), SOURCES);
    expect(t).toMatch(/^Moyenne annuelle 1991–2020 · obtenue le 7 déc\.? 2026$/);
    expect(fraicheur(obs({ valeur: 7, statut: "mesure", source: "Labo" }), SOURCES)).toBeNull();
  });
});

describe("ce qui manque et pourquoi", () => {
  it("aucune source, position trop imprécise, ou source muette", () => {
    const inconnus = ["salinite_ece_dsm", "ph_eau", "pluviometrie_mm"].map((nom) => f({ nom, statut: "inconnu", plancher: "N", valeur: null }));
    expect(manques(inconnus, REF, "commune").map((m) => m.pourquoi)).toEqual([
      "Aucune source de salinité.",
      "Le terrain n'est situé qu'au centre de sa commune : trop imprécis pour la carte SoilGrids 2.0 (ISRIC) (maille de 250 m).",
      "ERA5 via Open-Meteo n'a pas fourni cette information lors de l'analyse.",
    ]);
    expect(manques(inconnus, REF, "absente")[1].pourquoi).toMatch(/position du terrain n'est pas connue/);
  });

  it("localiser le terrain est recommandé en premier quand cela débloquerait des données", () => {
    const facteurs = [f({ nom: "ph_eau", statut: "inconnu", plancher: "N", valeur: null })];
    const ev = { resultat: { facteurs, facteurs_incertains: ["ph_eau"], risques: [] } } as never;
    expect(recommandations(ev, "commune", SOURCES).map((r) => r.cle)).toEqual(["localisation", "analyse_sol"]);
    expect(recommandations(ev, "parcelle", SOURCES).map((r) => r.cle)).toEqual(["analyse_sol"]);
  });
});

describe("verificationsRecommandees", () => {
  it("regroupe les facteurs sous une même vérification et ajoute celles des risques", () => {
    const risques: RisqueDTO[] = [
      { code: "droit_eau_non_verifie", niveau: "attention", message: "", facteur: "irrigation_disponible" },
      { code: "inconnu_du_front", niveau: "info", message: "", facteur: null },
    ];
    const v = verificationsRecommandees(["salinite_ece_dsm", "ph_eau", "pluviometrie_mm"], risques);
    expect(v.map((x) => [x.cle, x.facteurs])).toEqual([
      ["analyse_sol", ["salinite_ece_dsm", "ph_eau"]],
      ["pluie", ["pluviometrie_mm"]],
      ["eau", []],
    ]);
  });

  it("rien à vérifier quand le résultat est établi et sans risque", () => {
    expect(verificationsRecommandees([], [])).toEqual([]);
  });
});

describe("dernieresParCulture", () => {
  const ev = (id: string, culture: string, evalue_le: string): ResumeEvaluationDTO => ({
    id, culture, evalue_le, lot: null, classe: "S2", plancher: "S2", plafond: "S2",
    conditionnel: false, referentiel_empreinte: "x", experimental: true,
  });

  it("garde la plus récente de chaque culture, la plus récente en tête", () => {
    const r = dernieresParCulture([
      ev("1", "olivier", "2026-12-01T10:00:00Z"),
      ev("2", "ble", "2026-12-03T10:00:00Z"),
      ev("3", "olivier", "2026-12-05T10:00:00Z"),
    ]);
    expect(r.map((e) => e.id)).toEqual(["3", "2"]);
  });

  it("historique vide → aucune ligne", () => {
    expect(dernieresParCulture([])).toEqual([]);
  });
});

describe("suggestions : que cultiver ici ?", () => {
  const num = (bandes: [Classe, number, number | "inf"][]): CritereNumeriqueDTO =>
    ({ type: "numerique", valide: false, domaine: [0, "inf"], bandes });
  const culture = (code: string, nom: string, selS1: number): CultureDTO => ({
    code, nom, irrigation_attendue: false, besoin_irrigation_m3_ha_an: 0, ecw_max_dsm: 0, sources: [],
    criteres: { salinite_ece_dsm: num([["S1", 0, selS1], ["S2", selS1, selS1 * 2], ["S3", selS1 * 2, selS1 * 3]]) },
  });
  const facteur = (nom: string, plafond: Classe, plancher: Classe, statut: Statut = "estime"): ResultatFacteurDTO =>
    ({ nom, plafond, plancher, statut, valeur: statut === "inconnu" ? null : 1, raison: "", seuil_valide: false });
  const evaluation = (code: string, facteurs: ResultatFacteurDTO[]): EvaluationDTO => {
    const ordre: Classe[] = ["S1", "S2", "S3", "N"];
    const pire = (cs: Classe[]) => cs.reduce((a, b) => (ordre.indexOf(a) >= ordre.indexOf(b) ? a : b));
    const plafond = pire(facteurs.map((f) => f.plafond));
    const plancher = pire(facteurs.map((f) => f.plancher));
    return {
      id: code, parcelle_id: "p", lot: "l", culture: code, evalue_le: "2026-12-08T10:00:00Z", experimental: true,
      avertissements: [], moteur_version: "", profil_version: "", referentiel_empreinte: "", notes_entree: [],
      resultat: {
        classe: plafond === plancher ? plafond : null, plancher, plafond, conditionnel: plafond !== plancher,
        facteurs_limitants: [], facteurs_incertains: [], facteurs, risques: [], donnees_utilisees: {}, seuils_non_valides: [],
      },
    };
  };
  const SEL_INCONNU = facteur("salinite_ece_dsm", "S1", "N", "inconnu");
  const ORGE = culture("orge", "Orge (bour)", 6);
  const AMANDIER = culture("amandier", "Amandier", 1.5);
  const AGRUMES = culture("agrumes", "Agrumes", 1.7);

  it("seuil très favorable : borne haute de la bande S1", () => {
    expect(seuilTresFavorable(ORGE, "salinite_ece_dsm")).toBe(6);
    expect(seuilTresFavorable(AMANDIER, "ph_eau")).toBeNull();
  });

  it("seule la salinité inconnue : fourchette des données connues, avec la condition", () => {
    const ev = evaluation("orge", [facteur("ph_eau", "S1", "S2"), facteur("pente_pct", "S1", "S1"), SEL_INCONNU]);
    expect(ev.resultat.plancher).toBe("N");
    expect(resultatSousCondition(ev, ORGE)).toEqual({
      plafond: "S1", plancher: "S2",
      conditions: [{ facteur: "salinite_ece_dsm", texte: "si le sol n'est pas salé", detail: "très favorable jusqu'à 6 dS/m de sel" }],
    });
  });

  it("pas de condition si le résultat est établi, si l'inconnue ne change rien, ou s'il y a plusieurs inconnues", () => {
    expect(resultatSousCondition(evaluation("orge", [facteur("ph_eau", "S2", "S2", "mesure")]), ORGE)).toBeNull();
    // La pluie à elle seule va déjà jusqu'à N : la salinité ne change rien.
    expect(resultatSousCondition(evaluation("agrumes", [facteur("pluviometrie_mm", "S1", "N"), SEL_INCONNU]), AGRUMES)).toBeNull();
    expect(resultatSousCondition(evaluation("orge", [
      facteur("ph_eau", "S1", "S2"), SEL_INCONNU, facteur("profondeur_sol_cm", "S1", "N", "inconnu"),
    ]), ORGE)).toBeNull();
  });

  it("classement : meilleure fourchette d'abord, puis la culture qui tolère le plus le sel", () => {
    const connus = [facteur("ph_eau", "S1", "S2"), SEL_INCONNU];
    const classees = classerSuggestions([
      evaluation("agrumes", [facteur("pluviometrie_mm", "S1", "N"), SEL_INCONNU]),
      evaluation("amandier", connus),
      evaluation("orge", connus),
    ], [ORGE, AMANDIER, AGRUMES]);
    expect(classees.map((x) => x.culture.code)).toEqual(["orge", "amandier", "agrumes"]);
    expect(classees.map(titreSuggestion)).toEqual(["Favorable (S1 à S2)", "Favorable (S1 à S2)", "Indéterminé (S1 à N)"]);
    expect(classees.map(badgeSuggestion)).toEqual(["S1–S2", "S1–S2", "?"]);
  });

  it("titreFourchette : langage courant", () => {
    expect(titreFourchette("S2", "S2")).toBe("Favorable avec contraintes");
    expect(titreFourchette("S1", "S2")).toBe("Favorable");
    expect(titreFourchette("S2", "S3")).toBe("Entre « Favorable avec contraintes » et « Peu favorable »");
  });

  it("historique regroupé par analyse, les évaluations isolées restent seules", () => {
    const r = (id: string, lot: string | null, evalue_le: string): ResumeEvaluationDTO => ({
      id, culture: id, evalue_le, lot, classe: "S2", plancher: "S2", plafond: "S2",
      conditionnel: false, referentiel_empreinte: "x", experimental: true,
    });
    const groupes = analysesPassees([
      r("a", null, "2026-12-07T10:00:00Z"),
      r("b", "L1", "2026-12-08T10:00:00Z"),
      r("c", "L1", "2026-12-08T10:00:00Z"),
    ]);
    expect(groupes.map((g) => [g.cle, g.resumes.length])).toEqual([["L1", 2], ["a", 1]]);
  });
});
