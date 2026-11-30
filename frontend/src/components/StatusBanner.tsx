interface StatusBannerProps {
  tone: "info" | "error" | "warning";
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}

export function StatusBanner({ tone, message, onRetry, retryLabel = "Retry" }: StatusBannerProps) {
  return (
    <div className={`status-banner ${tone}`} role={tone === "error" ? "alert" : "status"}>
      <span>{message}</span>
      {onRetry ? (
        <button type="button" className="btn" onClick={onRetry}>
          {retryLabel}
        </button>
      ) : null}
    </div>
  );
}
