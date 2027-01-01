package athena.campaign;
import java.util.Arrays;

public final class ExactCombatScorerTest {
    static final double[] VALUES = {-5,-1,0,2,4,6}; // utility vocabulary, not a game CRT
    static void check(boolean b,String m){if(!b)throw new AssertionError(m);}
    static void close(double a,double b){check(Math.abs(a-b)<1e-12,a+" != "+b);}
    static void invalid(Runnable r){try{r.run();throw new AssertionError("Accepted invalid input");}catch(IllegalArgumentException expected){}}
    public static void main(String[] args){
        double[] mixed={-5,-1,0,2,4,6};
        var g=ExactCombatScorer.estimate(mixed,2);
        var s=ExactCombatScorer.estimate(mixed,4);
        close(g.mean(),1);close(g.downsideFraction(),1.0/3);close(g.score(),1.0/3);
        close(s.score(),-1.0/3);
        check(ExactCombatScorer.adjustment(mixed,"German")==1,"German adjustment");
        check(ExactCombatScorer.adjustment(mixed,"Soviet")==-1,"Soviet adjustment");
        close(ExactCombatScorer.estimate(new double[]{0,0,0,0,0,-0.0},4).downsideFraction(),0);
        close(ExactCombatScorer.estimate(new double[]{-1,-1,-1,-1,-1,-1},4).score(),-5);
        close(ExactCombatScorer.estimate(new double[]{100,100,100,100,100,100},0).score(),100);
        invalid(()->ExactCombatScorer.estimate(null,2));
        invalid(()->ExactCombatScorer.estimate(new double[5],2));
        invalid(()->ExactCombatScorer.estimate(new double[7],2));
        for(double bad:new double[]{Double.NaN,Double.POSITIVE_INFINITY,101,-101}){
            double[] row={bad,0,0,0,0,0};invalid(()->ExactCombatScorer.estimate(row,2));
        }
        for(double risk:new double[]{-1,Double.NaN,Double.POSITIVE_INFINITY})
            invalid(()->ExactCombatScorer.estimate(mixed,risk));
        invalid(()->ExactCombatScorer.adjustment(mixed,"unknown"));
        invalid(()->ExactCombatScorer.adjustment(mixed,null));
        String[] labels=new String[36];Arrays.fill(labels,"NE");
        labels[0]="AL";labels[6]="DE";labels[17]="DRL";labels[35]="EX";
        for(String f:new String[]{"German","Soviet"}){
            int r=ExactCombatScorer.riskPenalty(f);
            int[] want={0,Math.floorDiv(-5-r+1,2),3,2,0,0,Math.floorDiv(-1-r+1,2)};
            check(Arrays.equals(want,ExactCombatScorer.phaseAdjustments(labels,f)),"phase indexing");
        }
        labels[35]="?";
        invalid(()->ExactCombatScorer.phaseAdjustments(labels,"German"));
        labels[35]=null;
        invalid(()->ExactCombatScorer.phaseAdjustments(labels,"German"));
        invalid(()->ExactCombatScorer.phaseAdjustments(new String[35],"German"));
        int cases=0,boundaries=0;
        // Exhaust every ordered row over the existing utility vocabulary.
        for(int code=0;code<46656;code++){
            int q=code,sum=0,down=0;double[] row=new double[6];
            for(int j=0;j<6;j++){int u=(int)VALUES[q%6];q/=6;row[j]=u;sum+=u;if(u<0)down++;}
            double[] reversed=row.clone();for(int j=0;j<3;j++){double tmp=reversed[j];reversed[j]=reversed[5-j];reversed[5-j]=tmp;}
            for(String faction:new String[]{"German","Soviet"}){
                int risk=ExactCombatScorer.riskPenalty(faction);
                int numerator=sum-risk*down;
                var e=ExactCombatScorer.estimate(row,risk);
                close(e.mean(),sum/6.0);close(e.downsideFraction(),down/6.0);close(e.score(),numerator/6.0);
                check(e.equals(ExactCombatScorer.estimate(row,risk)),"repeat");
                check(e.equals(ExactCombatScorer.estimate(reversed,risk)),"order invariance on native integer utility vocabulary");
                check(ExactCombatScorer.adjustment(row,faction)==Math.floorDiv(numerator+1,2),"integer rounding");
                if((numerator&1)!=0)boundaries++;
                cases++;
            }
        }
        System.out.printf("PASS exact oracle: %,d row/faction cases including %,d half-integer rounding boundaries; indexing, invalid inputs, repeat and permutation checks%n",cases,boundaries);
    }
}
