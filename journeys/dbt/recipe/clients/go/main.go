// A Snowflake client for the driver parity matrix: gosnowflake (Go).
//
//	client <actions.json> <results.json>
//	client --version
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
	"regexp"
	"runtime/debug"
	"strings"
	"sync"
	"time"

	sf "github.com/snowflakedb/gosnowflake/v2"
)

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
			if strings.HasPrefix(d.Path, "github.com/snowflakedb/gosnowflake") {
				return "gosnowflake " + strings.TrimPrefix(d.Version, "v")
			}
		}
	}
	return "gosnowflake unknown"
}

func openDB() (*sql.DB, error) {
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

func render(v any, dbType string) *string {
	var s string
	switch x := v.(type) {
	case nil:
		return nil
	case bool:
		s = map[bool]string{true: "true", false: "false"}[x]
	case []byte:
		if dbType == "BINARY" {
			s = hex.EncodeToString(x)
		} else {
			s = string(x)
		}
	case time.Time:
		// By the column's SQL type: Go has one time type for DATE, TIME and every TIMESTAMP.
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
		}
		rows, err := conn.QueryContext(ctx, q, args(a.Params)...)
		if err != nil {
			fail(err)
			break
		}
		if r.Columns, r.Types, r.Rows, err = fetch(rows); err != nil {
			fail(err)
		}
	case "execute":
		res, err := conn.ExecContext(ctx, a.SQL, args(a.Params)...)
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
			err = nil
			continue
		}
		results = append(results, run(db, conn, a))
	}
	if conn != nil {
		conn.Close()
	}
	if db != nil {
		db.Close()
	}
	out, _ := json.Marshal(map[string]any{"driver": version(), "results": results})
	if err := os.WriteFile(os.Args[2], out, 0o644); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
}
