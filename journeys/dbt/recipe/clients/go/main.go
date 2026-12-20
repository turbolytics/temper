// A Snowflake or Trino client for the driver parity matrices: gosnowflake or trino-go-client (Go).
//
//	client <actions.json> <results.json>
//	client --version
//	client --driver trino <actions.json> <results.json>
//
// With --driver trino it connects with TRINO_HOST, TRINO_PORT, TRINO_USER, TRINO_CATALOG and
// TRINO_SCHEMA over plain HTTP, as the runner sets them for the Starburst drivers matrix.
//
// It does what a user's code does with the driver and nothing more: values are rendered from
// exactly what gosnowflake returns through database/sql. The protocol is in
// docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. Credentials come from the
// environment and are never written anywhere.
package main

import (
	"context"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"runtime/debug"
	"strings"
	"sync"
	"time"

	sf "github.com/snowflakedb/gosnowflake/v2"
	"github.com/trinodb/trino-go-client/trino"
)

// trinoMode: --driver trino, the Starburst drivers matrix.
var trinoMode bool

// tx: the transaction begin opened through database/sql, until rollback. Statements run inside it while
// it is open: a transaction through the driver's own API, never START TRANSACTION sent as SQL.
var tx *sql.Tx

// querier is a connection or the open transaction.
type querier interface {
	QueryContext(ctx context.Context, query string, args ...any) (*sql.Rows, error)
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
}

func on(conn *sql.Conn) querier {
	if tx != nil {
		return tx
	}
	return conn
}

type action struct {
	ID           string   `json:"id"`
	Action       string   `json:"action"`
	SQL          string   `json:"sql"`
	Params       []string `json:"params"`
	CancelAfterS float64  `json:"cancel_after_s"`
	N            int      `json:"n"`
}

type errInfo struct {
	Code     string `json:"code"`
	SQLState string `json:"sqlstate"`
	Message  string `json:"message"`
}

type result struct {
	ID        string      `json:"id"`
	Status    string      `json:"status"`
	ElapsedMS int64       `json:"elapsed_ms"`
	Error     *errInfo    `json:"error"`
	Columns   []string    `json:"columns,omitempty"`
	Types     []string    `json:"types,omitempty"`
	Rows      [][]*string `json:"rows,omitempty"`
	RowCount  *int64      `json:"rowcount,omitempty"`
	After     [][]*string `json:"after,omitempty"`
	Succeeded *int        `json:"succeeded,omitempty"`
	Distinct  *int        `json:"distinct,omitempty"`
}

func version() string {
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, d := range info.Deps {
			if trinoMode {
				if d.Path == "github.com/trinodb/trino-go-client" {
					return "trino-go-client " + d.Version
				}
				continue
			}
			if strings.HasPrefix(d.Path, "github.com/snowflakedb/gosnowflake") {
				return "gosnowflake " + strings.TrimPrefix(d.Version, "v")
			}
		}
	}
	if trinoMode {
		return "trino-go-client unknown"
	}
	return "gosnowflake unknown"
}

func openDB() (*sql.DB, error) {
	if trinoMode {
		return sql.Open("trino", fmt.Sprintf("http://%s@%s:%s?catalog=%s&schema=%s", os.Getenv("TRINO_USER"),
			os.Getenv("TRINO_HOST"), os.Getenv("TRINO_PORT"), os.Getenv("TRINO_CATALOG"), os.Getenv("TRINO_SCHEMA")))
	}
	cfg := &sf.Config{
		Account: os.Getenv("SNOWFLAKE_ACCOUNT"), User: os.Getenv("SNOWFLAKE_USER"),
		Password: os.Getenv("SNOWFLAKE_PASSWORD"), Role: os.Getenv("SNOWFLAKE_ROLE"),
		Warehouse: os.Getenv("SNOWFLAKE_WAREHOUSE"), Database: os.Getenv("SNOWFLAKE_DATABASE"), Schema: "PUBLIC",
	}
	dsn, err := sf.DSN(cfg)
	if err != nil {
		return nil, err
	}
	return sql.Open("snowflake", dsn)
}

var codeRe = regexp.MustCompile(`\b(\d{6})\b`)

func errorOf(err error) *errInfo {
	var te *trino.ErrTrino
	if errors.As(err, &te) {
		return &errInfo{Code: fmt.Sprint(te.ErrorCode), SQLState: te.ErrorName, Message: firstLine(te.Message)}
	}
	var se *sf.SnowflakeError
	if errors.As(err, &se) {
		return &errInfo{Code: fmt.Sprint(se.Number), SQLState: se.SQLState, Message: firstLine(se.Message)}
	}
	code := ""
	if m := codeRe.FindStringSubmatch(err.Error()); m != nil {
		code = m[1]
	}
	return &errInfo{Code: code, Message: firstLine(err.Error())}
}

func firstLine(s string) string {
	s = strings.SplitN(s, "\n", 2)[0]
	if len(s) > 500 {
		return s[:500]
	}
	return s
}

// plain: a Trino ARRAY, MAP or ROW as JSON can hold it, every leaf rendered by the protocol's rule.
func plain(v any) any {
	switch x := v.(type) {
	case nil, bool, string, int, int8, int16, int32, int64, float32, float64:
		return x
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = plain(e)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = plain(e)
		}
		return out
	case trino.Row:
		if !x.Valid {
			return nil
		}
		out := make(map[string]any, x.Len())
		for i := 0; i < x.Len(); i++ {
			out[x.Name(i)] = plain(x.Value(i))
		}
		return out
	default:
		return *render(x, "")
	}
}

func render(v any, dbType string) *string {
	var s string
	upper := strings.ToUpper(dbType)
	switch x := v.(type) {
	case nil:
		return nil
	case trino.Row:
		if !x.Valid {
			return nil
		}
		b, _ := json.Marshal(plain(x))
		s = string(b)
	case []any, map[string]any:
		b, _ := json.Marshal(plain(x))
		s = string(b)
	case bool:
		s = map[bool]string{true: "true", false: "false"}[x]
	case []byte:
		if dbType == "BINARY" || upper == "VARBINARY" {
			s = hex.EncodeToString(x)
		} else {
			s = string(x)
		}
	case time.Time:
		// By the column's SQL type: Go has one time type for DATE, TIME and every TIMESTAMP.
		switch {
		case trinoMode && upper == "DATE":
			s = x.Format("2006-01-02")
		case trinoMode && strings.HasPrefix(upper, "TIME") && !strings.HasPrefix(upper, "TIMESTAMP") && !strings.Contains(upper, "TIME ZONE"):
			s = x.Format("15:04:05.999999999")
		case trinoMode && strings.HasPrefix(upper, "TIMESTAMP") && !strings.Contains(upper, "TIME ZONE"):
			s = x.Format("2006-01-02T15:04:05.999999999")
		case trinoMode:
			s = x.Format(time.RFC3339Nano)
		}
		if trinoMode {
			break
		}
		switch dbType {
		case "DATE":
			s = x.Format("2006-01-02")
		case "TIME":
			s = x.Format("15:04:05.999999999")
		case "TIMESTAMP_NTZ":
			s = x.Format("2006-01-02T15:04:05.999999999")
		default:
			s = x.Format(time.RFC3339Nano)
		}
	default:
		s = fmt.Sprint(x)
	}
	return &s
}

func args(params []string) []any {
	out := make([]any, len(params))
	for i, p := range params {
		out[i] = p
	}
	return out
}

func fetch(rows *sql.Rows) ([]string, []string, [][]*string, error) {
	defer rows.Close()
	cols, err := rows.Columns()
	if err != nil {
		return nil, nil, nil, err
	}
	cts, _ := rows.ColumnTypes()
	types := make([]string, len(cts))
	for i, ct := range cts {
		types[i] = ct.DatabaseTypeName()
	}
	var out [][]*string
	for rows.Next() {
		vals := make([]any, len(cols))
		ptrs := make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rows.Scan(ptrs...); err != nil {
			return nil, nil, nil, err
		}
		row := make([]*string, len(cols))
		for i, v := range vals {
			row[i] = render(v, types[i])
		}
		out = append(out, row)
	}
	return cols, types, out, rows.Err()
}

func run(db *sql.DB, conn *sql.Conn, a action) result {
	r := result{ID: a.ID, Status: "ok"}
	t0 := time.Now()
	ctx := context.Background()
	fail := func(err error) { r.Status, r.Error = "error", errorOf(err) }
	switch a.Action {
	case "connect", "query":
		q := a.SQL
		if a.Action == "connect" {
			q = "SELECT CURRENT_VERSION()"
			if trinoMode {
				q = "SELECT version()"
			}
		}
		rows, err := on(conn).QueryContext(ctx, q, args(a.Params)...)
		if err != nil {
			fail(err)
			break
		}
		if r.Columns, r.Types, r.Rows, err = fetch(rows); err != nil {
			fail(err)
		}
	case "begin":
		t, err := conn.BeginTx(ctx, nil)
		if err != nil {
			fail(err)
			break
		}
		tx = t
	case "rollback":
		if tx == nil {
			fail(errors.New("no transaction to roll back"))
			break
		}
		err := tx.Rollback()
		tx = nil
		if err != nil {
			fail(err)
		}
	case "execute":
		res, err := on(conn).ExecContext(ctx, a.SQL, args(a.Params)...)
		if err != nil {
			fail(err)
			break
		}
		if n, err := res.RowsAffected(); err == nil {
			r.RowCount = &n
		}
	case "cancel":
		cctx, cancel := context.WithCancel(ctx)
		after := a.CancelAfterS
		if after == 0 {
			after = 2
		}
		go func() { time.Sleep(time.Duration(after * float64(time.Second))); cancel() }()
		rows, err := conn.QueryContext(cctx, a.SQL, args(a.Params)...)
		if err == nil {
			_, _, _, err = fetch(rows)
		}
		switch {
		case err == nil:
			r.Status = "ok"
		case errors.Is(err, context.Canceled) || strings.Contains(strings.ToLower(err.Error()), "cancel"):
			r.Status = "cancelled"
		default:
			fail(err)
		}
		if rows, err := conn.QueryContext(ctx, "SELECT 1"); err == nil {
			_, _, r.After, _ = fetch(rows)
		}
	case "concurrent":
		n := a.N
		if n == 0 {
			n = 1
		}
		db.SetMaxOpenConns(n + 1)
		var mu sync.Mutex
		var ok [][][]*string
		var firstErr error
		var wg sync.WaitGroup
		for i := 0; i < n; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				rows, err := db.QueryContext(ctx, a.SQL, args(a.Params)...)
				var got [][]*string
				if err == nil {
					_, _, got, err = fetch(rows)
				}
				mu.Lock()
				defer mu.Unlock()
				if err != nil {
					if firstErr == nil {
						firstErr = err
					}
					return
				}
				ok = append(ok, got)
			}()
		}
		wg.Wait()
		seen := map[string]bool{}
		for _, o := range ok {
			b, _ := json.Marshal(o)
			seen[string(b)] = true
		}
		succeeded, distinct := len(ok), len(seen)
		r.Succeeded, r.Distinct = &succeeded, &distinct
		if len(ok) > 0 {
			r.Rows = ok[0]
		} else if firstErr != nil {
			fail(firstErr)
		}
	default:
		fail(fmt.Errorf("unknown action %q", a.Action))
	}
	r.ElapsedMS = time.Since(t0).Milliseconds()
	return r
}

func main() {
	if len(os.Args) > 2 && os.Args[1] == "--driver" {
		trinoMode = os.Args[2] == "trino"
		os.Args = append(os.Args[:1], os.Args[3:]...)
	}
	if len(os.Args) > 1 && os.Args[1] == "--version" {
		fmt.Println(version())
		return
	}
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: client <actions.json> <results.json>")
		os.Exit(2)
	}
	raw, err := os.ReadFile(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	var in struct {
		Actions []action `json:"actions"`
	}
	if err := json.Unmarshal(raw, &in); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	db, err := openDB()
	var results []result
	var conn *sql.Conn
	for _, a := range in.Actions {
		if err == nil && conn == nil && a.Action != "concurrent" {
			conn, err = db.Conn(context.Background())
			if err == nil {
				err = conn.PingContext(context.Background())
				if err != nil {
					conn.Close()
					conn = nil
				}
			}
		}
		if err != nil && a.Action != "concurrent" {
			results = append(results, result{ID: a.ID, Status: "error", Error: errorOf(err)})
			writeResults(os.Args[2], results)
			err = nil
			continue
		}
		results = append(results, run(db, conn, a))
		writeResults(os.Args[2], results) // as each action finishes: a crash keeps the steps before it
	}
	if conn != nil {
		conn.Close()
	}
	if db != nil {
		db.Close()
	}
	writeResults(os.Args[2], results)
}

// writeResults replaces the results file whole: a temp file in the same folder, then a rename, so a reader
// never sees half a file and a crash leaves the results written so far.
func writeResults(path string, results []result) {
	if results == nil {
		results = []result{}
	}
	out, _ := json.Marshal(map[string]any{"driver": version(), "results": results})
	f, err := os.CreateTemp(filepath.Dir(path), ".out-*")
	if err == nil {
		// CreateTemp makes it 0600: the worker reads it as another user, so it gets the 0644 a plain write gave.
		if err = f.Chmod(0o644); err == nil {
			_, err = f.Write(out)
		}
		if cerr := f.Close(); err == nil {
			err = cerr
		}
	}
	if err == nil {
		err = os.Rename(f.Name(), path)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
}
