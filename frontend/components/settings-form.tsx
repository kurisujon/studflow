"use client";

import { useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { invalidateAppCache } from "@/app/actions/cache";
import { ThemeSettings } from "@/components/theme/ThemeSettings";
import { API_BASE_URL, buildAPIError } from "@/lib/api";
import type { SchedulerAlgorithm, UserPreferences } from "@/lib/types";

export function SettingsForm({ preferences }: { preferences: UserPreferences }) {
  const { getToken } = useAuth();
  const [dailyGoal, setDailyGoal] = useState(preferences.daily_review_goal);
  const [sm2, setSm2] = useState(preferences.sm2_aggressiveness);
  const [fsrsAvailable, setFsrsAvailable] = useState(Boolean(preferences.fsrs_available));
  const [schedulerAlgorithm, setSchedulerAlgorithm] = useState<SchedulerAlgorithm>(
    preferences.scheduler_algorithm ?? "sm2",
  );
  const [desiredRetention, setDesiredRetention] = useState(
    preferences.desired_retention ?? 0.9,
  );
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  const handleSave = async () => {
    setSaving(true);
    setMessage("");
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable. Please sign in again.");

      const payload: {
        daily_review_goal: number;
        sm2_aggressiveness: number;
        scheduler_algorithm?: SchedulerAlgorithm;
        desired_retention?: number;
      } = {
        daily_review_goal: dailyGoal,
        sm2_aggressiveness: sm2,
      };
      if (fsrsAvailable) {
        payload.scheduler_algorithm = schedulerAlgorithm;
        payload.desired_retention = Number(desiredRetention.toFixed(2));
      }

      const res = await fetch(`${API_BASE_URL}/api/user/preferences`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify(payload),
      });
      if (res.status === 409) {
        setFsrsAvailable(false);
        setSchedulerAlgorithm("sm2");
        setMessage("FSRS-6 adaptive scheduling is not currently enabled. Reverted to SM-2.");
        setSaving(false);
        return;
      }
      if (!res.ok) throw await buildAPIError(res, "Failed to save preferences");
      const updated = (await res.json()) as Partial<UserPreferences>;
      if (typeof updated.fsrs_available === "boolean") {
        setFsrsAvailable(updated.fsrs_available);
      }
      if (updated.scheduler_algorithm === "sm2" || updated.scheduler_algorithm === "fsrs") {
        setSchedulerAlgorithm(updated.scheduler_algorithm);
      }
      if (typeof updated.desired_retention === "number" && Number.isFinite(updated.desired_retention)) {
        setDesiredRetention(updated.desired_retention);
      }
      setMessage("Preferences saved.");
      await invalidateAppCache().catch(() => undefined);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Preferences could not be saved.");
    }
    setSaving(false);
  };

  const retentionPercent = Math.round(desiredRetention * 100);

  return (
    <div className="grid max-w-4xl gap-6 lg:grid-cols-2">
      <div className="rounded-xl border border-[var(--theme-border)] bg-[var(--card)] p-5 sm:p-6 lg:col-span-2">
        <div className="flex items-center justify-between gap-4">
          <div><h3 className="text-base font-bold text-[var(--foreground)]">Appearance</h3><p className="mt-1 text-sm text-[var(--muted-foreground)]">Choose light or dark mode and an interface accent.</p></div>
          <ThemeSettings />
        </div>
      </div>
      <div className="rounded-xl border border-[var(--theme-border)] bg-[var(--card)] p-5 sm:p-6">
        <h3 id="daily-goal-label" className="text-base font-bold text-[var(--foreground)]">Daily Review Goal</h3>
        <p id="daily-goal-description" className="mt-1 text-sm text-[var(--muted-foreground)]">
          Set your daily target for flashcard reviews. Used to cap the optional Daily goal queue on the Daily Review page.
        </p>
        <div className="mt-5 flex items-center gap-4">
          <input
            type="range"
            aria-labelledby="daily-goal-label"
            aria-describedby="daily-goal-description"
            aria-valuetext={`${dailyGoal} cards per day`}
            min="5"
            max="100"
            step="5"
            value={dailyGoal}
            onChange={(e) => setDailyGoal(Number(e.target.value))}
            className="h-2 flex-1 cursor-pointer appearance-none rounded-lg bg-[var(--theme-border)] accent-[var(--theme-primary)]"
          />
          <span className="w-12 text-right text-xl font-bold text-[var(--foreground)]">{dailyGoal}</span>
        </div>
      </div>

      <div className="rounded-xl border border-[var(--theme-border)] bg-[var(--card)] p-5 sm:p-6">
        <h3 id="sm2-label" className="text-base font-bold text-[var(--foreground)]">SM-2 Aggressiveness</h3>
        <p id="sm2-description" className="mt-1 text-sm text-[var(--muted-foreground)]">
          Save your preferred review aggressiveness. The current scheduler does not yet apply this preference to card intervals.
        </p>
        <div className="mt-5 flex items-center gap-4">
          <input
            type="range"
            aria-labelledby="sm2-label"
            aria-describedby="sm2-description"
            aria-valuetext={sm2.toFixed(1)}
            min="1.5"
            max="3.5"
            step="0.1"
            value={sm2}
            onChange={(e) => setSm2(Number(e.target.value))}
            className="h-2 flex-1 cursor-pointer appearance-none rounded-lg bg-[var(--theme-border)] accent-[var(--theme-primary)]"
          />
          <span className="w-12 text-right text-xl font-bold text-[var(--foreground)]">{sm2.toFixed(1)}</span>
        </div>
      </div>

      {fsrsAvailable ? (
        <div className="rounded-xl border border-[var(--theme-border)] bg-[var(--card)] p-5 sm:p-6 lg:col-span-2">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h3 id="scheduler-label" className="text-base font-bold text-[var(--foreground)]">
                Spaced Repetition Scheduler
              </h3>
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                Choose between classic SM-2 intervals or adaptive FSRS-6 memory modeling with configurable target retention.
              </p>
            </div>
            <div
              role="group"
              aria-label="Spaced repetition scheduler"
              className="inline-flex rounded-xl border border-[var(--theme-border)] bg-[var(--muted)]/50 p-1"
            >
              <button
                type="button"
                aria-pressed={schedulerAlgorithm === "sm2"}
                onClick={() => setSchedulerAlgorithm("sm2")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                  schedulerAlgorithm === "sm2"
                    ? "bg-[var(--card)] text-[var(--foreground)] shadow-sm"
                    : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                }`}
              >
                SM-2 (Classic)
              </button>
              <button
                type="button"
                aria-pressed={schedulerAlgorithm === "fsrs"}
                onClick={() => setSchedulerAlgorithm("fsrs")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                  schedulerAlgorithm === "fsrs"
                    ? "bg-indigo-600 text-white shadow-sm dark:bg-indigo-500"
                    : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                }`}
              >
                FSRS-6 (Adaptive)
              </button>
            </div>
          </div>

          <div className="mt-5 border-t border-[var(--theme-border)] pt-4">
            <div className="flex items-center justify-between gap-2">
              <label
                id="retention-label"
                htmlFor="desired-retention-slider"
                className="text-sm font-semibold text-[var(--foreground)]"
              >
                Desired Retention
              </label>
              <span className="text-sm font-bold text-indigo-700 dark:text-indigo-300">
                {retentionPercent}%
              </span>
            </div>
            <p id="retention-description" className="mt-1 text-xs text-[var(--muted-foreground)]">
              {schedulerAlgorithm === "fsrs"
                ? "Higher retention schedules cards sooner to strengthen recall; lower retention stretches intervals further."
                : "Select FSRS-6 (Adaptive) above to apply your desired recall retention target."}
            </p>
            <div className="mt-3 flex items-center gap-4">
              <input
                id="desired-retention-slider"
                type="range"
                aria-labelledby="retention-label"
                aria-describedby="retention-description"
                aria-valuetext={`${retentionPercent}% target retention`}
                min="0.70"
                max="0.97"
                step="0.01"
                disabled={schedulerAlgorithm !== "fsrs"}
                value={desiredRetention}
                onChange={(e) => setDesiredRetention(Number(e.target.value))}
                className="h-2 flex-1 cursor-pointer appearance-none rounded-lg bg-[var(--theme-border)] accent-indigo-600 disabled:cursor-not-allowed disabled:opacity-45"
              />
              <span className="w-12 text-right text-sm font-semibold text-[var(--muted-foreground)]">
                {desiredRetention.toFixed(2)}
              </span>
            </div>
          </div>
        </div>
      ) : null}

      <div className="flex items-center gap-4 lg:col-span-2">
        <button
          type="button"
          onClick={handleSave}
          disabled={saving}
          className="inline-flex min-h-11 items-center justify-center rounded-xl bg-[var(--theme-primary)] px-6 text-sm font-semibold text-[var(--theme-on-primary)] transition hover:bg-[var(--theme-primary-hover)] disabled:pointer-events-none disabled:opacity-70"
        >
          {saving ? "Saving..." : "Save Preferences"}
        </button>
        {message && (
          <span role="status" aria-live="polite" className={`text-sm font-medium ${message === "Preferences saved." ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}`}>
            {message}
          </span>
        )}
      </div>
    </div>
  );
}
