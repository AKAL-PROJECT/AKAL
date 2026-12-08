// Rappel permanent : seuils non validés, usage interne. Jamais masquable.
export function BandeauExperimental({ messages }: { messages?: string[] }) {
  const textes = messages?.length
    ? messages
    : ["Outil expérimental : les seuils agronomiques sont des hypothèses de travail non validées par un agronome. Usage interne uniquement."];
  return (
    <div
      role="note"
      style={{
        padding: "10px 14px", borderRadius: "var(--radius-sm)", fontSize: 13, lineHeight: 1.5,
        backgroundColor: "var(--color-terre-fond)", color: "var(--color-terre-texte)",
        display: "flex", flexDirection: "column", gap: 4,
      }}
    >
      {textes.map((t) => <span key={t}>⚠ {t}</span>)}
    </div>
  );
}
