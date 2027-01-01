package athena.campaign;

import java.util.*;

/** Synthetic strategic fixtures; no game map, module or protected game assets. */
public final class SovietDefensePolicyTest {
    static int tests=0;
    static void check(boolean condition,String name) {
        if(!condition)throw new AssertionError(name);
        tests++;
        System.out.println("PASS: "+name);
    }
    record Unit(String id, String faction){}
    static boolean gap(Map<String,Unit> occupants,String movingId) {
        return SovietDefensePolicy.uncoveredApproach("approach",List.of("objective","west","east"),
            "objective",movingId,occupants::get,Unit::id,Unit::faction);
    }
    static int bonus(int distance,int friends,int enemies,boolean terrain,boolean held,
                     int nearest,boolean fills,int covers) {
        return SovietDefensePolicy.positionBonus(distance,friends,enemies,terrain,held,nearest,fills,covers);
    }
    public static void main(String[] args) {
        var units=new HashMap<String,Unit>();
        var enemy=new Unit("enemy","German");
        var holder=new Unit("holder","Soviet");
        var moving=new Unit("moving","Soviet");
        units.put("objective",holder);
        check(!gap(units,"moving"),"no threat: no coverage credit");
        units.put("west",enemy);
        check(gap(units,"moving"),"enemy threatens unoccupied approach");
        units.put("east",moving);
        check(gap(units,"moving"),"exclude moving unit from its own coverage");
        check(!gap(units,"other"),"another field unit already covers approach");
        units.remove("east");units.put("approach",moving);
        check(gap(units,"moving"),"evaluate original occupied hex as vacated by mover");
        check(!gap(units,"other"),"do not reward an already occupied approach");
        units.put("approach",enemy);
        check(!gap(units,"moving"),"an occupied enemy hex is not an empty approach");
        units.remove("approach");units.remove("west");units.put("objective",enemy);
        check(gap(units,"moving"),"enemy on objective counts as threat; friendly garrison does not close gaps");
        check(bonus(1,1,1,false,true,2,true,0)>bonus(1,1,1,false,true,2,false,0),
            "fill a threatened opening");
        check(bonus(2,1,0,false,true,3,false,2)>bonus(2,1,0,false,true,3,false,0),
            "give marginal credit for supporting multiple openings");
        check(bonus(2,1,0,false,true,3,false,8)==bonus(2,1,0,false,true,3,false,3),
            "bound coverage scoring");
        check(bonus(1,1,0,true,true,2,false,0)>bonus(1,1,0,false,true,2,false,0),
            "prefer defensible terrain near threatened objective");
        check(bonus(1,1,1,false,true,2,false,0)>bonus(2,1,1,false,true,2,false,0),
            "prefer supported inner defense during immediate pressure");
        check(bonus(2,1,0,false,true,4,false,0)>bonus(1,1,0,false,true,4,false,0),
            "prepare outer screen before immediate contact");
        check(bonus(2,1,0,false,true,5,false,0)==0,"no unrelated distant-threat bonus");
        check(bonus(4,2,0,true,true,1,true,3)==0,"no bonus outside defense area");
        check(bonus(0,2,1,true,true,1,true,3)==0,"preserve fixed objective garrison priority");
        check(bonus(1,1,1,false,false,0,false,0)>bonus(2,1,1,false,false,0,false,0),
            "lost objective: assemble a supported retaking force");
        check(bonus(1,0,2,true,false,1,true,3)<=6,"bound incentives for unsupported contact");
        check(SovietDefensePolicy.restorationBonus(1,2,1,2)>SovietDefensePolicy.restorationBonus(2,1,0,2),
            "rebuild engaged supported inner defender first");
        check(SovietDefensePolicy.restorationBonus(4,2,1,2)==0,"no distant restoration bonus");
        check(SovietDefensePolicy.restorationBonus(1,2,1,5)==0,"no emergency rebuild without near threat");
        check(SovietDefensePolicy.allowsAttack(0,2,2),"permit eligible objective recapture attack");
        check(SovietDefensePolicy.allowsAttack(1,2,1),"permit eligible immediate defensive attack");
        check(!SovietDefensePolicy.allowsAttack(2,2,0),"decline marginal noncritical counterattack");
        check(SovietDefensePolicy.allowsAttack(2,3,0),"allow stronger field-unit counterattack");
        check(!SovietDefensePolicy.allowsAttack(2,3,1),"avoid risking screen on marginal attack");
        check(SovietDefensePolicy.allowsAttack(2,4,1),"allow high-odds screen counterattack");
        check(!SovietDefensePolicy.allowsAttack(4,3,0),"decline remote marginal attack");
        check(SovietDefensePolicy.allowsAttack(4,4,0),"allow high-odds remote opportunity");
        check(SovietDefensePolicy.attackAdjustment(1,2)>SovietDefensePolicy.attackAdjustment(2,0),
            "prioritize immediate threat over optional field attack");
        check(SovietDefensePolicy.attackAdjustment(2,1)<SovietDefensePolicy.attackAdjustment(2,0),
            "prefer preserving screen when comparable attack available");
        for(int d=0;d<9;d++)for(int screen=0;screen<7;screen++)
            if(SovietDefensePolicy.allowsAttack(d,1,screen))throw new AssertionError("below native planning floor");
        check(true,"all fixture distances and screen counts reject subminimum odds");
        System.out.println("S1 strategic fixtures passed: "+tests);
    }
}
