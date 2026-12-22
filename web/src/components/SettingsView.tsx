import { Moon, Scale, Zap } from "lucide-react";
import type { ResourceProfile, SafeDeleteMode, UserSettings } from "../api/types";

interface SettingsViewProps {
  settings: UserSettings;
  busy: boolean;
  feedback: { kind: "success" | "error"; text: string } | null;
  onUpdate: (patch: Partial<UserSettings>) => Promise<void>;
}

const PROFILES: Array<{
  id: ResourceProfile;
  label: string;
  icon: typeof Moon;
}> = [
  { id: "quiet", label: "Quiet", icon: Moon },
  { id: "balanced", label: "Balanced", icon: Scale },
  { id: "turbo", label: "Turbo", icon: Zap },
];

export function SettingsView({
  settings,
  busy,
  feedback,
  onUpdate,
}: SettingsViewProps) {
  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Engine Settings</h1>
          <p className="page-subtitle">
            Control local background indexing speed, battery protection, privacy, and safe deletion.
          </p>
        </div>
      </header>

      <section className="card">
        <h2 className="card-title">Background Compute Profile</h2>
        <p className="card-subtitle">
          Current worker thread cap: <strong>{settings.max_worker_threads} thread(s)</strong>
        </p>

        <div className="segmented" role="group" aria-label="Background compute profile">
          {PROFILES.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              aria-pressed={settings.resource_profile === id}
              disabled={busy}
              onClick={() => onUpdate({ resource_profile: id })}
            >
              <Icon size={15} aria-hidden="true" />
              {label}
            </button>
          ))}
        </div>

        <div style={{ marginTop: 22 }}>
          <div className="setting-row">
            <div>
              <div className="setting-title">Pause Background AI on Battery</div>
              <div className="setting-desc">
                Suspends heavy embedding and face clustering tasks automatically when unplugged.
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={settings.pause_on_battery}
              aria-label="Pause Background AI on Battery"
              className="toggle"
              disabled={busy}
              onClick={() => onUpdate({ pause_on_battery: !settings.pause_on_battery })}
            >
              <span className="toggle-thumb" />
            </button>
          </div>

          <div className="setting-row">
            <div>
              <div className="setting-title">Local Face Recognition (Biometrics)</div>
              <div className="setting-desc">
                All face embeddings remain strictly local and encrypted on your PC.
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={settings.biometrics_enabled}
              aria-label="Local Face Recognition"
              className="toggle"
              disabled={busy}
              onClick={() => onUpdate({ biometrics_enabled: !settings.biometrics_enabled })}
            >
              <span className="toggle-thumb" />
            </button>
          </div>

          <div className="setting-row">
            <div>
              <label htmlFor="safe-delete-mode" className="setting-title">
                Safe Original Deletion Mode
              </label>
              <div className="setting-desc">
                Explicit original deletes never permanently erase files immediately.
              </div>
            </div>
            <div style={{ width: 220, flexShrink: 0 }}>
              <select
                id="safe-delete-mode"
                className="select"
                value={settings.safe_delete_mode}
                disabled={busy}
                onChange={(e) =>
                  onUpdate({ safe_delete_mode: e.target.value as SafeDeleteMode })
                }
              >
                <option value="recycle_bin">Windows Recycle Bin</option>
                <option value="quarantine">30-Day App Quarantine</option>
              </select>
            </div>
          </div>
        </div>
      </section>

      {feedback && (
        <div
          className={`banner ${feedback.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </div>
      )}
    </div>
  );
}
