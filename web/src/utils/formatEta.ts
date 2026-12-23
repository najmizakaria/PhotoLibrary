/** Calm, human-friendly formatting helpers for job ETA, elapsed time, and throughput. */

export function formatEtaRemaining(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  if (seconds < 1) return "Finishing...";
  if (seconds < 10) return "< 10s left";
  if (seconds < 60) return `~${Math.round(seconds)}s left`;

  const totalMinutes = Math.floor(seconds / 60);
  const remSec = Math.round(seconds % 60);
  if (totalMinutes < 10) {
    return remSec >= 10 ? `~${totalMinutes}m ${remSec}s left` : `~${totalMinutes}m left`;
  }
  if (totalMinutes < 60) {
    return `~${Math.round(seconds / 60)}m left`;
  }
  const hours = Math.floor(seconds / 3600);
  const mins = Math.round((seconds % 3600) / 60);
  if (mins === 60) {
    return `~${hours + 1}h left`;
  }
  return mins > 0 ? `~${hours}h ${mins}m left` : `~${hours}h left`;
}

export function formatElapsed(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  if (mins < 60) return `${mins}m ${secs}s`;
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  return `${hours}h ${remMins}m`;
}

export function formatThroughput(
  itemsPerSecond: number | null | undefined,
  unit = "items",
): string | null {
  if (
    itemsPerSecond === null ||
    itemsPerSecond === undefined ||
    !Number.isFinite(itemsPerSecond) ||
    itemsPerSecond <= 0
  ) {
    return null;
  }
  if (itemsPerSecond < 1) {
    return `${(itemsPerSecond * 60).toFixed(1)} ${unit}/min`;
  }
  if (itemsPerSecond < 10) {
    return `${itemsPerSecond.toFixed(1)} ${unit}/s`;
  }
  return `${Math.round(itemsPerSecond)} ${unit}/s`;
}

export function formatFinishClock(isoUtc: string | null | undefined): string | null {
  if (!isoUtc) return null;
  const target = new Date(isoUtc);
  if (Number.isNaN(target.getTime())) return null;
  const now = new Date();
  const sameDay =
    target.getFullYear() === now.getFullYear() &&
    target.getMonth() === now.getMonth() &&
    target.getDate() === now.getDate();
  const timeText = target.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });
  return sameDay ? timeText : `Tomorrow ${timeText}`;
}

export function formatProgressPercent(processed: number, total: number): string {
  if (total <= 0) return "0%";
  const raw = Math.min(100, Math.max(0, (processed / total) * 100));
  if (raw > 0 && raw < 10) return `${raw.toFixed(1)}%`;
  return `${Math.round(raw)}%`;
}

export function buildEtaSummaryLine(params: {
  state: string;
  stage?: string;
  elapsedSeconds?: number;
  etaSeconds?: number | null;
  itemsPerSecond?: number | null;
  estimatedFinishAt?: string | null;
  unit?: string;
  estimatable?: boolean;
}): string {
  const {
    state,
    elapsedSeconds,
    etaSeconds,
    itemsPerSecond,
    estimatedFinishAt,
    unit = "items",
    estimatable = true,
  } = params;

  const parts: string[] = [];
  const rateText = formatThroughput(itemsPerSecond, unit);
  const elapsedText = formatElapsed(elapsedSeconds);
  const etaText = formatEtaRemaining(etaSeconds);
  const finishText = formatFinishClock(estimatedFinishAt);

  if (rateText) parts.push(rateText);
  if (elapsedText && (elapsedSeconds ?? 0) >= 1) parts.push(`Elapsed ${elapsedText}`);

  if (state === "paused") {
    parts.push(etaText ? `Paused (${etaText} when resumed)` : "Paused");
  } else if (state === "paused_battery") {
    parts.push("Paused on battery (ETA frozen)");
  } else if (state === "downloading") {
    parts.push("Downloading model...");
  } else if (state === "running") {
    if (!estimatable) {
      // Stage is discovering / finalizing / clustering
    } else if (etaText) {
      parts.push(finishText ? `${etaText} (Est. finish ${finishText})` : etaText);
    } else {
      parts.push("Estimating time remaining...");
    }
  } else if (state === "completed" && elapsedText) {
    return `Completed in ${elapsedText}`;
  }

  return parts.join(" • ");
}
