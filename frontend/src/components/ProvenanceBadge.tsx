interface ProvenanceBadgeProps {
  variant: "evaluator" | "simulation";
}

export function ProvenanceBadge({ variant }: ProvenanceBadgeProps) {
  if (variant === "evaluator") {
    return (
      <span className="badge badge-evaluator" data-testid="provenance-badge">
        EVALUATOR RESULT
      </span>
    );
  }
  return (
    <span className="badge badge-simulation" data-testid="provenance-badge">
      LOCAL SIMULATION · REPLAY
    </span>
  );
}
