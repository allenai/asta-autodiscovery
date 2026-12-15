// Run pricing, mirrored from `credits_for_experiments` in
// packages/autodiscovery_jobs/src/autodiscovery_jobs/credits/asta.py.
// The API enforces it; the UI only uses it to preview a run's cost and cap the form.
// Keep the two in step.

/** Credits one run of `nExperiments` costs: integer half-up per run. */
export function creditsForExperiments(nExperiments: number, experimentsPerCredit: number): number {
    if (nExperiments <= 0) {
        return 0;
    }
    const half = Math.floor(experimentsPerCredit / 2);
    return Math.floor((nExperiments + half) / experimentsPerCredit);
}

/** Largest run that costs nothing: 4 at 10 experiments per credit, 0 at 1. */
export function freeExperimentsPerRun(experimentsPerCredit: number): number {
    return experimentsPerCredit - 1 - Math.floor(experimentsPerCredit / 2);
}

/**
 * Most experiments one run may request with `available` credits.
 *
 * A user with no credits can run nothing, not even a free run; they need more
 * credits first.
 */
export function maxExperimentsForCredits(available: number, experimentsPerCredit: number): number {
    if (available <= 0) {
        return 0;
    }
    return available * experimentsPerCredit + freeExperimentsPerRun(experimentsPerCredit);
}
