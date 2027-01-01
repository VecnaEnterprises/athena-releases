package athena.campaign;

import java.util.function.Function;

/**
 * S1: bounded, deterministic Soviet objective-defense priorities.
 * These weights are strategy hypotheses, not native movement or combat rules.
 */
final class SovietDefensePolicy {
    private SovietDefensePolicy() {}

    /**
     * Empty approach, enemy nearby, no OTHER Soviet field unit nearby.
     * Generic native-board adapter also permits synthetic graph tests.
     */
    static <H,P> boolean uncoveredApproach(H site, Iterable<H> neighbors,
            H objective, String movingId, Function<H,P> occupantAt,
            Function<P,String> id, Function<P,String> faction) {
        P resident=occupantAt.apply(site);
        if(resident!=null&&!id.apply(resident).equals(movingId))return false;
        boolean enemy=false,otherFriendly=false;
        for(H n:neighbors){
            P q=occupantAt.apply(n);
            if(q==null||id.apply(q).equals(movingId))continue;
            if(faction.apply(q).equals("German"))enemy=true;
            // Do not assume the fixed objective garrison can occupy the gap.
            else if(faction.apply(q).equals("Soviet")&&!n.equals(objective))otherFriendly=true;
        }
        return enemy&&!otherFriendly;
    }

    static int positionBonus(int distance, int friendly, int hostile, boolean terrain,
                             boolean objectiveHeld, int nearestEnemy,
                             boolean occupiesGap, int coversGaps) {
        if (distance == 0 || distance > 3) return 0;
        int bonus = 0;
        if (nearestEnemy <= 3) {
            // Occupying a threatened empty approach outranks merely supporting it.
            bonus += (occupiesGap ? 11 : 0) + 5 * Math.min(3, coversGaps);
            if (distance == 1) bonus += 12;
            else if (distance == 2) bonus += 5;
            if (distance <= 2 && friendly > 0) bonus += 4;
            if (distance <= 2 && terrain) bonus += 3;
        }
        // Start organizing a supported outer screen before the immediate crisis.
        if (nearestEnemy == 4) {
            bonus += distance == 2 ? 7 : distance == 3 ? 2 : 3;
            if (distance == 2 && friendly > 0) bonus += 3;
        }
        // If the objective is lost, assemble a mutually supported retaking force.
        if (!objectiveHeld) {
            if (distance == 1) bonus += 12;
            else if (distance == 2) bonus += 6;
            if (distance <= 2 && friendly > 0) bonus += 4;
        }
        // Avoid adding incentives for unsupported contact. Native baseline
        // continues to account for hostile strength and route cost.
        if (hostile > 0 && friendly == 0) bonus = Math.min(bonus, 6);
        return bonus;
    }

    static int restorationBonus(int distance, int friendly, int hostile, int nearestEnemy) {
        if (nearestEnemy > 3 || distance > 2) return 0;
        return (distance == 1 ? 5 : 2) + (friendly > 0 && hostile > 0 ? 7 : 0);
    }

    static boolean allowsAttack(int targetDistance, int odds, int screenAttackers) {
        if (targetDistance <= 1) return odds >= 2;
        if (targetDistance <= 3) return odds >= (screenAttackers > 0 ? 4 : 3);
        return odds >= 4;
    }

    static int attackAdjustment(int targetDistance, int screenAttackers) {
        if (targetDistance == 0) return 24;
        if (targetDistance == 1) return 18;
        return (targetDistance == 2 ? 7 : 0) - 8 * screenAttackers;
    }
}
