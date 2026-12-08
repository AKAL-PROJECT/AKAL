// @vitest-environment jsdom
//
// AgriScore v2 : « que cultiver ici ? ». AKAL collecte UNE fois, évalue toutes
// les cultures sur les mêmes données et les classe ; le détail suit. Rien n'est à saisir ;
// compléter reste possible (facultatif). Le résultat affiché est celui du
// moteur — fixtures = sorties réelles de l'API.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { axe, toHaveNoViolations } from "jest-axe";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EvaluationDTO, ParcelleV2DTO, ReferentielDTO, ResumeEvaluationDTO, SuggestionsDTO } from "@/lib/agriscore-v2-api";
import { AgriScoreV2Screen } from "./AgriScoreV2Screen";

expect.extend(toHaveNoViolations);

const suggererV2Action = vi.fn();
const chargerSuggestionsV2Action = vi.fn();
const chargerEvaluationV2Action = vi.fn();
vi.mock("@/app/actions/agriscore-v2", () => ({
  suggererV2Action: (...a: unknown[]) => suggererV2Action(...a),
  chargerSuggestionsV2Action: (...a: unknown[]) => chargerSuggestionsV2Action(...a),
  chargerEvaluationV2Action: (...a: unknown[]) => chargerEvaluationV2Action(...a),
}));

const numerique = (bandes: [string, number | "inf", number | "inf"][], domaine: [number, number | "inf"] = [0, "inf"]) =>
  ({ type: "numerique", valide: false, domaine, bandes }) as never;

const SOURCES: ReferentielDTO["sources_automatiques"] = [
  {
    code: "soilgrids", libelle: "SoilGrids 2.0 (ISRIC)", fournisseur: "ISRIC", nature: "Carte mondiale des sols produite par un modèle statistique",
    resolution: "maille de 250 m", periode: "carte publiée en 2020 ; horizon 0–5 cm", limites: "Prédiction d'un modèle.", conditions: "Gratuit, CC BY 4.0.",
    statut_attribue: "estime", precision_requise: "parcelle", facteurs: ["ph_eau", "texture_sol"],
  },
  {
    code: "era5", libelle: "ERA5 via Open-Meteo", fournisseur: "Copernicus", nature: "Réanalyse climatique",
    resolution: "maille ≈ 11 km", periode: "moyenne annuelle 1991–2020", limites: "Maille large.", conditions: "Usage non commercial.",
    statut_attribue: "estime", precision_requise: "commune", facteurs: ["pluviometrie_mm"],
  },
  {
    code: "glo90", libelle: "Copernicus GLO-90 via Open-Meteo", fournisseur: "Copernicus", nature: "Modèle numérique de terrain",
    resolution: "maille de 90 m", periode: "relevé satellite 2011–2015", limites: "Pente moyenne.", conditions: "Usage non commercial.",
    statut_attribue: "estime", precision_requise: "parcelle", facteurs: ["pente_pct"],
  },
];

const REFERENTIEL: ReferentielDTO = {
  cultures: [
    {
      code: "olivier", nom: "Olivier", irrigation_attendue: false, besoin_irrigation_m3_ha_an: 4000, ecw_max_dsm: 2.7, sources: [],
      criteres: {
        profondeur_sol_cm: numerique([["S1", 100, "inf"], ["S2", 60, 100], ["S3", 40, 60]]),
        texture_sol: { type: "categoriel", valide: false, classes: { argileux: "S2", franc: "S1", limoneux: "S1", sableux: "S2" } },
        pente_pct: numerique([["S1", 0, 15], ["S2", 15, 25], ["S3", 25, 45]]),
        salinite_ece_dsm: numerique([["S1", 0, 4], ["S2", 4, 6], ["S3", 6, 8]]),
        pluviometrie_mm: numerique([["S1", 450, 800], ["S2", 300, 1000], ["S3", 200, 1200]]),
        ph_eau: numerique([["S1", 6.5, 8.5], ["S2", 6, 8.8], ["S3", 5.5, 9]], [0, 14]),
      },
    },
    {
      code: "orge", nom: "Orge (bour)", irrigation_attendue: false, besoin_irrigation_m3_ha_an: 1500, ecw_max_dsm: 5.3, sources: [],
      criteres: { salinite_ece_dsm: numerique([["S1", 0, 6], ["S2", 6, 10], ["S3", 10, 14]]) },
    },
  ],
  marges_par_statut: {},
  statuts: ["verifie", "mesure", "observe", "estime", "declare", "inconnu"],
  facteurs: ["profondeur_sol_cm", "texture_sol", "pente_pct", "salinite_ece_dsm", "pluviometrie_mm", "ph_eau"],
  annexes: ["irrigation_disponible", "eau_volume_m3_ha_an", "ecw_irrigation_dsm", "jours_gel_printemps"],
  sources_automatiques: SOURCES,
  facteurs_sans_source: {
    profondeur_sol_cm: "Aucune source intégrée ne fournit la profondeur de sol.",
    salinite_ece_dsm: "Aucune source intégrée ne fournit la salinité du sol (ECe).",
  },
};

const PARCELLE: ParcelleV2DTO = {
  id: "a9650203-8f65-4b96-9fdc-3bfd6186236d", titre: "Lot de terrain proche ville", annonce_slug: "lot-de-terrain",
  commune: "Sidi Abdellah Ghiat", surface_ha: "8.00", acces_eau: "irriguee", topographie: "plat", latitude: 31.5, longitude: -7.85,
  precision_localisation: "parcelle", cultures_annonce: ["Olivier"],
};

const DATE = "2026-12-07T20:42:39.353831+00:00";
const estime = (valeur: number | string, source: string, unite = "") => ({ valeur, statut: "estime" as const, source, unite, incertitude: null, date: DATE });

// Sortie réelle de POST …/evaluations/ avec collecte_automatique (olivier) :
// SoilGrids, ERA5 et GLO-90 « estime », profondeur et salinité sans source.
const EVAL_AUTO: EvaluationDTO = {
  id: "dd0c8586-c64d-4b98-8ff4-c2e6984cc872", parcelle_id: PARCELLE.id, lot: null, culture: "olivier", evalue_le: "2026-12-07T20:49:25.275531+00:00",
  experimental: true, avertissements: ["Évaluation expérimentale AgriScore v2 : seuils non validés."],
  moteur_version: "agriscore-v2.0.0-dev", profil_version: "profils-2026-12-04-hypotheses", referentiel_empreinte: "a9aa15aa338c3d6ca4e5",
  notes_entree: ["topographie = « plat » non convertie en pente (%) : pente laissée inconnue sans mesure."],
  resultat: {
    classe: null, plancher: "N", plafond: "S1", conditionnel: true,
    facteurs_limitants: [],
    facteurs_incertains: ["profondeur_sol_cm", "salinite_ece_dsm", "pluviometrie_mm", "texture_sol", "pente_pct", "ph_eau"],
    facteurs: [
      { nom: "profondeur_sol_cm", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null, raison: "donnée inconnue : aptitude non bornée", seuil_valide: false },
      { nom: "texture_sol", plancher: "S2", plafond: "S1", statut: "estime", valeur: "franc", raison: "franc → S1 ; estime : fourchette S1…S2", seuil_valide: false },
      { nom: "pente_pct", plancher: "S2", plafond: "S1", statut: "estime", valeur: 1.24, raison: "1.24 → S1 ; estime : fourchette S1…S2", seuil_valide: false },
      { nom: "salinite_ece_dsm", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null, raison: "donnée inconnue : aptitude non bornée", seuil_valide: false },
      { nom: "pluviometrie_mm", plancher: "S3", plafond: "S1", statut: "estime", valeur: 446.0, raison: "446 → S2 ; estime : fourchette S1…S3", seuil_valide: false },
      { nom: "ph_eau", plancher: "S2", plafond: "S1", statut: "estime", valeur: 7.8, raison: "7.8 → S1 ; estime : fourchette S1…S2", seuil_valide: false },
    ],
    risques: [{ code: "droit_eau_non_verifie", niveau: "attention", message: "Irrigation prise en compte sans vérification des droits d'eau ni du volume disponible.", facteur: "irrigation_disponible" }],
    donnees_utilisees: {
      irrigation_disponible: { valeur: true, statut: "declare", source: "annonces.Parcelle.acces_eau", unite: "", incertitude: null, date: null },
      ph_eau: estime(7.8, "SoilGrids 2.0 (ISRIC)", "pH"),
      texture_sol: estime("franc", "SoilGrids 2.0 (ISRIC)"),
      pluviometrie_mm: estime(446.0, "ERA5 via Open-Meteo", "mm"),
      pente_pct: estime(1.24, "Copernicus GLO-90 via Open-Meteo", "%"),
    },
    seuils_non_valides: [],
  },
};

// Sortie réelle d'une évaluation avec saisie manuelle (fourchette S2…N, facteur limitant).
const EVAL_SAISIE: EvaluationDTO = {
  ...EVAL_AUTO,
  id: "42bad7a6-ec8e-4243-90a5-98a3c8acac31", evalue_le: "2026-12-07T19:42:55+00:00", notes_entree: [],
  resultat: {
    classe: null, plancher: "N", plafond: "S2", conditionnel: true,
    facteurs_limitants: ["profondeur_sol_cm"],
    facteurs_incertains: ["salinite_ece_dsm", "ph_eau", "pluviometrie_mm"],
    facteurs: [
      { nom: "profondeur_sol_cm", plancher: "S2", plafond: "S2", statut: "mesure", valeur: 80, raison: "80 → S2", seuil_valide: false },
      { nom: "texture_sol", plancher: "S2", plafond: "S1", statut: "observe", valeur: "limoneux", raison: "limoneux → S1", seuil_valide: false },
      { nom: "pente_pct", plancher: "S1", plafond: "S1", statut: "mesure", valeur: 4, raison: "4 → S1", seuil_valide: false },
      { nom: "salinite_ece_dsm", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null, raison: "donnée inconnue", seuil_valide: false },
      { nom: "pluviometrie_mm", plancher: "S3", plafond: "S1", statut: "estime", valeur: 420, raison: "420 → S2 (± 60)", seuil_valide: false },
      { nom: "ph_eau", plancher: "N", plafond: "S1", statut: "inconnu", valeur: null, raison: "donnée inconnue", seuil_valide: false },
    ],
    risques: [{ code: "gel_printanier", niveau: "attention", message: "3 jour(s) de gel printanier.", facteur: "jours_gel_printemps" }],
    donnees_utilisees: {
      profondeur_sol_cm: { valeur: 80, statut: "mesure", source: "fosse", unite: "cm", incertitude: null, date: null },
      texture_sol: { valeur: "limoneux", statut: "observe", source: "", unite: "", incertitude: null, date: null },
      pente_pct: { valeur: 4, statut: "mesure", source: "", unite: "%", incertitude: null, date: null },
      pluviometrie_mm: { valeur: 420, statut: "estime", source: "CHIRPS", unite: "mm", incertitude: 60, date: null },
      irrigation_disponible: { valeur: false, statut: "declare", source: "annonces.Parcelle.acces_eau", unite: "", incertitude: null, date: null },
    },
    seuils_non_valides: [],
  },
};

// Tout mesuré, une seule classe : résultat établi.
const EVAL_ETABLIE: EvaluationDTO = {
  ...EVAL_SAISIE,
  id: "0f0f0f0f-0000-4000-8000-000000000001",
  resultat: {
    ...EVAL_SAISIE.resultat,
    classe: "S2", plancher: "S2", plafond: "S2", conditionnel: false,
    facteurs_incertains: [], risques: [],
    facteurs: EVAL_SAISIE.resultat.facteurs.map((f) => ({ ...f, statut: "mesure" as const, plancher: f.nom === "profondeur_sol_cm" ? "S2" as const : "S1" as const, plafond: f.nom === "profondeur_sol_cm" ? "S2" as const : "S1" as const })),
  },
};

// Seule la salinité reste inconnue (iSDAsoil fournit pH, sol, profondeur).
const EVAL_SEL: EvaluationDTO = {
  ...EVAL_AUTO,
  id: "5e15e15e-0000-4000-8000-000000000001",
  resultat: {
    ...EVAL_AUTO.resultat,
    facteurs: EVAL_AUTO.resultat.facteurs.map((f) =>
      f.nom === "profondeur_sol_cm" ? { ...f, statut: "estime" as const, valeur: 200, plancher: "S2" as const }
        : f.nom === "pluviometrie_mm" ? { ...f, valeur: 533, plancher: "S2" as const } : f),
    facteurs_incertains: ["salinite_ece_dsm"],
  },
};
const ORGE_SEL: EvaluationDTO = { ...EVAL_SEL, id: "5e15e15e-0000-4000-8000-000000000002", culture: "orge" };

const LOT = "10710710-0000-4000-8000-000000000001";
const LOT_2 = "10710710-0000-4000-8000-000000000002";
const analyseDe = (evaluations: EvaluationDTO[], lot = LOT): SuggestionsDTO => ({
  lot, evalue_le: evaluations[0].evalue_le, evaluations: evaluations.map((e) => ({ ...e, lot })),
});

const resumeDe = (e: EvaluationDTO, lot: string | null = e.lot): ResumeEvaluationDTO => ({
  id: e.id, culture: e.culture, evalue_le: e.evalue_le, lot, classe: e.resultat.classe, plancher: e.resultat.plancher,
  plafond: e.resultat.plafond, conditionnel: e.resultat.conditionnel, referentiel_empreinte: "a9aa", experimental: true,
});

function rendre(props: Partial<Parameters<typeof AgriScoreV2Screen>[0]> = {}) {
  return render(
    <AgriScoreV2Screen referentiel={REFERENTIEL} parcelle={PARCELLE} historique={[]} analyseInitiale={null} {...props} />,
  );
}

const resultat = () => within(screen.getByRole("article"));
const liste = () => within(screen.getByRole("radiogroup", { name: "Que cultiver sur ce terrain ?" }));
const ouvrirComplement = () => fireEvent.click(screen.getByText(/Vous disposez d'une analyse/));
const recalculer = () => fireEvent.click(screen.getByRole("button", { name: /Recalculer l'AgriScore/ }));

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn(); // absent de jsdom
  suggererV2Action.mockReset().mockResolvedValue({ ok: true, suggestions: analyseDe([EVAL_SEL, ORGE_SEL]) });
  chargerSuggestionsV2Action.mockReset().mockResolvedValue({ ok: true, suggestions: analyseDe([EVAL_SAISIE], LOT_2) });
  chargerEvaluationV2Action.mockReset().mockResolvedValue({ ok: true, evaluation: EVAL_SAISIE });
});
afterEach(cleanup);

describe("parcours : que cultiver ici ?", () => {
  it("ne demande aucune donnée technique : un seul bouton lance l'analyse", async () => {
    const { container } = rendre();
    expect(screen.getByRole("heading", { name: "Que peut-on cultiver sur ce terrain ?" })).toBeTruthy();
    expect(screen.queryByLabelText("Pente du terrain")).toBeNull();
    expect(screen.queryByLabelText("Acidité du sol (pH)")).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });

  it("une seule collecte pour toutes les cultures, sans aucune valeur fournie", async () => {
    rendre();
    fireEvent.click(screen.getByRole("button", { name: "Analyser ce terrain" }));
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledWith(PARCELLE.id, {
      observations: {}, collecte_automatique: true,
    }));
    expect(suggererV2Action).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("radiogroup", { name: "Que cultiver sur ce terrain ?" })).toBeTruthy();
  });

  it("classe les cultures et dit à quelle condition le résultat tient", async () => {
    const { container } = rendre({ analyseInitiale: analyseDe([EVAL_SEL, ORGE_SEL]) });
    const cartes = liste().getAllByRole("radio").map((r) => r.closest("label") as HTMLElement);
    // À égalité, l'orge (sel toléré jusqu'à 6) passe devant l'olivier (4).
    expect(cartes.map((c) => c.getAttribute("data-culture"))).toEqual(["orge", "olivier"]);
    expect(cartes[0].textContent).toContain("Favorable (S1 à S2) si le sol n'est pas salé");
    expect(cartes[0].textContent).toContain("très favorable jusqu'à 6 dS/m de sel");
    expect(cartes[1].textContent).toContain("jusqu'à 4 dS/m");
    expect(cartes[0].querySelector("[data-badge]")?.getAttribute("data-badge")).toBe("S1–S2");
    expect(within(cartes[1]).getByText("Citée dans l'annonce")).toBeTruthy();
    // Le détail de la première culture s'affiche ; le moteur garde son pire cas.
    expect(resultat().getByText(/Potentiel agricole pour/).textContent).toContain("Orge (bour)");
    expect(resultat().getByRole("heading", { level: 2 }).textContent).toBe("AgriScore indéterminé");
    expect(container.querySelector("[data-sous-condition]")?.textContent).toMatch(/^Si le sol n'est pas salé : favorable \(S1 à S2\)\./);
    fireEvent.click(liste().getByLabelText(/Olivier/));
    expect(resultat().getByText(/Potentiel agricole pour/).textContent).toContain("Olivier");
    expect(await axe(container)).toHaveNoViolations();
  });

  it("plusieurs inconnues : pas de condition, le résultat reste indéterminé", () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    expect(liste().getByLabelText(/Olivier/).closest("label")?.textContent).toContain("Indéterminé (S1 à N)");
    expect(document.querySelector("[data-sous-condition]")).toBeNull();
  });

  it("mettre à jour relance une analyse de toutes les cultures", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    fireEvent.click(screen.getByRole("button", { name: "Mettre à jour l'analyse" }));
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledWith(PARCELLE.id, expect.objectContaining({ collecte_automatique: true })));
    expect((await screen.findAllByText(/Favorable \(S1 à S2\) si le sol/, { selector: "span" })).length).toBe(2);
  });

  it("une erreur serveur est affichée avec une possibilité de réessayer", async () => {
    suggererV2Action.mockResolvedValue({ ok: false, error: "Trop d'analyses automatiques pour le moment, réessayez plus tard." });
    rendre();
    fireEvent.click(screen.getByRole("button", { name: "Analyser ce terrain" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Trop d'analyses/);
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledTimes(2));
  });
});

describe("le score, présenté en premier", () => {
  it("résultat indéterminé : affiché tel quel, avec la raison et ce qui manque", async () => {
    const { container } = rendre({ analyseInitiale: analyseDe([EVAL_AUTO]), historique: [resumeDe(EVAL_AUTO)] });
    const r = resultat();
    expect(r.getByRole("heading", { level: 2 }).textContent).toBe("AgriScore indéterminé");
    expect(screen.getByRole("article").querySelector("[data-badge]")?.getAttribute("data-badge")).toBe("?");
    expect(r.getAllByRole("img", { name: "Fourchette de S1 à N" })[0].getAttribute("class")).not.toMatch(/Petite/);
    // Seuls les facteurs qui fixent le pire cas (N) sont « bloquants ».
    expect(r.getByText(/Ce qui empêche de conclure/).parentElement?.textContent)
      .toBe("Ce qui empêche de conclure : profondeur de terre cultivable (inconnue), salinité du sol (inconnue).");
    expect(r.getByText("Données incomplètes")).toBeTruthy();
    expect(r.getByText("Sur 6 informations : 4 estimées par modèle, 2 inconnues.")).toBeTruthy();
    const manque = within(r.getByRole("region", { name: /Ce qui manque encore \(2\)/ }));
    expect(manque.getByText("Aucune source intégrée ne fournit la profondeur de sol.")).toBeTruthy();
    expect(await axe(container)).toHaveNoViolations();
  });

  it("les informations utilisées montrent source, date et fiabilité, sans les présenter comme mesurées", () => {
    const { container } = rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    const ph = container.querySelector('tr[data-facteur="ph_eau"]') as HTMLElement;
    expect(ph.getAttribute("data-origine")).toBe("akal");
    expect(within(ph).getByText("SoilGrids 2.0 (ISRIC)")).toBeTruthy();
    expect(within(ph).getByText(/obtenue le/)).toBeTruthy();
    expect(within(ph).getByText("Estimée")).toBeTruthy();
    const eau = container.querySelector('tr[data-facteur="irrigation_disponible"]') as HTMLElement;
    expect(within(eau).getByText("Annonce du vendeur")).toBeTruthy();
    expect(within(eau).getByText("Non vérifiée")).toBeTruthy();
    const profondeur = container.querySelector('tr[data-facteur="profondeur_sol_cm"]') as HTMLElement;
    expect(within(profondeur).getByText("Inconnue")).toBeTruthy();
    expect(within(profondeur).getByText("Aucune source")).toBeTruthy();
  });

  it("fourchette : classes, facteur limitant, risques à part, mentions", async () => {
    const { container } = rendre({ analyseInitiale: analyseDe([EVAL_SAISIE]), historique: [resumeDe(EVAL_SAISIE)] });
    const r = resultat();
    expect(r.getByRole("heading", { level: 2 }).textContent).toBe("Entre « Favorable avec contraintes » et « Défavorable »");
    expect(screen.getByRole("article").querySelector("[data-badge]")?.getAttribute("data-badge")).toBe("S2–N");
    expect(r.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Pourquoi ce résultat", "Ce qui manque encore (2)", "Risques à prendre en compte", "Informations utilisées",
    ]);
    expect(r.getByText("facteur limitant")).toBeTruthy();
    expect(r.getByText(/ne dit rien du rendement/)).toBeTruthy();
    expect(r.getByText("Voir le raisonnement détaillé")).toBeTruthy();
    expect(await axe(container)).toHaveNoViolations();
  });

  it("classe établie : la classe seule, données mesurées", () => {
    rendre({ analyseInitiale: analyseDe([EVAL_ETABLIE]) });
    expect(resultat().getByRole("heading", { level: 2 }).textContent).toBe("Favorable avec contraintes");
    expect(screen.getByRole("article").querySelector("[data-badge]")?.getAttribute("data-badge")).toBe("S2");
    expect(resultat().getByText("Classe établie")).toBeTruthy();
    expect(resultat().getByText("Données mesurées ou vérifiées")).toBeTruthy();
  });

  it("position imprécise : l'explication et la recommandation de localiser le terrain", () => {
    const commune = { ...PARCELLE, precision_localisation: "commune" as const };
    const seulementPluie: EvaluationDTO = {
      ...EVAL_AUTO,
      resultat: {
        ...EVAL_AUTO.resultat,
        facteurs: EVAL_AUTO.resultat.facteurs.map((f) =>
          f.nom === "pluviometrie_mm" ? f : { ...f, statut: "inconnu" as const, valeur: null, plancher: "N" as const, plafond: "S1" as const }),
        donnees_utilisees: { pluviometrie_mm: estime(446, "ERA5 via Open-Meteo — centre de la commune", "mm") },
      },
    };
    const { container } = rendre({ parcelle: commune, analyseInitiale: analyseDe([seulementPluie]) });
    expect(screen.getByText("Seul le centre de la commune est connu")).toBeTruthy();
    expect(resultat().getAllByText(/centre de sa commune : trop imprécis pour la carte SoilGrids/).length).toBe(2);
    expect(resultat().getByText("Localiser précisément le terrain")).toBeTruthy();
    const pluie = container.querySelector('tr[data-facteur="pluviometrie_mm"]') as HTMLElement;
    expect(within(pluie).getByText(/lue au centre de la commune/)).toBeTruthy();
  });

  it("l'historique regroupe par analyse et recharge toutes ses cultures", async () => {
    rendre({
      analyseInitiale: analyseDe([EVAL_AUTO]),
      historique: [resumeDe(EVAL_AUTO, LOT), resumeDe(EVAL_SAISIE, LOT_2), { ...resumeDe(EVAL_SAISIE, LOT_2), id: "x", culture: "orge" }],
    });
    const region = within(screen.getByRole("region", { name: /Analyses précédentes \(2\)/ }));
    expect(region.getByText("2 cultures comparées")).toBeTruthy();
    fireEvent.click(region.getAllByRole("button")[1]);
    await waitFor(() => expect(chargerSuggestionsV2Action).toHaveBeenCalledWith(PARCELLE.id, LOT_2));
    expect(await screen.findByText("Entre « Favorable avec contraintes » et « Défavorable »")).toBeTruthy();
  });

  it("une ancienne évaluation isolée (sans lot) se recharge seule", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]), historique: [resumeDe(EVAL_AUTO, LOT), resumeDe(EVAL_SAISIE, null)] });
    fireEvent.click(within(screen.getByRole("region", { name: /Analyses précédentes/ })).getAllByRole("button")[1]);
    await waitFor(() => expect(chargerEvaluationV2Action).toHaveBeenCalledWith(EVAL_SAISIE.id));
    expect(await screen.findByText(/Ancienne analyse d'une seule culture/)).toBeTruthy();
  });
});

describe("compléter (facultatif)", () => {
  it("est replié et montre ce qu'AKAL sait déjà", () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    expect(screen.getByText(/Vous disposez d'une analyse/).closest("details")?.open).toBe(false);
    ouvrirComplement();
    expect(screen.getByText("Déjà connu : 7,8 — estimée (SoilGrids 2.0 (ISRIC))")).toBeTruthy();
    expect(screen.queryByText("Origine de l'information")).toBeNull();
  });

  it("une valeur apportée part comme non vérifiée, en plus de la collecte AKAL", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    ouvrirComplement();
    fireEvent.change(screen.getByLabelText("Profondeur de terre cultivable"), { target: { value: "120" } });
    recalculer();
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledWith(PARCELLE.id, {
      observations: { profondeur_sol_cm: { valeur: 120, statut: "declare", unite: "cm" } },
      collecte_automatique: true,
    }));
  });

  it("les paramètres avancés transmettent origine, marge et source", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    ouvrirComplement();
    fireEvent.change(screen.getByLabelText("Acidité du sol (pH)"), { target: { value: "8,1" } });
    fireEvent.click(screen.getByLabelText("Paramètres avancés"));
    expect(screen.getAllByText(/^Seuils pour olivier/).length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("Origine de l'information"), { target: { value: "mesure" } });
    fireEvent.change(screen.getByLabelText(/Marge d'erreur/), { target: { value: "0,2" } });
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "Labo" } });
    recalculer();
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledWith(PARCELLE.id, {
      observations: { ph_eau: { valeur: 8.1, statut: "mesure", source: "Labo", incertitude: 0.2 } },
      collecte_automatique: true,
    }));
  });

  it("les données d'AKAL ne sont jamais renvoyées comme saisies de l'utilisateur", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    ouvrirComplement();
    recalculer();
    await waitFor(() => expect(suggererV2Action).toHaveBeenCalledWith(PARCELLE.id, {
      observations: {}, collecte_automatique: true,
    }));
  });

  it("une valeur impossible est signalée sur sa ligne, sans appel au serveur", async () => {
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    ouvrirComplement();
    fireEvent.change(screen.getByLabelText("Acidité du sol (pH)"), { target: { value: "20" } });
    recalculer();
    expect(await screen.findByText("Valeur impossible : doit être comprise entre 0 et 14.")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe("Une valeur est à corriger.");
    expect(suggererV2Action).not.toHaveBeenCalled();
  });

  it("l'erreur du serveur s'affiche sur la ligne concernée", async () => {
    suggererV2Action.mockResolvedValue({ ok: false, error: "valeur hors domaine", champ: "observations.pente_pct" });
    rendre({ analyseInitiale: analyseDe([EVAL_AUTO]) });
    ouvrirComplement();
    fireEvent.change(screen.getByLabelText("Pente du terrain"), { target: { value: "5" } });
    recalculer();
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getAllByText("valeur hors domaine")).toHaveLength(2); // bandeau + ligne
  });

  it("reprend les informations apportées lors d'une évaluation précédente", () => {
    rendre({ analyseInitiale: analyseDe([EVAL_SAISIE]) });
    ouvrirComplement();
    expect((screen.getByLabelText("Profondeur de terre cultivable") as HTMLInputElement).value).toBe("80");
    // L'accès à l'eau venait de l'annonce : il n'est pas recopié comme saisie.
    expect((within(screen.getByRole("radiogroup", { name: "Accès à l'eau d'irrigation" })).getByLabelText(/Garder la valeur d'AKAL/) as HTMLInputElement).checked).toBe(true);
  });
});
