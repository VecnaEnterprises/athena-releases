package athena.campaign;

import java.util.SplittableRandom;

/** Bounded one-decision experiment, not a game simulator. Outcome utilities are
 * caller-supplied; no game rules, maps or result tables are encoded here. */
public final class MonteCarloCombatScorer {
    public record Estimate(double mean, double downsideFraction, double score) {}
    public static Estimate estimate(double[] nativeOutcomeUtilities, int samples, long seed, double riskPenalty) {
        if (nativeOutcomeUtilities == null || nativeOutcomeUtilities.length == 0 ||
            samples < 1 || samples > 8192 || !Double.isFinite(riskPenalty) || riskPenalty < 0)
            throw new IllegalArgumentException("Invalid bounded sampling input");
        for (double u : nativeOutcomeUtilities)
            if (!Double.isFinite(u) || Math.abs(u) > 100) throw new IllegalArgumentException("Invalid utility");
        var random = new SplittableRandom(seed); double sum=0; int downside=0;
        for (int i=0;i<samples;i++) {
            double u=nativeOutcomeUtilities[random.nextInt(nativeOutcomeUtilities.length)];
            sum += u; if(u<0) downside++;
        }
        double mean=sum/samples, fraction=(double)downside/samples;
        return new Estimate(mean,fraction,mean-riskPenalty*fraction);
    }
}
