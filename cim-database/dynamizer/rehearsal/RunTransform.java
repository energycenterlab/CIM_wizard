// Headless ADE Manager 2.3.3 transformation (XSD -> 3dcitydb/*.sql + schema-mapping.xml).
// Run through transform_headless.sh, which sets the classpath and the Java module flags.
import java.util.List;
import org.citydb.plugins.ade_manager.ADEManagerPlugin;
import org.citydb.plugins.ade_manager.config.ConfigImpl;
import org.citydb.plugins.ade_manager.transformation.TransformationController;

public class RunTransform {
    public static void main(String[] a) throws Throwable {
        String xsd = a[0], out = a[1];  // ADE XSD, output folder
        ADEManagerPlugin plugin = new ADEManagerPlugin();
        ConfigImpl c = new ConfigImpl();
        c.setXMLschemaInputPath(xsd);
        c.setTransformationOutputPath(out);
        c.setAdeName("Dynamizer ADE");
        c.setAdeDescription("CityGML 2.0 Dynamizer ADE 1.0 (TUM)");
        c.setAdeVersion("1.0");
        c.setAdeDbPrefix("dym");
        c.setInitialObjectclassId(12000);
        plugin.setConfig(c);
        System.out.println("tmp graph dir: " + c.getTmpGraphDirPath());
        TransformationController tc = new TransformationController(plugin);
        List<String> ns = tc.getADENamespacesFromXMLSchema(xsd);
        System.out.println("namespaces: " + ns);
        try {
            tc.doProcess(List.of("http://www.citygml.org/ade/dynamizer_ade/1.0"));
            System.out.println("TRANSFORM OK");
        } catch (Throwable t) {
            System.out.println("TRANSFORM FAILED");
            t.printStackTrace(System.out);
            for (Throwable x = t.getCause(); x != null; x = x.getCause()) { System.out.println("cause: " + x); }
        }
        System.exit(0);
    }
}
