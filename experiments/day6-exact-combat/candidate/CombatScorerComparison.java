package athena.campaign;

import java.util.Arrays;
import java.util.SplittableRandom;

public final class CombatScorerComparison {
    static final double[] V={-5,-1,0,2,4,6};
    static final int N=2048;
    static final long PINNED=20261231L;
    static final String[] SIDES={"German","Soviet"};
    static volatile long sink;
    static double[][][] fixtures(int n,long seed){
        var rng=new SplittableRandom(seed);double[][][] rows=new double[n][6][6];
        for(var phase:rows)for(var row:phase)for(int i=0;i<6;i++)row[i]=V[rng.nextInt(V.length)];
        return rows;
    }
    static int argmax(int[] a){int j=0;for(int i=1;i<a.length;i++)if(a[i]>a[j])j=i;return j;}
    static void compare(double[][][] phases){
        for(String faction:SIDES){
            int risk=ExactCombatScorer.riskPenalty(faction);
            int count=0,different=0,maxAdjError=0,rawDifferent=0;
            int exactTies=0,choiceChanged=0,suboptimal=0,regret=0,maxRegret=0;
            double meanAE=0,downAE=0,scoreAE=0,maxAE=0,seedVariation=0;
            var rng=new SplittableRandom(660);
            for(var phase:phases){
                int[] exact=new int[5],sampled=new int[5]; // odds 2..6 (existing candidate filter)
                for(int j=0;j<6;j++){
                    var row=phase[j];var e=ExactCombatScorer.estimate(row,risk);
                    var m=MonteCarloCombatScorer.estimate(row,N,PINNED,risk);
                    var alternate=MonteCarloCombatScorer.estimate(row,N,7L,risk);
                    if(!m.equals(MonteCarloCombatScorer.estimate(row,N,PINNED,risk)))throw new AssertionError("MC repeat");
                    double err=Math.abs(m.score()-e.score());
                    meanAE+=Math.abs(m.mean()-e.mean());downAE+=Math.abs(m.downsideFraction()-e.downsideFraction());
                    scoreAE+=err;maxAE=Math.max(maxAE,err);seedVariation+=Math.abs(m.score()-alternate.score());
                    if(err>1e-12)rawDifferent++;
                    int a=ExactCombatScorer.adjustment(row,faction),b=(int)Math.round(3*m.score());
                    if(a!=b)different++;
                    maxAdjError=Math.max(maxAdjError,Math.abs(a-b));
                    if(j>0){int base=rng.nextInt(-4,5);exact[j-1]=base+a;sampled[j-1]=base+b;}
                    count++;
                }
                int x=argmax(exact),y=argmax(sampled);
                int tied=0;for(int v:exact)if(v==exact[x])tied++;
                if(tied>1)exactTies++;
                if(x!=y)choiceChanged++;
                int loss=exact[x]-exact[y];if(loss>0)suboptimal++;
                regret+=loss;maxRegret=Math.max(maxRegret,loss);
            }
            System.out.printf("%s rows=%d mean_MAE=%.6f downside_MAE=%.6f score_MAE=%.6f max_score_error=%.6f seed_change_MAE=%.6f raw_diff=%d adjustment_diff=%d max_adjustment_error=%d%n",faction,count,meanAE/count,downAE/count,scoreAE/count,maxAE,seedVariation/count,rawDifferent,different,maxAdjError);
            System.out.printf("%s synthetic_decisions=%d exact_ties=%d different_top=%d strictly_suboptimal_MC=%d total_integer_regret=%d max_integer_regret=%d%n",faction,phases.length,exactTies,choiceChanged,suboptimal,regret,maxRegret);
        }
    }
    static double bench(double[][][] fixtures,boolean exact,int phases){
        long checksum=0,start=System.nanoTime();
        for(int i=0;i<phases;i++){
            var phase=fixtures[i%fixtures.length];
            String faction=SIDES[i&1];int risk=ExactCombatScorer.riskPenalty(faction);
            for(var row:phase){
                if(exact)checksum+=ExactCombatScorer.adjustment(row,faction);
                else checksum+=(int)Math.round(3*MonteCarloCombatScorer.estimate(row,N,PINNED,risk).score());
            }
        }
        long elapsed=System.nanoTime()-start;sink=checksum;
        return (double)elapsed/phases;
    }
    static double median(double[] a){Arrays.sort(a);return a[a.length/2];}
    public static void main(String[] args){
        var fixtures=fixtures(4096,61031);
        if(args.length==0)compare(fixtures);
        // Both paths process six predecoded rows and return rounded adjustments.
        for(int i=0;i<4;i++){bench(fixtures,true,100000);bench(fixtures,false,5000);}
        double[] a=new double[7],b=new double[7];
        for(int i=0;i<7;i++){
            if(i%2==0){a[i]=bench(fixtures,true,300000);b[i]=bench(fixtures,false,12000);}
            else{b[i]=bench(fixtures,false,12000);a[i]=bench(fixtures,true,300000);}
        }
        double x=median(a),y=median(b);
        System.out.printf("benchmark exact_ns/phase median=%.1f range=%.1f..%.1f MC_ns/phase median=%.1f range=%.1f..%.1f ratio=%.2fx checksum=%d%n",x,a[0],a[6],y,b[0],b[6],y/x,sink);
    }
}
