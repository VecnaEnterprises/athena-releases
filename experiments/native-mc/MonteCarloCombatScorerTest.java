package athena.campaign;
public class MonteCarloCombatScorerTest {
    static void check(boolean b){if(!b)throw new AssertionError();}
    public static void main(String[] a) {
        double[] neutral = {2,2,2,2,2,2}, volatileChoice = {-10,10,10,-10,10,-10};
        var x=MonteCarloCombatScorer.estimate(neutral,1024,37,0);
        check(x.mean()==2 && x.downsideFraction()==0 && x.score()==2);
        var y=MonteCarloCombatScorer.estimate(volatileChoice,4096,37,4);
        check(Math.abs(y.mean())<1);check(Math.abs(y.downsideFraction()-.5)<.04);
        check(y.equals(MonteCarloCombatScorer.estimate(volatileChoice,4096,37,4)));
        check(y.score()<x.score());
        try{MonteCarloCombatScorer.estimate(new double[]{Double.NaN},10,2,1);throw new AssertionError();}
        catch(IllegalArgumentException expected){}
        System.out.println("Sampled utility, deterministic replay, risk adjustment, validation: PASS");
    }
}
