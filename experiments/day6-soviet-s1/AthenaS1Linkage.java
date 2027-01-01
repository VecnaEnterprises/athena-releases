public class AthenaS1Linkage {
 public static void main(String[] args) throws Exception {
   Class<?> c=Class.forName("athena.campaign.HardenedCampaignAgent$Game",false,AthenaS1Linkage.class.getClassLoader());
   Class<?> p=Class.forName("athena.campaign.SovietDefensePolicy",false,AthenaS1Linkage.class.getClassLoader());
   boolean position=false,plan=false,restore=false;
   for (var m:c.getDeclaredMethods()) {
     position|=m.getName().equals("sovietPositionBonus");
     plan|=m.getName().equals("plan");
     restore|=m.getName().equals("restorationPriority");
   }
   if(!position||!plan||!restore||p.getDeclaredMethods().length<4)throw new AssertionError("missing candidate methods");
   System.out.println("PASS: experimental Game and SovietDefensePolicy classes resolve with full JVM verification");
 }
}
