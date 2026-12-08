// Éléments propres aux annonces de DÉMONSTRATION (source « synthetic_demo ») :
// tout y est inventé (vendeur, photos, position, mesures). Aucun contact
// possible ; le rapport AgriScore A–E illustre la lecture des résultats.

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
