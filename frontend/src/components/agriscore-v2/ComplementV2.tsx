"use client";

// Compléter ou corriger l'évaluation — parcours SECONDAIRE.
//
// AKAL collecte lui-même ce qu'il peut (cf. backend agriscore_v2/collecte.py).
// Ce formulaire sert à qui dispose d'une information plus solide (analyse de
// sol, relevé, visite) : tout est facultatif, rien n'est requis. Une valeur
// saisie ici remplace la valeur collectée pour CE facteur (le backend le note).
// Une valeur laissée vide n'est pas envoyée : AKAL garde sa propre donnée, ou
// le facteur reste inconnu — jamais une valeur par défaut.
//
// « Paramètres avancés » : origine (statut de preuve), marge d'erreur, source
// et seuils de la culture. Sans eux, une saisie part comme « non vérifiée »
// (statut « declare », le plus prudent).
import type {
  CritereCategorielDTO,
  CultureDTO,
  ObservationDTO,
  ParcelleV2DTO,
  Statut,
} from "@/lib/agriscore-v2-api";
import {
  AIDE_STATUT,
  AIDE_TEXTURE,
  COULEUR_CLASSE,
  FACTEURS,
  LIBELLE_STATUT,
  LIBELLE_TEXTURE,
  decrireSeuils,
  formaterValeur,
  type LigneSaisie,
  type Saisie,
} from "@/lib/agriscore-v2-presentation";
import s from "./agriscore-v2.module.css";

const LIBELLE_EAU = { irriguee: "irriguée", bour: "non irriguée (bour)", mixte: "mixte" } as const;
const LIBELLE_RELIEF = { plat: "plat", pentu: "pentu", vallonne: "vallonné" } as const;
export const LIGNE_INCONNUE: LigneSaisie = { valeur: "", statut: "inconnu", incertitude: "", source: "" };

export function estRenseignee(l: LigneSaisie | undefined): boolean {
  return !!l && !!l.valeur.trim() && l.statut !== "inconnu";
}

/** « Blé dur (bour) » → « Blé dur » pour les phrases. */
export function nomCourt(profil: CultureDTO): string {
  return profil.nom.replace(/\s*\(.*\)$/, "");
}

export function ComplementV2({
  cles,
  saisie,
  profil,
  parcelle,
  statuts,
  dejaConnu,
  avance,
  ouvert,
  erreurs,
  erreur,
  enCours,
  onOuvrir,
  onAvance,
  onChange,
  onEffacer,
  onSubmit,
}: {
  cles: string[];
  saisie: Saisie;
  profil: CultureDTO;
  parcelle: ParcelleV2DTO;
  statuts: Statut[];
  /** Ce que l'évaluation affichée sait déjà de chaque facteur (hors saisie de l'utilisateur). */
  dejaConnu: Record<string, ObservationDTO | undefined>;
  avance: boolean;
  ouvert: boolean;
  erreurs: Record<string, string>;
  erreur: string | null;
  enCours: boolean;
  onOuvrir: (ouvert: boolean) => void;
  onAvance: (avance: boolean) => void;
  onChange: (cle: string, patch: Partial<LigneSaisie>) => void;
  onEffacer: () => void;
  onSubmit: (e: React.FormEvent) => void;
}) {
  const nbRenseignes = cles.filter((c) => estRenseignee(saisie[c])).length;

  return (
    <details
      className={`${s.panneau} ${s.complement}`}
      open={ouvert}
      onToggle={(e) => onOuvrir((e.target as HTMLDetailsElement).open)}
    >
      <summary>
        <span>
          <span className={s.complementTitre}>
            Vous disposez d&apos;une analyse, d&apos;une mesure ou d&apos;une visite ?
            {nbRenseignes > 0 && <span className={s.facultatif}> · {nbRenseignes} information{nbRenseignes > 1 ? "s" : ""} apportée{nbRenseignes > 1 ? "s" : ""}</span>}
          </span>
          <span className={s.complementAide}>
            Facultatif. AKAL a déjà réuni ce qu&apos;il pouvait ; vous pouvez compléter ou corriger une information
            pour affiner le score.
          </span>
        </span>
      </summary>

      <form id="formulaire-v2" onSubmit={onSubmit} className={s.complementCorps} noValidate aria-label="Compléter l'évaluation">
        <div className={s.champs}>
          {cles.map((cle) => (
            <Champ
              key={cle}
              cle={cle}
              ligne={saisie[cle] ?? LIGNE_INCONNUE}
              profil={profil}
              parcelle={parcelle}
              statuts={statuts}
              connu={dejaConnu[cle]}
              avance={avance}
              erreur={erreurs[cle]}
              onChange={(patch) => onChange(cle, patch)}
            />
          ))}

          <div>
            <label className={s.interrupteur}>
              <input type="checkbox" checked={avance} onChange={(e) => onAvance(e.target.checked)} />
              Paramètres avancés
            </label>
            <p className={s.champDesc} style={{ marginTop: 4 }}>
              {avance
                ? "Pour chaque information : origine, marge d'erreur, source et seuils de la culture. Plus une information est fiable (mesurée, vérifiée), plus le résultat se resserre."
                : "Origine des données, marge d'erreur et seuils. Sans précision, une information saisie compte comme non vérifiée : le résultat reste prudent."}
            </p>
          </div>
        </div>

        <div className={s.action}>
          {erreur && <p role="alert" className={s.alerte}>{erreur}</p>}
          <button type="submit" className={`btn-primary ${s.boutonEvaluer}`} disabled={enCours}>
            {enCours ? "Analyse en cours…" : `Recalculer l'AgriScore · ${nomCourt(profil)}`}
          </button>
          <p className={s.compteur}>
            {nbRenseignes === 0
              ? "Sans information de votre part, seules les données réunies par AKAL sont utilisées."
              : "AKAL collecte à nouveau ses données, puis applique les vôtres à leur place."}
          </p>
          {nbRenseignes > 0 && (
            <button type="button" className={s.lienSecondaire} onClick={onEffacer}>Effacer mes informations</button>
          )}
        </div>
      </form>
    </details>
  );
}

// ── Un champ ──────────────────────────────────────────────────────────

function complement(cle: string, profil: CultureDTO, parcelle: ParcelleV2DTO): string | null {
  switch (cle) {
    case "irrigation_disponible":
      return parcelle.acces_eau === "irriguee" || parcelle.acces_eau === "bour"
        ? `Sur « Je ne sais pas », l'indication de l'annonce (${LIBELLE_EAU[parcelle.acces_eau]}) est utilisée.`
        : null;
    case "pente_pct":
      return parcelle.topographie ? `L'annonce décrit un relief ${LIBELLE_RELIEF[parcelle.topographie]}, sans chiffre.` : null;
    case "eau_volume_m3_ha_an":
      return typeof profil.besoin_irrigation_m3_ha_an === "number"
        ? `Besoin retenu pour ${nomCourt(profil).toLowerCase()} : ${profil.besoin_irrigation_m3_ha_an.toLocaleString("fr-FR")} m³/ha/an.`
        : null;
    case "ecw_irrigation_dsm":
      return `Seuil toléré par ${nomCourt(profil).toLowerCase()} : ${profil.ecw_max_dsm.toLocaleString("fr-FR")} dS/m.`;
    default:
      return null;
  }
}

function Champ({
  cle, ligne, profil, parcelle, statuts, connu, avance, erreur, onChange,
}: {
  cle: string;
  ligne: LigneSaisie;
  profil: CultureDTO;
  parcelle: ParcelleV2DTO;
  statuts: Statut[];
  connu?: ObservationDTO;
  avance: boolean;
  erreur?: string;
  onChange: (patch: Partial<LigneSaisie>) => void;
}) {
  const def = FACTEURS[cle] ?? {
    libelle: cle, technique: cle, unite: "", type: "nombre" as const, description: "", ouTrouver: "", groupe: "complementaire" as const,
  };
  const id = `v2-${cle}`;
  const renseigne = estRenseignee(ligne);
  const critere = profil.criteres[cle];
  const note = complement(cle, profil, parcelle);
  const idsAide = [`${id}-desc`, erreur ? `${id}-erreur` : null].filter(Boolean).join(" ");
  const connuTexte = connu && connu.statut !== "inconnu"
    ? `${formaterValeur(cle, connu.valeur)} — ${LIBELLE_STATUT[connu.statut].toLowerCase()}${connu.source ? ` (${connu.source === "annonces.Parcelle.acces_eau" ? "annonce" : connu.source})` : ""}`
    : null;

  let saisieEl: React.ReactNode;
  if (def.type === "nombre") {
    saisieEl = (
      <div className={s.saisieNombre}>
        <input
          id={id} className={`input ${erreur ? s.champInvalide : ""}`} type="text" inputMode="decimal" autoComplete="off"
          placeholder={connuTexte ? "Garder la valeur d'AKAL" : "Je ne sais pas"} value={ligne.valeur}
          onChange={(e) => onChange({ valeur: e.target.value })}
          aria-invalid={!!erreur} aria-describedby={idsAide}
        />
        {def.unite && <span className={s.unite} aria-hidden="true">{def.unite}</span>}
      </div>
    );
  } else {
    const options: [string, string, string | undefined][] = def.type === "booleen"
      ? [["oui", "Oui", undefined], ["non", "Non", undefined]]
      : Object.keys((critere as CritereCategorielDTO | undefined)?.classes ?? LIBELLE_TEXTURE)
        .map((k) => [k, LIBELLE_TEXTURE[k] ?? k, AIDE_TEXTURE[k]]);
    saisieEl = (
      <div className={s.choix} role="radiogroup" aria-labelledby={`${id}-label`} aria-describedby={idsAide} id={id} tabIndex={-1}>
        {options.map(([valeur, libelle, aide]) => (
          <label key={valeur} className={s.option}>
            <input type="radio" name={id} value={valeur} className="sr-only" checked={ligne.valeur === valeur} onChange={() => onChange({ valeur })} />
            {libelle}
            {aide && <small>{aide}</small>}
          </label>
        ))}
        <label className={`${s.option} ${s.optionInconnue}`}>
          <input type="radio" name={id} value="" className="sr-only" checked={!ligne.valeur} onChange={() => onChange({ valeur: "" })} />
          {connuTexte ? "Garder la valeur d'AKAL" : "Je ne sais pas"}
        </label>
      </div>
    );
  }

  return (
    <div className={s.champ}>
      <div className={s.champTete}>
        {def.type === "nombre"
          ? <label htmlFor={id} id={`${id}-label`} className={s.champLabel}>{def.libelle}</label>
          : <span id={`${id}-label`} className={s.champLabel}>{def.libelle}</span>}
        <span className={s.connuChamp}>{connuTexte ? <>Déjà connu : {connuTexte}</> : "Inconnu pour l'instant"}</span>
      </div>
      <p id={`${id}-desc`} className={s.champDesc}>
        {def.description}
        {note && <> {note}</>}
      </p>

      {saisieEl}

      {erreur && <span id={`${id}-erreur`} className={s.erreurChamp}>{erreur}</span>}

      {renseigne && !avance && (
        <span className={s.origine}>
          Votre information : {LIBELLE_STATUT[ligne.statut].toLowerCase()}
          {ligne.incertitude && ` · ± ${ligne.incertitude}${def.unite ? ` ${def.unite}` : ""}`}
          {ligne.source && ` · ${ligne.source}`}
        </span>
      )}

      {def.ouTrouver && (
        <details className={s.ouTrouver}>
          <summary>Où trouver cette information ?</summary>
          <p>{def.ouTrouver}</p>
        </details>
      )}

      {avance && (
        <div className={s.avance}>
          {renseigne ? (
            <>
              <label>
                Origine de l&apos;information
                <select className="input select-chevron" value={ligne.statut} onChange={(e) => onChange({ statut: e.target.value as Statut })}>
                  {statuts.filter((st) => st !== "inconnu").map((st) => (
                    <option key={st} value={st}>{LIBELLE_STATUT[st]}</option>
                  ))}
                </select>
              </label>
              {def.type === "nombre" && (
                <label>
                  Marge d&apos;erreur (±{def.unite ? ` ${def.unite}` : ""})
                  <input className="input" type="text" inputMode="decimal" placeholder="Aucune" value={ligne.incertitude} onChange={(e) => onChange({ incertitude: e.target.value })} />
                </label>
              )}
              <label className={s.avanceLarge}>
                Source
                <input className="input" type="text" placeholder="Laboratoire, relevé GPS… (facultatif)" value={ligne.source} onChange={(e) => onChange({ source: e.target.value })} />
              </label>
              <span className={`${s.facultatif} ${s.avanceLarge}`}>{AIDE_STATUT[ligne.statut]} Nom technique : {def.technique}.</span>
            </>
          ) : (
            <span className={`${s.facultatif} ${s.avanceLarge}`}>Renseignez une valeur pour préciser son origine. Nom technique : {def.technique}.</span>
          )}
          {critere && (
            <span className={s.seuils}>
              Seuils pour {nomCourt(profil).toLowerCase()} :
              {decrireSeuils(critere).map((seuil) => (
                <span key={seuil.classe} className={s.seuil} style={{ borderColor: COULEUR_CLASSE[seuil.classe].fond }}>
                  <strong style={{ color: COULEUR_CLASSE[seuil.classe].fond }}>{seuil.classe}</strong> {seuil.texte}
                </span>
              ))}
              {!critere.valide && <span>(hypothèses non validées)</span>}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
