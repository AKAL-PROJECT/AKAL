"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import type { Parcelle } from "@/types/parcelle";
import { ChevronLeft, FileText, MessageSquare } from "@/components/icons/Icons";
import { STATUT_FONCIER_LABEL } from "./BadgeStatut";
import ScoreGauge from "./passeport/ScoreGauge";
import LigneMeta from "./passeport/LigneMeta";
import OngletsPasseport from "./passeport/OngletsPasseport";
import {
  getPasseport,
  type DimensionKey,
  type Passeport,
  type PasseportIndisponibleError,
  type RaisonIndisponible,
} from "@/lib/passeport-api";
import {
  aRetenir,
  bandeScore,
  couleurTon,
  scoreFiable,
  synthese,
  verdict,
} from "@/lib/passeport-presentation";

const formatDate = new Intl.DateTimeFormat("fr-MA", {
  day: "numeric",
  month: "long",
  year: "numeric",
});

// Carte "zone approximative" — même composant que la fiche (cercle ~500 m
// autour du point). Le passeport n'a accès à rien de plus précis que la fiche
// publique (contour réel réservé au propriétaire, cf. types/parcelle.ts).
const CarteZone = dynamic(() => import("./CarteLeafletFiche"), {
  ssr: false,
  loading: () => (
    <div
      style={{
        height: "100%",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        backgroundColor: "var(--color-menthe)",
        color: "var(--color-foret)",
        fontSize: "13px",
      }}
    >
      Chargement de la carte…
    </div>
  ),
});

type EtatPasseport =
  | { statut: "chargement" }
  | { statut: "ok"; passeport: Passeport }
  | { statut: "indisponible"; raison: RaisonIndisponible };

// ──────────────────────────────────────────────────────────────────────────

export default function PasseportAgronomiqueScreen({ parcelle }: { parcelle: Parcelle }) {
  const parcelleId = parcelle.parcelle.id;
  const [etat, setEtat] = useState<EtatPasseport>({ statut: "chargement" });
  const [tentative, setTentative] = useState(0);
  const [ongletActif, setOngletActif] = useState<"apercu" | DimensionKey>("apercu");

  // Le fetch est lancé une fois au montage (et re-lancé sur "Réessayer" via
  // `tentative`). setEtat n'est appelé que dans les callbacks async, jamais
  // dans le corps de l'effet.
  useEffect(() => {
    let annule = false;
    getPasseport(parcelleId)
      .then((passeport) => {
        if (!annule) setEtat({ statut: "ok", passeport });
      })
      .catch((err: PasseportIndisponibleError) => {
        if (!annule) setEtat({ statut: "indisponible", raison: err?.raison ?? "erreur" });
      });
    return () => {
      annule = true;
    };
  }, [parcelleId, tentative]);

  const reessayer = () => {
    setEtat({ statut: "chargement" });
    setTentative((n) => n + 1);
  };

  const p = parcelle.parcelle;
  const reference = p.id.slice(0, 8).toUpperCase();
  const statutFoncier = p.statutFoncier ? STATUT_FONCIER_LABEL[p.statutFoncier].label : null;

  return (
    <div style={{ maxWidth: "980px", margin: "0 auto", padding: "24px 20px 64px" }}>
      {/* Fil d'Ariane + retour — masqués à l'impression */}
      <div className="akal-print-masquer">
        <nav
          aria-label="Fil d'Ariane"
          style={{
            display: "flex",
            alignItems: "center",
            gap: "6px",
            fontSize: "13px",
            color: "var(--color-tertiaire)",
            marginBottom: "16px",
            flexWrap: "wrap",
          }}
        >
          <Link href="/" style={{ color: "var(--color-tertiaire)", textDecoration: "none" }}>
            Accueil
          </Link>
          <span>/</span>
          <Link
            href={`/parcelles/${parcelle.slug}`}
            style={{ color: "var(--color-tertiaire)", textDecoration: "none" }}
          >
            {parcelle.titre}
          </Link>
          <span>/</span>
          <span style={{ color: "var(--color-texte)" }}>Passeport Agronomique</span>
        </nav>
        <Link
          href={`/parcelles/${parcelle.slug}`}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "6px",
            fontSize: "14px",
            color: "var(--color-foret)",
            textDecoration: "none",
            marginBottom: "16px",
          }}
        >
          <ChevronLeft size={16} />
          Retour à la fiche
        </Link>
      </div>

      {/* En-tête */}
      <header
        style={{
          display: "flex",
          alignItems: "flex-start",
          justifyContent: "space-between",
          gap: "16px",
          flexWrap: "wrap",
          marginBottom: "8px",
        }}
      >
        <div>
          <div
            style={{
              fontSize: "12px",
              fontWeight: 600,
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              color: "var(--color-foret)",
            }}
          >
            Passeport Agronomique
          </div>
          <h1 style={{ fontSize: "24px", fontWeight: 500, margin: "6px 0 0" }}>{parcelle.titre}</h1>
          <p style={{ fontSize: "13px", color: "var(--color-tertiaire)", margin: "6px 0 0" }}>
            {[p.commune, p.regionNom, statutFoncier].filter(Boolean).join(" · ")}
            {" · "}
            {p.latitude.toFixed(4)}, {p.longitude.toFixed(4)}
          </p>
        </div>
        <div className="akal-print-masquer" style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <Link
            href={`/parcelles/${parcelle.slug}`}
            className="btn-secondary akal-focusable"
            style={{ display: "flex", alignItems: "center", gap: "8px", whiteSpace: "nowrap", textDecoration: "none" }}
          >
            <MessageSquare size={15} />
            Contacter le vendeur
          </Link>
          <button
            type="button"
            onClick={() => window.print()}
            className="btn-secondary akal-focusable"
            style={{ display: "flex", alignItems: "center", gap: "8px", whiteSpace: "nowrap" }}
          >
            <FileText size={15} />
            Télécharger en PDF
          </button>
        </div>
      </header>

      <BadgeMode etat={etat} />

      {/* Bloc dynamique : score + dimensions + cultures */}
      <section style={{ margin: "20px 0 28px" }}>
        {etat.statut === "chargement" && <SkeletonPasseport />}
        {etat.statut === "indisponible" && <EtatIndisponible raison={etat.raison} onReessayer={reessayer} />}
        {etat.statut === "ok" && (
          <>
            {etat.passeport.avertissement && <Bandeau texte={etat.passeport.avertissement} />}
            <CarteSynthese passeport={etat.passeport} parcelle={parcelle} reference={reference} />
            <OngletsPasseport
              passeport={etat.passeport}
              actif={ongletActif}
              onChange={setOngletActif}
            />
            <ARetenir passeport={etat.passeport} />
          </>
        )}
      </section>

      {/* Identification (données réelles uniquement) */}
      <section style={{ marginBottom: "28px" }}>
        <h2 className="fiche-section-titre">Identification de la parcelle</h2>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "16px" }}>
          <div className="card" style={{ padding: "16px 18px", display: "flex", flexDirection: "column", gap: "8px", breakInside: "avoid" }}>
            <LigneMeta label="Référence" valeur={reference} />
            <LigneMeta label="Région" valeur={p.regionNom} />
            <LigneMeta label="Province" valeur={p.province ?? "Non renseignée"} />
            <LigneMeta label="Commune" valeur={p.commune ?? "Non renseignée"} />
            <LigneMeta label="Superficie" valeur={`${p.surface} ha`} />
            <LigneMeta label="Statut foncier" valeur={statutFoncier ?? "Non renseigné"} />
          </div>
          <div
            style={{ height: "240px", borderRadius: "var(--radius-card)", overflow: "hidden", boxShadow: "var(--shadow-card)" }}
            className="akal-print-masquer"
          >
            <CarteZone parcelle={parcelle} />
          </div>
        </div>
        <p style={{ fontSize: "12px", color: "var(--color-tertiaire)", marginTop: "10px", lineHeight: 1.6 }}>
          L&apos;analyse porte sur une zone tampon autour du point de localisation (résolution propre à
          chaque source, indiquée dans son onglet), pas sur le contour exact de la parcelle — le contour
          réel reste réservé au propriétaire. Pour une annonce à localisation masquée, le point est
          approché au secteur, jamais au parcellaire.
        </p>
      </section>

      {/* Limites et méthodologie */}
      <section style={{ marginBottom: "24px" }}>
        <h2 className="fiche-section-titre">Limites et méthodologie</h2>
        <div className="card" style={{ padding: "18px", breakInside: "avoid" }}>
          <ul style={{ margin: 0, paddingLeft: "18px", fontSize: "13px", color: "var(--color-secondaire)", lineHeight: 1.8 }}>
            <li>
              Cinq dimensions collectées auprès de sources ouvertes et gratuites (iSDAsoil / SoilGrids,
              CHIRPS, Sentinel-2, Copernicus DEM, OpenStreetMap), agrégées en un potentiel pondéré sur 100.
            </li>
            <li>
              Chaque dimension porte sa source, sa résolution et une confiance : une dimension indisponible
              sort du calcul : le score porte alors sur les autres et une fourchette (plancher – plafond)
              indique jusqu&apos;où la dimension manquante pourrait le faire varier.
            </li>
            <li>Un point GPS avec zone tampon ne représente pas toute la surface d&apos;une parcelle irrégulière.</li>
            <li>
              Ces données ne remplacent pas une analyse de terrain ou de laboratoire lorsqu&apos;elle est
              nécessaire (ex. avant un investissement important).
            </li>
          </ul>
        </div>
      </section>

      {etat.statut === "ok" && (
        <p style={{ fontSize: "11px", color: "var(--color-tertiaire)", textAlign: "center" }}>
          Passeport généré le {formatDate.format(new Date(etat.passeport.genereLe))} — AKAL.
        </p>
      )}
    </div>
  );
}

// ── Badge « mode » ────────────────────────────────────────────────────────

function BadgeMode({ etat }: { etat: EtatPasseport }) {
  if (etat.statut !== "ok" || etat.passeport.mode === "reel") return null;
  return (
    <span
      style={{
        display: "inline-block",
        marginTop: "12px",
        fontSize: "11px",
        fontWeight: 600,
        letterSpacing: "0.04em",
        textTransform: "uppercase",
        padding: "3px 10px",
        borderRadius: "var(--radius-full)",
        backgroundColor: "var(--color-terre-fond)",
        color: "var(--color-terre-texte)",
      }}
    >
      {etat.passeport.mode === "simule" ? "Données simulées" : "Données partiellement simulées"}
    </span>
  );
}

// ── Bandeau d'avertissement ──────────────────────────────────────────────

function Bandeau({ texte }: { texte: string }) {
  return (
    <div
      role="status"
      style={{
        padding: "12px 16px",
        marginBottom: "16px",
        borderRadius: "var(--radius-md)",
        backgroundColor: "var(--color-terre-fond)",
        color: "var(--color-terre-texte)",
        fontSize: "13px",
        lineHeight: 1.5,
      }}
    >
      {texte}
    </div>
  );
}

// ── Skeleton ─────────────────────────────────────────────────────────────

function SkeletonPasseport() {
  const bloc = (h: number, w: string = "100%"): React.CSSProperties => ({
    height: h,
    width: w,
    borderRadius: "var(--radius-md)",
    backgroundColor: "var(--color-menthe)",
    animation: "pulse 1.4s ease-in-out infinite",
  });
  return (
    <div className="card" style={{ padding: "20px", display: "flex", flexDirection: "column", gap: "16px" }} aria-busy="true" aria-label="Analyse en cours">
      <div style={{ display: "flex", gap: "20px", alignItems: "center", flexWrap: "wrap" }}>
        <div style={{ ...bloc(120, "120px"), borderRadius: "50%" }} />
        <div style={{ flex: 1, minWidth: "220px", display: "flex", flexDirection: "column", gap: "10px" }}>
          <div style={bloc(18, "60%")} />
          <div style={bloc(14, "90%")} />
          <div style={bloc(14, "75%")} />
        </div>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
        {[0, 1, 2, 3, 4].map((i) => (
          <div key={i} style={bloc(10)} />
        ))}
      </div>
      <style>{`@keyframes pulse { 0%,100% { opacity: 1 } 50% { opacity: 0.45 } }`}</style>
    </div>
  );
}

// ── États d'erreur ───────────────────────────────────────────────────────

function EtatIndisponible({ raison, onReessayer }: { raison: RaisonIndisponible; onReessayer: () => void }) {
  const messages: Record<RaisonIndisponible, string> = {
    non_geolocalisee:
      "Cette parcelle n'est pas encore géolocalisée précisément — le passeport sera disponible une fois sa position confirmée.",
    introuvable: "Passeport introuvable pour cette parcelle.",
    en_cours:
      "L'analyse de cette parcelle est déjà en cours — relancez-la dans quelques instants.",
    limite:
      "Vous avez demandé beaucoup d'analyses en peu de temps — réessayez dans quelques minutes.",
    erreur: "L'analyse est momentanément indisponible.",
  };
  const peutReessayer = raison === "erreur" || raison === "en_cours";
  return (
    <div
      className="card"
      style={{ padding: "28px 20px", textAlign: "center", display: "flex", flexDirection: "column", alignItems: "center", gap: "12px" }}
    >
      <p style={{ fontSize: "14px", color: "var(--color-secondaire)", maxWidth: "440px", lineHeight: 1.6, margin: 0 }}>
        {messages[raison]}
      </p>
      {peutReessayer && (
        <button type="button" onClick={onReessayer} className="btn-secondary akal-focusable">
          Réessayer
        </button>
      )}
    </div>
  );
}

// ── Carte synthèse ───────────────────────────────────────────────────────

const CHIP_STATUT: Record<string, { bg: string; fg: string }> = {
  compatible: { bg: "var(--color-menthe)", fg: "var(--color-foret)" },
  sous_condition: { bg: "var(--color-fond-input)", fg: "var(--color-secondaire)" },
  deconseille: { bg: "var(--color-terre-fond)", fg: "var(--color-terre-texte)" },
};

function CarteSynthese({
  passeport,
  parcelle,
  reference,
}: {
  passeport: Passeport;
  parcelle: Parcelle;
  reference: string;
}) {
  const { fiabiliteGlobale } = passeport;
  // Score masqué sous le seuil de fiabilité (cf. scoreFiable).
  const scoreGlobal = scoreFiable(passeport);
  const peuFiable = passeport.scoreGlobal !== null && scoreGlobal === null;
  const couleurVerdict = couleurTon(bandeScore(scoreGlobal).ton);

  return (
    <div
      className="card"
      style={{
        padding: "22px",
        marginBottom: "18px",
        display: "grid",
        gridTemplateColumns: "auto 1fr",
        gap: "24px",
        alignItems: "start",
        breakInside: "avoid",
      }}
    >
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: "8px" }}>
        <ScoreGauge score={scoreGlobal} />
        <span style={{ fontSize: "12px", color: "var(--color-tertiaire)" }}>Fiabilité {Math.round(fiabiliteGlobale)} %</span>
        {peuFiable && (
          <span style={{ fontSize: "12px", color: "var(--color-tertiaire)", maxWidth: 140, textAlign: "center" }}>
            Score masqué : trop peu de données disponibles
          </span>
        )}
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: "10px", minWidth: 0 }}>
        <h2 style={{ fontSize: "18px", fontWeight: 600, margin: 0, color: couleurVerdict }}>
          {verdict(scoreGlobal, parcelle.parcelle.accesEau)}
        </h2>
        <p style={{ fontSize: "13px", color: "var(--color-secondaire)", margin: 0, lineHeight: 1.6 }}>
          {synthese(passeport)}
        </p>

        {passeport.culturesSuggerees.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: "6px", marginTop: "2px" }}>
            {passeport.culturesSuggerees.map((c) => {
              const couleur = CHIP_STATUT[c.statut] ?? CHIP_STATUT.sous_condition;
              return (
                <span
                  key={c.culture}
                  title={c.raison || undefined}
                  style={{
                    fontSize: "12px",
                    padding: "3px 10px",
                    borderRadius: "var(--radius-full)",
                    backgroundColor: couleur.bg,
                    color: couleur.fg,
                    textDecoration: c.statut === "deconseille" ? "line-through" : "none",
                  }}
                >
                  {libelleCulture(c.culture)}
                  {c.statut === "sous_condition" ? " — sous condition" : ""}
                </span>
              );
            })}
          </div>
        )}

        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "4px 20px",
            marginTop: "6px",
            paddingTop: "10px",
            borderTop: "1px solid var(--color-bordure)",
            fontSize: "12px",
            color: "var(--color-tertiaire)",
          }}
        >
          <span>Superficie {parcelle.parcelle.surface} ha</span>
          <span>Référence {reference}</span>
          <span>Généré le {formatDate.format(new Date(passeport.genereLe))}</span>
        </div>
      </div>
    </div>
  );
}

// ── « À retenir » ────────────────────────────────────────────────────────

function ARetenir({ passeport }: { passeport: Passeport }) {
  const puces = aRetenir(passeport);
  return (
    <div
      className="card"
      style={{
        padding: "18px",
        borderLeft: "3px solid var(--color-foret)",
        backgroundColor: "var(--color-rosee, var(--color-fond))",
        breakInside: "avoid",
      }}
    >
      <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-nuit)", marginBottom: "8px" }}>
        À retenir avant d&apos;acheter
      </div>
      <ul style={{ margin: 0, paddingLeft: "18px", fontSize: "13px", color: "var(--color-secondaire)", lineHeight: 1.7 }}>
        {puces.map((puce, i) => (
          <li key={i}>{puce}</li>
        ))}
      </ul>
    </div>
  );
}

const CULTURES_LISIBLES: Record<string, string> = {
  olivier: "Olivier",
  amandier: "Amandier",
  cereales_pluviales: "Céréales pluviales",
  maraichage_intensif: "Maraîchage intensif",
};

function libelleCulture(cle: string): string {
  return CULTURES_LISIBLES[cle] ?? cle.replace(/_/g, " ");
}
