// Éléments propres aux annonces de DÉMONSTRATION (source « synthetic_demo ») :
// tout y est inventé (vendeur, photos, position, mesures). Aucun contact
// possible ; le rapport AgriScore A–E illustre la lecture des résultats.

import Link from "next/link";
import { FileText } from "@/components/icons/Icons";

export function BandeauDemonstration({ slug, rapportDisponible }: { slug: string; rapportDisponible: boolean }) {
  return (
    <div
      role="note"
      data-testid="bandeau-demonstration"
      style={{
        display: "flex",
        alignItems: "center",
        gap: "12px",
        flexWrap: "wrap",
        padding: "12px 16px",
        marginBottom: "20px",
        borderRadius: "var(--radius-card)",
        border: "1px solid var(--color-terre)",
        backgroundColor: "var(--color-terre-fond)",
        color: "var(--color-terre-texte)",
        fontSize: "13.5px",
        lineHeight: 1.5,
      }}
    >
      <span aria-hidden style={{ display: "flex", flexShrink: 0 }}>
        <FileText size={18} />
      </span>
      <div style={{ flex: 1, minWidth: "220px" }}>
        <strong>Données fictives — parcelle de démonstration.</strong>{" "}
        Ce terrain n&apos;existe pas et n&apos;est pas à vendre : vendeur, photos, localisation et mesures sont
        inventés pour montrer le fonctionnement d&apos;AgriScore.
      </div>
      {rapportDisponible && (
        <Link
          href={`/parcelles/${slug}/rapport`}
          className="akal-focusable"
          style={{ fontWeight: 600, color: "var(--color-terre-texte)", whiteSpace: "nowrap" }}
        >
          Lire le rapport AgriScore →
        </Link>
      )}
    </div>
  );
}

export function EncartDemonstration() {
  return (
    <div
      data-testid="encart-demonstration"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "8px",
        padding: "14px",
        borderRadius: "var(--radius-sm)",
        border: "1px solid var(--color-terre)",
        backgroundColor: "var(--color-terre-fond)",
      }}
    >
      <div style={{ fontSize: "13px", fontWeight: 600, color: "var(--color-terre-texte)" }}>
        Annonce de démonstration
      </div>
      <p style={{ fontSize: "12.5px", color: "var(--color-secondaire)", margin: 0, lineHeight: 1.5 }}>
        Cette annonce est fictive : aucun vendeur ne peut être contacté, ni par la messagerie AKAL ni
        par WhatsApp.
      </p>
    </div>
  );
}
