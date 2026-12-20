// A Snowflake client for the driver parity matrix: Snowflake.Data (.NET).
//
//   dotnet Client.dll <actions.json> <results.json>
//   dotnet Client.dll --version
//
// It does what a user's code does with the driver and nothing more: values are rendered from
// exactly what DbDataReader.GetValue returns. The protocol is in
// docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. Credentials come from the
// environment and are never written anywhere.
using System.Data;
using System.Data.Common;
using System.Globalization;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Snowflake.Data.Client;

static class Client
{
    static string Version()
    {
        var asm = typeof(SnowflakeDbConnection).Assembly;
        var v = asm.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion ?? asm.GetName().Version?.ToString() ?? "unknown";
        return "Snowflake.Data " + v.Split('+')[0];
    }

    static string Env(string n) => Environment.GetEnvironmentVariable(n) ?? "";

    static SnowflakeDbConnection Connect()
    {
        var cs = $"account={Env("SNOWFLAKE_ACCOUNT")};user={Env("SNOWFLAKE_USER")};password={Env("SNOWFLAKE_PASSWORD")};" +
                 $"role={Env("SNOWFLAKE_ROLE")};warehouse={Env("SNOWFLAKE_WAREHOUSE")}";
        if (Env("SNOWFLAKE_DATABASE") != "") cs += $";db={Env("SNOWFLAKE_DATABASE")};schema=PUBLIC";
        var c = new SnowflakeDbConnection { ConnectionString = cs };
        c.Open();
        return c;
    }

    // By the column's SQL type: .NET has one DateTime for DATE, TIME and TIMESTAMP_NTZ.
    static string? Render(object? v, string type) => v switch
    {
        null or DBNull => null,
        bool b => b ? "true" : "false",
        byte[] bytes => Convert.ToHexString(bytes).ToLowerInvariant(),
        DateTime dt when type.StartsWith("DATE", StringComparison.OrdinalIgnoreCase) && !type.Contains("TIME", StringComparison.OrdinalIgnoreCase)
            => dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
        DateTime dt when type.Equals("TIME", StringComparison.OrdinalIgnoreCase)
            => dt.ToString("HH:mm:ss.FFFFFFF", CultureInfo.InvariantCulture).TrimEnd('.'),
        TimeSpan ts => ts.ToString(@"hh\:mm\:ss\.FFFFFFF", CultureInfo.InvariantCulture).TrimEnd('.'),
        DateTime dt => dt.ToString("yyyy-MM-dd'T'HH:mm:ss.FFFFFFF", CultureInfo.InvariantCulture).TrimEnd('.'),
        DateTimeOffset dto => dto.ToString("o", CultureInfo.InvariantCulture),
        IFormattable f => f.ToString(null, CultureInfo.InvariantCulture),
        _ => v.ToString(),
    };

    static JsonObject Error(Exception e)
    {
        string code = "", sqlstate = "";
        if (e is SnowflakeDbException se) { code = se.ErrorCode.ToString(CultureInfo.InvariantCulture); sqlstate = se.SqlState ?? ""; }
        else { var m = Regex.Match(e.Message, @"\b(\d{6})\b"); if (m.Success) code = m.Groups[1].Value; }
        var msg = e.Message.Split('\n')[0];
        return new JsonObject { ["code"] = code, ["sqlstate"] = sqlstate, ["message"] = msg.Length > 500 ? msg[..500] : msg };
    }

    static DbCommand Command(DbConnection c, string sql, JsonArray? ps)
    {
        var cmd = c.CreateCommand();
        cmd.CommandText = sql;
        if (ps != null)
            for (int i = 0; i < ps.Count; i++)
            {
                var p = cmd.CreateParameter();
                p.ParameterName = (i + 1).ToString(CultureInfo.InvariantCulture);
                p.Value = ps[i]?.GetValue<string>();
                p.DbType = DbType.String;
                cmd.Parameters.Add(p);
            }
        return cmd;
    }

    static (JsonArray cols, JsonArray types, JsonArray rows) Fetch(DbDataReader rd)
    {
        var cols = new JsonArray(); var types = new JsonArray(); var rows = new JsonArray();
        for (int i = 0; i < rd.FieldCount; i++) { cols.Add(rd.GetName(i)); types.Add(rd.GetDataTypeName(i)); }
        while (rd.Read())
        {
            var row = new JsonArray();
            for (int i = 0; i < rd.FieldCount; i++) row.Add(Render(rd.GetValue(i), rd.GetDataTypeName(i)));
            rows.Add(row);
        }
        return (cols, types, rows);
    }

    static JsonArray Rows(DbConnection c, string sql, JsonArray? ps)
    {
        using var cmd = Command(c, sql, ps);
        using var rd = cmd.ExecuteReader();
        return Fetch(rd).rows;
    }

    static bool Cancelled(Exception e) =>
        e is OperationCanceledException || e.InnerException is OperationCanceledException ||
        (e is SnowflakeDbException se && se.ErrorCode == 604) || e.Message.Contains("cancel", StringComparison.OrdinalIgnoreCase);

    static JsonObject Run(SnowflakeDbConnection conn, JsonObject a)
    {
        var r = new JsonObject { ["id"] = a["id"]?.GetValue<string>(), ["status"] = "ok", ["error"] = null };
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var action = a["action"]?.GetValue<string>();
        var sql = a["sql"]?.GetValue<string>() ?? "";
        var ps = a["params"] as JsonArray;
        try
        {
            switch (action)
            {
                case "connect":
                case "query":
                {
                    using var cmd = Command(conn, action == "connect" ? "SELECT CURRENT_VERSION()" : sql, action == "connect" ? null : ps);
                    using var rd = cmd.ExecuteReader();
                    var (cols, types, rows) = Fetch(rd);
                    r["columns"] = cols; r["types"] = types; r["rows"] = rows;
                    break;
                }
                case "execute":
                {
                    using var cmd = Command(conn, sql, ps);
                    var n = cmd.ExecuteNonQuery();
                    r["rowcount"] = n >= 0 ? n : null;
                    break;
                }
                case "cancel":
                {
                    var after = a["cancel_after_s"]?.GetValue<double>() ?? 2;
                    using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(after));
                    using var cmd = Command(conn, sql, ps);
                    try
                    {
                        using var rd = cmd.ExecuteReaderAsync(cts.Token).GetAwaiter().GetResult();
                        while (rd.Read()) { }
                        r["status"] = "ok";
                    }
                    catch (Exception e) when (Cancelled(e)) { r["status"] = "cancelled"; }
                    r["after"] = Rows(conn, "SELECT 1", null);
                    break;
                }
                case "concurrent":
                {
                    var n = a["n"]?.GetValue<int>() ?? 1;
                    var tasks = Enumerable.Range(0, n).Select(_ => Task.Run(() =>
                    {
                        using var c = Connect();
                        return Rows(c, sql, ps?.DeepClone() as JsonArray);
                    })).ToArray();
                    var ok = new List<JsonArray>(); Exception? first = null;
                    foreach (var t in tasks)
                        try { ok.Add(t.GetAwaiter().GetResult()); } catch (Exception e) { first ??= e; }
                    r["succeeded"] = ok.Count;
                    r["distinct"] = ok.Select(o => o.ToJsonString()).Distinct().Count();
                    r["rows"] = ok.Count > 0 ? ok[0] : new JsonArray();
                    if (ok.Count == 0 && first != null) { r["status"] = "error"; r["error"] = Error(first); }
                    break;
                }
                default:
                    r["status"] = "error"; r["error"] = Error(new Exception($"unknown action {action}"));
                    break;
            }
        }
        catch (Exception e) { r["status"] = "error"; r["error"] = Error(e); }
        r["elapsed_ms"] = sw.ElapsedMilliseconds;
        return r;
    }

    static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--version") { Console.WriteLine(Version()); return 0; }
        if (args.Length != 2) { Console.Error.WriteLine("usage: Client <actions.json> <results.json>"); return 2; }
        var input = JsonNode.Parse(File.ReadAllText(args[0]))!.AsObject();
        var results = new JsonArray();
        SnowflakeDbConnection? conn = null;
        foreach (var node in input["actions"]!.AsArray())
        {
            var a = node!.AsObject();
            if (conn == null && a["action"]?.GetValue<string>() != "concurrent")
            {
                try { conn = Connect(); }
                catch (Exception e)
                {
                    results.Add(new JsonObject { ["id"] = a["id"]?.GetValue<string>(), ["status"] = "error", ["error"] = Error(e), ["elapsed_ms"] = 0 });
                    WriteResults(args[1], results);
                    continue;
                }
            }
            results.Add(Run(conn!, a));
            WriteResults(args[1], results);  // as each action finishes: a crash keeps the steps before it
        }
        conn?.Close();
        WriteResults(args[1], results);
        return 0;
    }

    // The results file, replaced whole: a temp file in the same folder, then a rename, so a reader never sees
    // half a file and a crash leaves the results written so far. File.WriteAllText keeps the umask's 0644.
    static void WriteResults(string path, JsonArray results)
    {
        var full = Path.GetFullPath(path);
        var tmp = Path.Combine(Path.GetDirectoryName(full)!, $".out-{Environment.ProcessId}.json");
        File.WriteAllText(tmp, new JsonObject { ["driver"] = Version(), ["results"] = JsonNode.Parse(results.ToJsonString()) }.ToJsonString());
        File.Move(tmp, full, overwrite: true);
    }
}
