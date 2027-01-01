package athena.campaign;
import java.util.Arrays;
import java.util.Map;
import java.util.SplittableRandom;

/** Comparison including native-label split and mapping, but not VASSAL property I/O. */
public final class PhasePipelineBenchmark {
    static final String[] LABELS={"NE","DR","DRL","AL","DE","EX"};
    static volatile long sink;
    static String[] fixtures(){
        var rng=new SplittableRandom(61032);String[] fixtures=new String[1024];
        for(int i=0;i<fixtures.length;i++){
            String[] labels=new String[36];
            for(int j=0;j<36;j++)labels[j]=LABELS[rng.nextInt(6)];
            fixtures[i]=String.join(":",labels);
        }
        return fixtures;
    }
    // The original experimental patch's scoring logic, with native property read excluded.
    static int[] sampled(String nativeProperty,String faction){
        String[] nativeRows=nativeProperty.split(":",-1);
        if(nativeRows.length!=36)throw new IllegalArgumentException();
        Map<String,Double> utility=Map.of("NE",0.0,"DR",2.0,"DRL",4.0,"AL",-5.0,"DE",6.0,"EX",-1.0);
        int[] adjustments=new int[7];
        double risk=faction.equals("Soviet")?4.0:2.0;
        for(int odds=1;odds<=6;odds++){
            double[] outcomes=new double[6];
            for(int die=0;die<6;die++){
                Double u=utility.get(nativeRows[(odds-1)*6+die]);
                if(u==null)throw new IllegalArgumentException();
                outcomes[die]=u;
            }
            var estimate=MonteCarloCombatScorer.estimate(outcomes,2048,20261231L,risk);
            adjustments[odds]=(int)Math.round(3*estimate.score());
        }
        return adjustments;
    }
    static double bench(String[] properties,boolean exact,int n){
        long checksum=0,start=System.nanoTime();
        for(int i=0;i<n;i++){
            String faction=(i&1)==0?"German":"Soviet";
            String property=properties[i%properties.length];
            int[] a=exact?ExactCombatScorer.phaseAdjustments(property.split(":",-1),faction):sampled(property,faction);
            for(int j=1;j<=6;j++)checksum+=a[j];
        }
        long elapsed=System.nanoTime()-start;sink=checksum;
        return (double)elapsed/n;
    }
    public static void main(String[] args){
        var f=fixtures();
        for(int i=0;i<3;i++){bench(f,true,20000);bench(f,false,3000);}
        double[] a=new double[5],b=new double[5];
        for(int i=0;i<5;i++){
            if((i&1)==0){a[i]=bench(f,true,40000);b[i]=bench(f,false,6000);}
            else{b[i]=bench(f,false,6000);a[i]=bench(f,true,40000);}
        }
        Arrays.sort(a);Arrays.sort(b);
        System.out.printf("pipeline exact_ns/phase median=%.1f range=%.1f..%.1f MC_ns/phase median=%.1f range=%.1f..%.1f ratio=%.2fx checksum=%d%n",a[2],a[0],a[4],b[2],b[0],b[4],b[2]/a[2],sink);
    }
}
