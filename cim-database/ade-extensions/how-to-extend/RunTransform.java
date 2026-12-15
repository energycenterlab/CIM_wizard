// Headless ADE Manager 2.3.3 transformation: ADE XSD -> 3dcitydb/postgreSQL/*.sql + schema-mapping/schema-mapping.xml.
// Run it through transform.sh, which sets the classpath and the Java module flags.
//   args: <xsd> <output folder> <ADE name> <db prefix> <first objectclass id> <namespace> [version] [description]
import java.util.List;
import org.citydb.plugins.ade_manager.ADEManagerPlugin;
import org.citydb.plugins.ade_manager.config.ConfigImpl;
import org.citydb.plugins.ade_manager.transformation.TransformationController;

public class RunTransform {
    public static void main(String[] a) throws Throwable {
        ADEManagerPlugin plugin = new ADEManagerPlugin();
        ConfigImpl c = new ConfigImpl();
        c.setXMLschemaInputPath(a[0]);
        c.setTransformationOutputPath(a[1]);
        c.setAdeName(a[2]);
        c.setAdeDbPrefix(a[3]);
        c.setInitialObjectclassId(Integer.parseInt(a[4]));
        c.setAdeVersion(a.length > 6 ? a[6] : "1.0");
        c.setAdeDescription(a.length > 7 ? a[7] : a[2]);
        plugin.setConfig(c);
        TransformationController tc = new TransformationController(plugin);
        System.out.println("namespaces in the schema: " + tc.getADENamespacesFromXMLSchema(a[0]));
        try {
            tc.doProcess(List.of(a[5]));
            System.out.println("TRANSFORM OK -> " + a[1]);
        } catch (Throwable t) {
            System.out.println("TRANSFORM FAILED");
            t.printStackTrace(System.out);
        }
        System.exit(0);
    }
}
