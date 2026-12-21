// Headless ADE Manager 2.3.3 registration: the GUI's "Register ADE" / "Fetch ADEs" without the GUI.
// Run through register_headless.sh, which compiles this file, copies it to eclab3 and starts it in the
// 3dcitydb/impexp:5.5.3 image inside the database container's network namespace (127.0.0.1 is trusted
// there, so no password is used).
//
//   java RunRegister list
//   java RunRegister register <ade package folder> <db prefix> <first objectclass id> <expected syn_ tables>
//
// register runs in one transaction. It commits only if the ADE Manager logged no error, registerADE()
// returned true, and these checks pass inside the same transaction: one citydb.ade row with the prefix,
// the expected number of <prefix>_ tables, at least one del_<prefix>_ and env_<prefix>_ function, and
// del_cityobject / env_cityobject mention the prefix. Otherwise it rolls back.
import java.io.PrintStream;
import java.lang.reflect.Field;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.Statement;
import org.citydb.config.project.database.DatabaseConnection;
import org.citydb.config.project.database.DatabaseType;
import org.citydb.config.project.global.LogLevel;
import org.citydb.core.database.connection.DatabaseConnectionPool;
import org.citydb.plugins.ade_manager.ADEManagerPlugin;
import org.citydb.plugins.ade_manager.config.ConfigImpl;
import org.citydb.plugins.ade_manager.registry.ADERegistrationController;
import org.citydb.plugins.ade_manager.registry.metadata.ADEMetadataInfo;
import org.citydb.util.log.ConsoleLogger;
import org.citydb.util.log.Logger;

public class RunRegister {
    static int errors = 0;

    public static void main(String[] a) throws Throwable {
        String action = a[0];
        Logger.getInstance().setConsoleLogger(new ConsoleLogger() {
            public void log(LogLevel level, String msg) {
                if (level == LogLevel.ERROR) errors++;
                System.out.println(msg);
            }
            public void log(String msg) { System.out.println(msg); }
            public PrintStream out() { return System.out; }
            public PrintStream err() { return System.out; }
        });

        DatabaseConnection dc = new DatabaseConnection();
        dc.setDatabaseType(DatabaseType.POSTGIS);
        dc.setServer(env("PGHOST", "127.0.0.1"));
        dc.setPort(Integer.parseInt(env("PGPORT", "5432")));
        dc.setSid(env("PGDATABASE", "citydb"));
        dc.setUser(env("PGUSER", "cim_wizard_user"));
        dc.setPassword(env("PGPASSWORD", ""));
        dc.setSchema("citydb");
        DatabaseConnectionPool pool = DatabaseConnectionPool.getInstance();
        pool.connect(dc);

        ADEManagerPlugin plugin = new ADEManagerPlugin();
        ConfigImpl config = new ConfigImpl();
        if (a.length > 1) config.setAdeRegistryInputPath(a[1]);
        plugin.setConfig(config);
        ADERegistrationController rc = new ADERegistrationController(plugin);
        int status = 0;
        try {
            rc.initDBConneciton();
            if (action.equals("list")) {
                for (ADEMetadataInfo m : rc.queryRegisteredADEs()) {
                    System.out.println("ADE " + m.getAdeid() + " | " + m.getName() + " | " + m.getVersion()
                            + " | " + m.getDbPrefix() + " | " + m.getCreationDate());
                }
            } else if (action.equals("register")) {
                String prefix = a[2];
                int firstClass = Integer.parseInt(a[3]);
                int expectedTables = Integer.parseInt(a[4]);
                boolean ok = rc.registerADE();
                String problem = !ok ? "registerADE() returned false"
                        : errors > 0 ? errors + " error(s) logged by the ADE Manager"
                        : check(connectionOf(rc), prefix, firstClass, expectedTables);
                if (problem == null) {
                    rc.commitTransactions();
                    System.out.println("REGISTERED and committed");
                } else {
                    rc.rollbackTransactions();
                    System.out.println("ROLLED BACK: " + problem);
                    status = 2;
                }
            } else {
                throw new IllegalArgumentException("action must be list or register");
            }
        } catch (Throwable t) {
            try { rc.rollbackTransactions(); } catch (Throwable ignored) { }
            System.out.println("FAILED, rolled back");
            t.printStackTrace(System.out);
            status = 1;
        } finally {
            rc.closeDBConnection();
            pool.disconnect();
        }
        System.exit(status);
    }

    // The checks run on the controller's own connection, inside its open transaction.
    static String check(Connection c, String prefix, int firstClass, int expectedTables) throws Exception {
        try (Statement s = c.createStatement()) {
            long ade = one(s, "select count(*) from citydb.ade where db_prefix = '" + prefix + "'");
            long tables = one(s, "select count(*) from information_schema.tables where table_schema = 'citydb'"
                    + " and table_name like '" + prefix + "\\_%'");
            long del = one(s, "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
                    + " where n.nspname = 'citydb' and p.proname like 'del\\_" + prefix + "\\_%'");
            long envf = one(s, "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
                    + " where n.nspname = 'citydb' and p.proname like 'env\\_" + prefix + "\\_%'");
            long hooks = one(s, "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
                    + " where n.nspname = 'citydb' and p.proname in ('del_cityobject', 'env_cityobject')"
                    + " and pg_get_functiondef(p.oid) like '%" + prefix + "\\_%'");
            long classes = one(s, "select count(*) from citydb.objectclass where id >= " + firstClass
                    + " and id < " + (firstClass + 100));
            System.out.printf("check: ade rows %d, %s_ tables %d (expected %d), del_%s_ functions %d, env_%s_ functions %d,"
                    + " hooks in del/env_cityobject %d, object classes %d%n",
                    ade, prefix, tables, expectedTables, prefix, del, prefix, envf, hooks, classes);
            if (ade != 1) return "expected 1 citydb.ade row with prefix " + prefix + ", found " + ade;
            if (tables != expectedTables) return "expected " + expectedTables + " tables, found " + tables;
            if (del == 0 || envf == 0) return "delete or envelope functions missing";
            if (hooks < 2) return "del_cityobject / env_cityobject do not handle " + prefix + "_";
            if (classes == 0) return "no object classes registered from " + firstClass;
        }
        return null;
    }

    static long one(Statement s, String sql) throws Exception {
        try (ResultSet r = s.executeQuery(sql)) { r.next(); return r.getLong(1); }
    }

    static Connection connectionOf(ADERegistrationController rc) throws Exception {
        Field f = ADERegistrationController.class.getDeclaredField("connection");
        f.setAccessible(true);
        return (Connection) f.get(rc);
    }

    static String env(String key, String fallback) {
        String v = System.getenv(key);
        return v == null || v.isEmpty() ? fallback : v;
    }
}
