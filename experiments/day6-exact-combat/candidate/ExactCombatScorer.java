package athena.campaign;

import java.util.Map;

/** Exact one-step scoring of six equiprobable, caller-supplied die outcomes.
 * No combat resolution, map, game state or random source is owned by this class. */
public final class ExactCombatScorer {
    private ExactCombatScorer() {}
    private static final Map<String,Double> UTILITY = Map.of(
        "NE",0.0,"DR",2.0,"DRL",4.0,"AL",-5.0,"DE",6.0,"EX",-1.0);
    public record Estimate(double mean, double downsideFraction, double score) {}
    private record Totals(double sum, int downside) {}

    private static Totals totals(double[] utilities) {
        if (utilities == null || utilities.length != 6)
            throw new IllegalArgumentException("Expected six native die outcomes");
        double sum = 0; int downside = 0;
        for (double u : utilities) {
            if (!Double.isFinite(u) || Math.abs(u) > 100)
                throw new IllegalArgumentException("Invalid utility");
            sum += u;
            if (u < 0) downside++;
        }
        return new Totals(sum, downside);
    }

    public static Estimate estimate(double[] utilities, double riskPenalty) {
        if (!Double.isFinite(riskPenalty) || riskPenalty < 0)
            throw new IllegalArgumentException("Invalid risk penalty");
        var t = totals(utilities);
        double mean = t.sum / 6, fraction = t.downside / 6.0;
        return new Estimate(mean, fraction, mean - riskPenalty * fraction);
    }

    /** Keep the existing experimental policies. Reject unknown factions. */
    public static int riskPenalty(String faction) {
        if ("German".equals(faction)) return 2;
        if ("Soviet".equals(faction)) return 4;
        throw new IllegalArgumentException("Unknown faction: " + faction);
    }

    /** Same intended Math.round(3 * score) policy; multiply before dividing
     * to avoid floating-point error at exact half-integer boundaries for
     * the existing integer utility weights and integer risk settings. */
    public static int adjustment(double[] utilities, String faction) {
        var t = totals(utilities);
        return (int)Math.round((t.sum - riskPenalty(faction)*t.downside)/2.0);
    }

    /** Index zero intentionally unused, preserving the original patch contract. */
    public static int[] phaseAdjustments(String[] nativeRows, String faction) {
        if (nativeRows == null || nativeRows.length != 36)
            throw new IllegalArgumentException("Expected 36 native outcome labels");
        int risk = riskPenalty(faction);
        int[] result = new int[7];
        double[] outcomes = new double[6];
        for (int odds = 1; odds <= 6; odds++) {
            for (int die=0; die<6; die++) {
                String label = nativeRows[(odds-1)*6+die];
                Double u = label == null ? null : UTILITY.get(label);
                if (u == null) throw new IllegalArgumentException("Unknown native outcome label");
                outcomes[die] = u;
            }
            var t = totals(outcomes);
            result[odds] = (int)Math.round((t.sum - risk*t.downside)/2.0);
        }
        return result;
    }
}
