// A Snowflake or Trino client for the driver parity matrices: snowflake-jdbc or trino-jdbc (Java).
//
//   java -cp snowflake-jdbc.jar:. Client <actions.json> <results.json>
//   java -cp snowflake-jdbc.jar:. Client --version
//   java -cp trino-jdbc.jar:. Client --driver trino <actions.json> <results.json>
//
// With --driver trino it connects with TRINO_HOST, TRINO_PORT, TRINO_USER, TRINO_CATALOG and
// TRINO_SCHEMA over plain HTTP, as the runner sets them for the Starburst drivers matrix.
//
// It does what a user's code does with the driver and nothing more: values are rendered from
// exactly what ResultSet.getObject returns (a zoned timestamp by getObject(i, ZonedDateTime.class), the JDBC
// 4.2 way to keep its zone). The protocol is in
// docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. Credentials come from the
// environment and are never written anywhere. JSON is read and written by hand so the client
// needs no library beyond the driver.

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.sql.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class Client {
    static boolean trino = false;

    static String version() {
        if (trino) {
            try {
                Driver d = (Driver) Class.forName("io.trino.jdbc.TrinoDriver").getDeclaredConstructor().newInstance();
                return "trino-jdbc " + d.getMajorVersion();
            } catch (ReflectiveOperationException e) {
                return "trino-jdbc unknown";
            }
        }
        String v = net.snowflake.client.jdbc.SnowflakeDriver.class.getPackage().getImplementationVersion();
        return "snowflake-jdbc " + (v != null ? v : "unknown");
    }

    static String env(String n) { String v = System.getenv(n); return v == null ? "" : v; }

    static Connection connect() throws SQLException {
        if (trino) {
            Properties t = new Properties();
            t.put("user", env("TRINO_USER"));
            return DriverManager.getConnection("jdbc:trino://" + env("TRINO_HOST") + ":" + env("TRINO_PORT") + "/"
                    + env("TRINO_CATALOG") + "/" + env("TRINO_SCHEMA"), t);
        }
        Properties p = new Properties();
        p.put("user", env("SNOWFLAKE_USER"));
        p.put("password", env("SNOWFLAKE_PASSWORD"));
        p.put("role", env("SNOWFLAKE_ROLE"));
        p.put("warehouse", env("SNOWFLAKE_WAREHOUSE"));
        if (!env("SNOWFLAKE_DATABASE").isEmpty()) { p.put("db", env("SNOWFLAKE_DATABASE")); p.put("schema", "PUBLIC"); }
        return DriverManager.getConnection("jdbc:snowflake://" + env("SNOWFLAKE_ACCOUNT") + ".snowflakecomputing.com/", p);
    }

    // -- rendering ---------------------------------------------------------
    static final char[] HEX = "0123456789abcdef".toCharArray();

    // A Trino ARRAY, MAP or ROW as JSON text: numbers stay numbers, every other leaf renders by the rule.
    static String json(Object v) {
        if (v == null) return "null";
        if (v instanceof Boolean) return v.toString();
        if (v instanceof Integer || v instanceof Long || v instanceof Short || v instanceof Byte
                || v instanceof Double || v instanceof Float) return v.toString();
        if (v instanceof java.sql.Array) {
            try { return json(((java.sql.Array) v).getArray()); } catch (SQLException e) { return Json.write(String.valueOf(v)); }
        }
        if (v instanceof Object[]) return json(Arrays.asList((Object[]) v));
        if (v instanceof List) {
            StringBuilder b = new StringBuilder("[");
            for (Object o : (List<?>) v) { if (b.length() > 1) b.append(", "); b.append(json(o)); }
            return b.append("]").toString();
        }
        if (v instanceof Map) {
            StringBuilder b = new StringBuilder("{");
            for (Map.Entry<?, ?> e : ((Map<?, ?>) v).entrySet()) {
                if (b.length() > 1) b.append(", ");
                b.append(Json.write(String.valueOf(e.getKey()))).append(": ").append(json(e.getValue()));
            }
            return b.append("}").toString();
        }
        if ("io.trino.jdbc.Row".equals(v.getClass().getName())) {  // its fields, by name, in order
            try {
                Map<String, Object> m = new LinkedHashMap<>();
                for (Object f : (List<?>) v.getClass().getMethod("getFields").invoke(v)) {
                    Object name = f.getClass().getMethod("getName").invoke(f);
                    Object fv = f.getClass().getMethod("getValue").invoke(f);
                    m.put(name instanceof Optional ? String.valueOf(((Optional<?>) name).orElse(null)) : String.valueOf(name), fv);
                }
                return json(m);
            } catch (ReflectiveOperationException e) { return Json.write(v.toString()); }
        }
        return Json.write(render(v, null));
    }

    static String render(Object v, String type) {
        if (v == null) return null;
        if (v instanceof java.sql.Array || v instanceof Map || v instanceof List || v instanceof Object[]
                || "io.trino.jdbc.Row".equals(v.getClass().getName())) return json(v);
        // A zoned timestamp as its offset, e.g. 2024-07-01T08:00:00-04:00 (toString() would add [America/New_York]).
        if (v instanceof java.time.ZonedDateTime)
            return ((java.time.ZonedDateTime) v).format(java.time.format.DateTimeFormatter.ISO_OFFSET_DATE_TIME);
        if (v instanceof java.time.temporal.TemporalAccessor) return v.toString();
        if (v instanceof Boolean) return ((Boolean) v) ? "true" : "false";
        if (v instanceof byte[]) {
            byte[] b = (byte[]) v; char[] out = new char[b.length * 2];
            for (int i = 0; i < b.length; i++) { out[2 * i] = HEX[(b[i] >> 4) & 0xf]; out[2 * i + 1] = HEX[b[i] & 0xf]; }
            return new String(out);
        }
        // java.sql.Time holds milliseconds; its toString() prints only hh:mm:ss, so render from getTime().
        if (v instanceof java.sql.Time) {
            long ms = ((java.sql.Time) v).getTime();
            long local = Math.floorMod(ms + java.util.TimeZone.getDefault().getOffset(ms), 86_400_000L);
            return java.time.LocalTime.ofNanoOfDay(local * 1_000_000L).format(java.time.format.DateTimeFormatter.ISO_LOCAL_TIME);
        }
        // By the column's SQL type: TIMESTAMP_NTZ is a wall-clock time, so its fields render with no offset
        // (toInstant() would also switch Java's calendar for dates before 1582). For LTZ and TZ the driver
        // returns a Timestamp that carries the zone it applied (SnowflakeTimestampWithTimezone, in an internal
        // package, so by its public toZonedDateTime()); render that zone, not UTC.
        if (v instanceof Timestamp) {
            if (type != null && type.toUpperCase().contains("NTZ")) return ((Timestamp) v).toLocalDateTime().toString();
            // Trino's timestamp(p) without a zone is a wall-clock time, as Snowflake's NTZ is.
            if (trino && type != null && type.toLowerCase().startsWith("timestamp") && !type.toLowerCase().contains("time zone"))
                return ((Timestamp) v).toLocalDateTime().toString();
            try {
                Object z = v.getClass().getMethod("toZonedDateTime").invoke(v);
                return ((java.time.ZonedDateTime) z).format(java.time.format.DateTimeFormatter.ISO_OFFSET_DATE_TIME);
            } catch (ReflectiveOperationException e) {
                return ((Timestamp) v).toInstant().toString();
            }
        }
        return v.toString();
    }

    // -- results -----------------------------------------------------------
    static Map<String, Object> error(SQLException e) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", String.valueOf(e.getErrorCode()));
        m.put("sqlstate", e.getSQLState() == null ? "" : e.getSQLState());
        String msg = e.getMessage() == null ? "" : e.getMessage().split("\n", 2)[0];
        m.put("message", msg.length() > 500 ? msg.substring(0, 500) : msg);
        return m;
    }

    static Map<String, Object> error(String message) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", ""); m.put("sqlstate", ""); m.put("message", message);
        return m;
    }

    static void bind(PreparedStatement st, List<String> params) throws SQLException {
        if (params != null) for (int i = 0; i < params.size(); i++) st.setString(i + 1, params.get(i));
    }

    // trino-jdbc's getObject gives a TIMESTAMP WITH TIME ZONE as a java.sql.Timestamp, as the JDBC spec says,
    // and a Timestamp has no zone: the session's or the value's offset is gone. A user who wants the zone asks
    // for it the JDBC 4.2 way, getObject(i, ZonedDateTime.class), which trino-jdbc supports; so does this client.
    static Object value(ResultSet rs, int i, String type) throws SQLException {
        if (trino && type != null && type.toLowerCase().startsWith("timestamp") && type.toLowerCase().contains("with time zone"))
            return rs.getObject(i, java.time.ZonedDateTime.class);
        return rs.getObject(i);
    }

    static void fetch(ResultSet rs, Map<String, Object> r) throws SQLException {
        ResultSetMetaData md = rs.getMetaData();
        List<String> cols = new ArrayList<>(), types = new ArrayList<>();
        for (int i = 1; i <= md.getColumnCount(); i++) { cols.add(md.getColumnLabel(i)); types.add(md.getColumnTypeName(i)); }
        List<List<String>> rows = new ArrayList<>();
        while (rs.next()) {
            List<String> row = new ArrayList<>();
            for (int i = 1; i <= cols.size(); i++) row.add(render(value(rs, i, types.get(i - 1)), types.get(i - 1)));
            rows.add(row);
        }
        r.put("columns", cols); r.put("types", types); r.put("rows", rows);
    }

    static List<List<String>> rowsOf(Connection c, String sql, List<String> params) throws SQLException {
        try (PreparedStatement st = c.prepareStatement(sql)) {
            bind(st, params);
            try (ResultSet rs = st.executeQuery()) {
                Map<String, Object> r = new LinkedHashMap<>();
                fetch(rs, r);
                @SuppressWarnings("unchecked") List<List<String>> rows = (List<List<String>>) r.get("rows");
                return rows;
            }
        }
    }

    static boolean cancelled(SQLException e) {
        if (e.getErrorCode() == 604) return true;
        // Trino's driver wraps the cancel: "Error fetching results", caused by a CancellationException. Read the chain.
        for (Throwable t = e; t != null; t = t.getCause())
            if (t instanceof CancellationException
                    || (t.getMessage() != null && t.getMessage().toLowerCase().contains("cancel"))) return true;
        return false;
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> run(Connection conn, Map<String, Object> a) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("id", a.get("id")); r.put("status", "ok"); r.put("error", null);
        long t0 = System.nanoTime();
        String action = (String) a.get("action"), sql = (String) a.get("sql");
        List<String> params = (List<String>) a.get("params");
        try {
            switch (action) {
                case "connect":
                case "query":
                    try (PreparedStatement st = conn.prepareStatement("connect".equals(action) ? (trino ? "SELECT version()" : "SELECT CURRENT_VERSION()") : sql)) {
                        bind(st, "connect".equals(action) ? null : params);
                        try (ResultSet rs = st.executeQuery()) { fetch(rs, r); }
                    }
                    break;
                case "begin":  // a transaction through the driver's own API, never START TRANSACTION as SQL
                    conn.setAutoCommit(false);
                    break;
                case "rollback":
                    conn.rollback();
                    conn.setAutoCommit(true);
                    break;
                case "execute":
                    try (PreparedStatement st = conn.prepareStatement(sql)) {
                        bind(st, params);
                        st.execute();
                        int n = st.getUpdateCount();
                        r.put("rowcount", n >= 0 ? (Object) (long) n : null);
                    }
                    break;
                case "cancel": {
                    PreparedStatement st = conn.prepareStatement(sql);
                    bind(st, params);
                    double after = a.get("cancel_after_s") == null ? 2 : ((Number) a.get("cancel_after_s")).doubleValue();
                    ExecutorService ex = Executors.newSingleThreadExecutor();
                    Future<?> f = ex.submit(() -> { try (ResultSet rs = st.executeQuery()) { while (rs.next()) { } } return null; });
                    Thread.sleep((long) (after * 1000));
                    st.cancel();
                    try {
                        f.get(60, TimeUnit.SECONDS);
                        r.put("status", "ok");
                    } catch (ExecutionException ee) {
                        Throwable c = ee.getCause();
                        if (c instanceof SQLException && cancelled((SQLException) c)) r.put("status", "cancelled");
                        else { r.put("status", "error"); r.put("error", c instanceof SQLException ? error((SQLException) c) : error(String.valueOf(c))); }
                    } catch (TimeoutException te) {
                        r.put("status", "error"); r.put("error", error("still running after cancel"));
                    }
                    ex.shutdownNow();
                    st.close();
                    r.put("after", rowsOf(conn, "SELECT 1", null));
                    break;
                }
                case "concurrent": {
                    int n = a.get("n") == null ? 1 : ((Number) a.get("n")).intValue();
                    ExecutorService ex = Executors.newFixedThreadPool(n);
                    List<Future<List<List<String>>>> fs = new ArrayList<>();
                    for (int i = 0; i < n; i++) fs.add(ex.submit(() -> { try (Connection c = connect()) { return rowsOf(c, sql, params); } }));
                    List<List<List<String>>> ok = new ArrayList<>();
                    Throwable first = null;
                    for (Future<List<List<String>>> f : fs) {
                        try { ok.add(f.get(300, TimeUnit.SECONDS)); } catch (Exception e) { if (first == null) first = e.getCause() != null ? e.getCause() : e; }
                    }
                    ex.shutdownNow();
                    Set<String> distinct = new HashSet<>();
                    for (List<List<String>> o : ok) distinct.add(Json.write(o));
                    r.put("succeeded", ok.size()); r.put("distinct", distinct.size());
                    r.put("rows", ok.isEmpty() ? new ArrayList<>() : ok.get(0));
                    if (ok.isEmpty() && first != null) {
                        r.put("status", "error");
                        r.put("error", first instanceof SQLException ? error((SQLException) first) : error(String.valueOf(first)));
                    }
                    break;
                }
                default:
                    r.put("status", "error"); r.put("error", error("unknown action " + action));
            }
        } catch (SQLException e) {
            r.put("status", "error"); r.put("error", error(e));
        } catch (Exception e) {
            r.put("status", "error"); r.put("error", error(String.valueOf(e)));
        }
        r.put("elapsed_ms", (System.nanoTime() - t0) / 1_000_000);
        return r;
    }

    @SuppressWarnings("unchecked")
    public static void main(String[] argv) throws Exception {
        List<String> rest = new ArrayList<>(Arrays.asList(argv));
        int d = rest.indexOf("--driver");
        if (d >= 0) { trino = "trino".equals(rest.get(d + 1)); rest.remove(d + 1); rest.remove(d); }
        String[] args = rest.toArray(new String[0]);
        if (args.length == 1 && "--version".equals(args[0])) { System.out.println(version()); return; }
        if (args.length != 2) { System.err.println("usage: Client <actions.json> <results.json>"); System.exit(2); }
        Map<String, Object> in = (Map<String, Object>) Json.parse(new String(Files.readAllBytes(Paths.get(args[0])), StandardCharsets.UTF_8));
        List<Map<String, Object>> actions = (List<Map<String, Object>>) in.get("actions");
        List<Object> results = new ArrayList<>();
        Connection conn = null;
        for (Map<String, Object> a : actions) {
            if (conn == null && !"concurrent".equals(a.get("action"))) {
                try { conn = connect(); } catch (SQLException e) {
                    Map<String, Object> r = new LinkedHashMap<>();
                    r.put("id", a.get("id")); r.put("status", "error"); r.put("error", error(e)); r.put("elapsed_ms", 0);
                    results.add(r);
                    writeResults(args[1], results);
                    continue;
                }
            }
            results.add(run(conn, a));
            writeResults(args[1], results);  // as each action finishes: a crash keeps the steps before it
        }
        if (conn != null) conn.close();
        writeResults(args[1], results);
        System.exit(0);
    }

    // The results file, replaced whole: a temp file in the same folder, then a rename, so a reader never sees
    // half a file and a crash leaves the results written so far.
    static void writeResults(String path, List<Object> results) throws Exception {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("driver", version()); out.put("results", results);
        Path target = Paths.get(path).toAbsolutePath();
        Path tmp = Files.createTempFile(target.getParent(), ".out-", ".json");
        Files.write(tmp, Json.write(out).getBytes(StandardCharsets.UTF_8));
        // createTempFile makes it rw-------: the worker reads it as another user, so it gets the rw-r--r-- a plain write gave.
        Files.setPosixFilePermissions(tmp, java.nio.file.attribute.PosixFilePermissions.fromString("rw-r--r--"));
        Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
    }

    // -- a minimal JSON reader and writer ------------------------------------
    static final class Json {
        private final String s; private int i;
        private Json(String s) { this.s = s; }

        static Object parse(String s) { Json j = new Json(s); j.ws(); return j.value(); }

        private void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }

        private Object value() {
            char c = s.charAt(i);
            if (c == '{') { i++; Map<String, Object> m = new LinkedHashMap<>(); ws();
                if (s.charAt(i) == '}') { i++; return m; }
                while (true) { ws(); String k = str(); ws(); i++; ws(); m.put(k, value()); ws();
                    if (s.charAt(i++) == '}') return m; } }
            if (c == '[') { i++; List<Object> l = new ArrayList<>(); ws();
                if (s.charAt(i) == ']') { i++; return l; }
                while (true) { ws(); l.add(value()); ws(); if (s.charAt(i++) == ']') return l; } }
            if (c == '"') return str();
            if (s.startsWith("null", i)) { i += 4; return null; }
            if (s.startsWith("true", i)) { i += 4; return Boolean.TRUE; }
            if (s.startsWith("false", i)) { i += 5; return Boolean.FALSE; }
            int start = i;
            while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
            String num = s.substring(start, i);
            return num.matches("-?\\d+") ? (Object) Long.parseLong(num) : (Object) Double.parseDouble(num);
        }

        private String str() {
            StringBuilder b = new StringBuilder(); i++;
            while (true) { char c = s.charAt(i++);
                if (c == '"') return b.toString();
                if (c != '\\') { b.append(c); continue; }
                char e = s.charAt(i++);
                switch (e) {
                    case 'n': b.append('\n'); break; case 't': b.append('\t'); break; case 'r': b.append('\r'); break;
                    case 'b': b.append('\b'); break; case 'f': b.append('\f'); break;
                    case 'u': b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; break;
                    default: b.append(e);
                } }
        }

        static String write(Object v) { StringBuilder b = new StringBuilder(); write(v, b); return b.toString(); }

        private static void write(Object v, StringBuilder b) {
            if (v == null) { b.append("null"); return; }
            if (v instanceof String) { quote((String) v, b); return; }
            if (v instanceof Number || v instanceof Boolean) { b.append(v); return; }
            if (v instanceof Map) { b.append('{'); boolean first = true;
                for (Map.Entry<?, ?> e : ((Map<?, ?>) v).entrySet()) { if (!first) b.append(','); first = false;
                    quote(String.valueOf(e.getKey()), b); b.append(':'); write(e.getValue(), b); }
                b.append('}'); return; }
            if (v instanceof Collection) { b.append('['); boolean first = true;
                for (Object o : (Collection<?>) v) { if (!first) b.append(','); first = false; write(o, b); }
                b.append(']'); return; }
            quote(String.valueOf(v), b);
        }

        private static void quote(String s, StringBuilder b) {
            b.append('"');
            for (char c : s.toCharArray()) {
                switch (c) {
                    case '"': b.append("\\\""); break; case '\\': b.append("\\\\"); break;
                    case '\n': b.append("\\n"); break; case '\r': b.append("\\r"); break; case '\t': b.append("\\t"); break;
                    default: if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
                }
            }
            b.append('"');
        }
    }
}
