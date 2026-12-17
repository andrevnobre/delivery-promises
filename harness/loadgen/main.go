// Command loadgen is the open-loop load generator of the benchmark (protocol sections 4
// and 9; docs/workloads.md).
//
// It replays a schedule file written by the workload generator: one request per line,
// "send time in µs <TAB> JSON body". A dispatcher hands each request to a pool of
// workers at its scheduled time, whether or not earlier requests have been answered,
// and latency is measured from the scheduled time, not from when a worker got to it.
// So a slow candidate can't make the load generator send less and hide its own
// queueing ("coordinated omission").
//
//	loadgen run    --target http://127.0.0.1:8080 --schedule data/workloads/M-42/w1-0100.tsv --out r.json
//	loadgen ladder --target http://127.0.0.1:8080 --workloads data/workloads/M-42 --gate-ms 50 --out results/dir
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"sync"
	"time"

	hdrhistogram "github.com/HdrHistogram/hdrhistogram-go"
)

const (
	histMin = 1                 // µs
	histMax = 120 * 1000 * 1000 // µs: anything slower is clamped
	timeout = 30 * time.Second  // per request
)

type request struct {
	at   time.Duration // after the start of the run
	body []byte
}

func readSchedule(path string) ([]request, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var out []request
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 64<<20) // W2 batches can be long lines
	for sc.Scan() {
		line := sc.Bytes()
		tab := bytes.IndexByte(line, '\t')
		if tab < 0 {
			return nil, fmt.Errorf("%s: line %d has no tab", path, len(out)+1)
		}
		us, err := strconv.ParseInt(string(line[:tab]), 10, 64)
		if err != nil {
			return nil, fmt.Errorf("%s: line %d: %w", path, len(out)+1, err)
		}
		out = append(out, request{time.Duration(us) * time.Microsecond, append([]byte(nil), line[tab+1:]...)})
	}
	return out, sc.Err()
}

// Latency summary in µs.
type Summary struct {
	Count int64   `json:"count"`
	Mean  float64 `json:"mean"`
	P50   int64   `json:"p50"`
	P90   int64   `json:"p90"`
	P99   int64   `json:"p99"`
	P999  int64   `json:"p999"`
	Max   int64   `json:"max"`
}

func summarize(h *hdrhistogram.Histogram) Summary {
	return Summary{
		Count: h.TotalCount(), Mean: h.Mean(),
		P50: h.ValueAtQuantile(50), P90: h.ValueAtQuantile(90), P99: h.ValueAtQuantile(99),
		P999: h.ValueAtQuantile(99.9), Max: h.Max(),
	}
}

type Result struct {
	Schedule      string       `json:"schedule"`
	Target        string       `json:"target"`
	Path          string       `json:"path"`
	Speed         float64      `json:"speed"`
	OfferedRate   float64      `json:"offered_rate"` // req/s over the measured part
	AchievedRate  float64      `json:"achieved_rate"`
	Sent          int64        `json:"sent"`
	Measured      int64        `json:"measured"` // after the warm-up
	Errors        int64        `json:"errors"`   // transport errors and non-2xx, measured part
	ErrorSample   string       `json:"error_sample,omitempty"`
	Latency       Summary      `json:"latency_us"`       // from the scheduled send time
	ServiceTime   Summary      `json:"service_time_us"`  // from the actual send time: for diagnosis only
	DispatchLate  Summary      `json:"dispatch_late_us"` // how late the dispatcher handed requests out
	Histogram     string       `json:"histogram"`        // HDR, compressed and base64: latency, for merging later
	Threads       int          `json:"threads"`
	Workers       int          `json:"workers"`
	WarmupSeconds float64      `json:"warmup_seconds"`
	WallSeconds   float64      `json:"wall_seconds"`
	StartUnixUs   int64        `json:"start_unix_us"`    // when the schedule's time 0 was, on the wall clock
	Search        *SearchStats `json:"search,omitempty"` // Phase 6: from the candidate's X-Search-* headers
	ShapeTests    *Summary     `json:"shape_tests,omitempty"` // Phase 7: exact shape tests per query, from X-Shape-Tests
}

type Config struct {
	Target  string
	Path    string
	Warmup  time.Duration
	Speed   float64 // >1 compresses the schedule in time (for calibration)
	Workers int
	Limit   time.Duration // stop the schedule here; 0 = whole file
	Log     string        // if set: one CSV line per request, warm-up included
}

// SearchStats summarizes what a Phase 6 candidate reports per response (measured part,
// docs/candidate-interface.md): calls to the shop's search, bytes to and from it, and time
// spent waiting on it. A query with 0 calls was answered by the shortcut.
type SearchStats struct {
	Reported      int64   `json:"reported"` // measured responses that carried the headers
	Calls         Summary `json:"calls"`
	Bytes         Summary `json:"bytes"`
	Micros        Summary `json:"micros"`
	ShortcutShare float64 `json:"shortcut_share"`
}

type searchSample struct {
	ok                   bool
	calls, bytes, micros int64
}

func searchHeaders(h http.Header) searchSample {
	c, err1 := strconv.ParseInt(h.Get("X-Search-Calls"), 10, 64)
	b, err2 := strconv.ParseInt(h.Get("X-Search-Bytes"), 10, 64)
	m, err3 := strconv.ParseInt(h.Get("X-Search-Micros"), 10, 64)
	if err1 != nil || err2 != nil || err3 != nil || c < 0 || b < 0 || m < 0 {
		return searchSample{}
	}
	return searchSample{true, c, b, m}
}

func run(cfg Config, schedulePath string) (Result, error) {
	reqs, err := readSchedule(schedulePath)
	if err != nil {
		return Result{}, err
	}
	scale := func(d time.Duration) time.Duration { return time.Duration(float64(d) / cfg.Speed) }
	if cfg.Limit > 0 {
		n := sort.Search(len(reqs), func(i int) bool { return scale(reqs[i].at) >= cfg.Limit })
		reqs = reqs[:n]
	}
	if len(reqs) == 0 {
		return Result{}, errors.New("empty schedule")
	}
	warmup := cfg.Warmup

	transport := &http.Transport{
		MaxIdleConns:        cfg.Workers,
		MaxIdleConnsPerHost: cfg.Workers,
		MaxConnsPerHost:     cfg.Workers,
		DisableCompression:  true,
		IdleConnTimeout:     90 * time.Second,
	}
	client := &http.Client{Transport: transport, Timeout: timeout}
	url := cfg.Target + cfg.Path

	type job struct {
		scheduled time.Time
		measured  bool
		body      []byte
	}
	jobs := make(chan job, len(reqs)) // never blocks the dispatcher: queueing shows up as latency
	type sample struct {
		latency, service time.Duration
		failed           bool
		err              string
		search           searchSample
		shapes           int64 // X-Shape-Tests, -1 when absent
	}

	var (
		mu        sync.Mutex
		lat       = hdrhistogram.New(histMin, histMax, 3)
		svc       = hdrhistogram.New(histMin, histMax, 3)
		late      = hdrhistogram.New(histMin, histMax, 3)
		sCalls    = hdrhistogram.New(1, 1_000_000, 3)
		sBytes    = hdrhistogram.New(1, 1<<40, 3)
		sMicros   = hdrhistogram.New(1, histMax, 3)
		shapeHist = hdrhistogram.New(0, 1_000_000, 3)
		shapeN    int64
		sN, sZero int64
		errs      int64
		errFirst  string
		measured  int64
		wg        sync.WaitGroup
	)
	type logLine struct {
		scheduled time.Time
		latency   time.Duration
		ok        bool
	}
	var logLines []logLine
	logRequest := func(l logLine) {
		mu.Lock()
		logLines = append(logLines, l)
		mu.Unlock()
	}
	record := func(s sample) {
		mu.Lock()
		defer mu.Unlock()
		measured++
		_ = lat.RecordValue(clamp(s.latency))
		_ = svc.RecordValue(clamp(s.service))
		if s.search.ok {
			sN++
			if s.search.calls == 0 {
				sZero++
			}
			_ = sCalls.RecordValue(s.search.calls)
			_ = sBytes.RecordValue(s.search.bytes)
			_ = sMicros.RecordValue(s.search.micros)
		}
		if s.shapes >= 0 {
			shapeN++
			_ = shapeHist.RecordValue(s.shapes)
		}
		if s.failed {
			errs++
			if errFirst == "" {
				errFirst = s.err
			}
		}
	}
	for w := 0; w < cfg.Workers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := range jobs {
				sent := time.Now()
				failed, msg := false, ""
				var ss searchSample
				shapes := int64(-1)
				resp, err := client.Post(url, "application/json", bytes.NewReader(j.body))
				if err != nil {
					failed, msg = true, err.Error()
				} else {
					ss = searchHeaders(resp.Header)
					if n, err := strconv.ParseInt(resp.Header.Get("X-Shape-Tests"), 10, 64); err == nil && n >= 0 {
						shapes = n
					}
					_, _ = io.Copy(io.Discard, resp.Body)
					resp.Body.Close()
					if resp.StatusCode/100 != 2 {
						failed, msg = true, resp.Status
					}
				}
				done := time.Now()
				if j.measured {
					record(sample{done.Sub(j.scheduled), done.Sub(sent), failed, msg, ss, shapes})
				}
				if cfg.Log != "" {
					logRequest(logLine{j.scheduled, done.Sub(j.scheduled), !failed})
				}
			}
		}()
	}

	interrupt := make(chan os.Signal, 1)
	signal.Notify(interrupt, os.Interrupt) // stop sending, finish what's in flight, write results
	defer signal.Stop(interrupt)
	start := time.Now()
	sentCount := 0
dispatch:
	for _, r := range reqs {
		select {
		case <-interrupt:
			break dispatch
		default:
		}
		at := start.Add(scale(r.at))
		// Sleep most of the way, then yield until the time: sleeps alone are too coarse
		// for sub-millisecond gaps, spinning alone would eat a whole thread.
		if d := time.Until(at); d > 2*time.Millisecond {
			time.Sleep(d - time.Millisecond)
		}
		for time.Now().Before(at) {
			runtime.Gosched()
		}
		m := scale(r.at) >= scale(warmup)
		if m {
			_ = late.RecordValue(clamp(time.Since(at)))
		}
		jobs <- job{at, m, r.body}
		sentCount++
	}
	reqs = reqs[:sentCount]
	close(jobs)
	wg.Wait()
	wall := time.Since(start)

	var span time.Duration
	if len(reqs) > 0 {
		span = scale(reqs[len(reqs)-1].at) - scale(warmup)
	}
	res := Result{
		Schedule: schedulePath, Target: cfg.Target, Path: cfg.Path, Speed: cfg.Speed,
		Sent: int64(len(reqs)), Measured: measured, Errors: errs, ErrorSample: errFirst,
		Latency: summarize(lat), ServiceTime: summarize(svc), DispatchLate: summarize(late),
		Threads: runtime.GOMAXPROCS(0), Workers: cfg.Workers,
		WarmupSeconds: scale(warmup).Seconds(), WallSeconds: wall.Seconds(), StartUnixUs: start.UnixMicro(),
	}
	if shapeN > 0 {
		s := summarize(shapeHist)
		res.ShapeTests = &s
	}
	if sN > 0 {
		res.Search = &SearchStats{sN, summarize(sCalls), summarize(sBytes), summarize(sMicros), float64(sZero) / float64(sN)}
	}
	if span > 0 {
		res.OfferedRate = float64(measured) / span.Seconds()
		res.AchievedRate = float64(measured-errs) / span.Seconds()
	}
	if cfg.Log != "" {
		sort.Slice(logLines, func(i, j int) bool { return logLines[i].scheduled.Before(logLines[j].scheduled) })
		var b bytes.Buffer
		b.WriteString("scheduled_unix_us,latency_us,ok\n")
		for _, l := range logLines {
			ok := 0
			if l.ok {
				ok = 1
			}
			fmt.Fprintf(&b, "%d,%d,%d\n", l.scheduled.UnixMicro(), l.latency.Microseconds(), ok)
		}
		if err := os.WriteFile(cfg.Log, b.Bytes(), 0o644); err != nil {
			return res, err
		}
	}
	if snap, err := lat.Encode(hdrhistogram.V2CompressedEncodingCookieBase); err == nil {
		res.Histogram = string(snap)
	}
	return res, nil
}

func clamp(d time.Duration) int64 {
	us := d.Microseconds()
	if us < histMin {
		return histMin
	}
	if us > histMax {
		return histMax
	}
	return us
}

func writeJSON(path string, v any) error {
	b, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	if path == "" || path == "-" {
		_, err = os.Stdout.Write(append(b, '\n'))
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	return os.WriteFile(path, append(b, '\n'), 0o644)
}

// Workload manifest fields the load generator needs.
type manifest struct {
	WarmupUs int64 `json:"warmup_us"`
	Rates    []int `json:"rates"`
}

func readManifest(dir string) (manifest, error) {
	var m manifest
	b, err := os.ReadFile(filepath.Join(dir, "manifest.json"))
	if err != nil {
		return m, err
	}
	return m, json.Unmarshal(b, &m)
}

type Step struct {
	Rate      int      `json:"rate"`
	Runs      []string `json:"runs"`
	P99Median int64    `json:"p99_median_us"`
	Errors    int64    `json:"errors"`
	Pass      bool     `json:"pass"` // median p99 within the gate and no errors
}

type Ladder struct {
	Workloads  string `json:"workloads"`
	Target     string `json:"target"`
	GateUs     int64  `json:"gate_us"`
	Steps      []Step `json:"steps"`
	Throughput int    `json:"throughput"` // highest offered rate that passed; 0 if none
	StoppedAt  int    `json:"stopped_at,omitempty"`
}

// ladder runs every rate of the workload `reps` times and stops after the first rate
// whose median p99 is above twice the gate (protocol section 9).
func ladder(cfg Config, dir string, gate time.Duration, reps int, out string) (Ladder, error) {
	m, err := readManifest(dir)
	if err != nil {
		return Ladder{}, err
	}
	if cfg.Warmup < 0 {
		cfg.Warmup = time.Duration(m.WarmupUs) * time.Microsecond
	}
	l := Ladder{Workloads: dir, Target: cfg.Target, GateUs: gate.Microseconds()}
	for _, rate := range m.Rates {
		step := Step{Rate: rate}
		var p99s []int64
		for rep := 1; rep <= reps; rep++ {
			res, err := run(cfg, filepath.Join(dir, fmt.Sprintf("w1-%04d.tsv", rate)))
			if err != nil {
				return l, err
			}
			name := fmt.Sprintf("w1-%04d-rep%d.json", rate, rep)
			if err := writeJSON(filepath.Join(out, name), res); err != nil {
				return l, err
			}
			fmt.Fprintf(os.Stderr, "rate %4d rep %d: p50 %6.1f ms  p99 %7.1f ms  p99.9 %7.1f ms  errors %d\n",
				rate, rep, ms(res.Latency.P50), ms(res.Latency.P99), ms(res.Latency.P999), res.Errors)
			step.Runs = append(step.Runs, name)
			step.Errors += res.Errors
			p99s = append(p99s, res.Latency.P99)
			time.Sleep(5 * time.Second) // let the candidate drain between runs
		}
		sort.Slice(p99s, func(i, j int) bool { return p99s[i] < p99s[j] })
		step.P99Median = p99s[len(p99s)/2]
		step.Pass = step.P99Median <= gate.Microseconds() && step.Errors == 0
		l.Steps = append(l.Steps, step)
		if step.Pass {
			l.Throughput = rate
		}
		if step.P99Median > 2*gate.Microseconds() {
			l.StoppedAt = rate
			break
		}
	}
	return l, writeJSON(filepath.Join(out, "ladder.json"), l)
}

func ms(us int64) float64 { return float64(us) / 1000 }

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: loadgen run|ladder [flags]")
		os.Exit(2)
	}
	cmd := os.Args[1]
	fs := flag.NewFlagSet(cmd, flag.ExitOnError)
	target := fs.String("target", "http://127.0.0.1:8080", "candidate base URL")
	path := fs.String("path", "/listing", "endpoint")
	threads := fs.Int("threads", 2, "OS threads running Go code (GOMAXPROCS)")
	workers := fs.Int("workers", 256, "concurrent connections")
	warmup := fs.Duration("warmup", -1, "warm-up to discard (default: the workload manifest's, or 0 for run)")
	speed := fs.Float64("speed", 1, "compress the schedule in time by this factor (calibration only)")
	limit := fs.Duration("limit", 0, "stop after this much of the (scaled) schedule; 0 = all")
	logPath := fs.String("log", "", "run: write one CSV line per request (scheduled time, latency, ok)")
	out := fs.String("out", "-", "result file (run) or directory (ladder)")
	schedule := fs.String("schedule", "", "run: schedule file")
	workloads := fs.String("workloads", "", "ladder: workload directory")
	gate := fs.Duration("gate", 0, "ladder: p99 budget, e.g. 50ms")
	reps := fs.Int("reps", 3, "ladder: repetitions per rate")
	_ = fs.Parse(os.Args[2:])

	runtime.GOMAXPROCS(*threads)
	cfg := Config{Target: *target, Path: *path, Warmup: *warmup, Speed: *speed, Workers: *workers, Limit: *limit, Log: *logPath}

	var err error
	switch cmd {
	case "run":
		if cfg.Warmup < 0 {
			cfg.Warmup = 0
			if m, e := readManifest(filepath.Dir(*schedule)); e == nil {
				cfg.Warmup = time.Duration(m.WarmupUs) * time.Microsecond
			}
		}
		var res Result
		if res, err = run(cfg, *schedule); err == nil {
			err = writeJSON(*out, res)
		}
	case "ladder":
		if *gate <= 0 || *workloads == "" || *out == "-" {
			err = errors.New("ladder needs --workloads, --gate and --out")
			break
		}
		var l Ladder
		if l, err = ladder(cfg, *workloads, *gate, *reps, *out); err == nil {
			fmt.Fprintf(os.Stderr, "throughput: %d req/s\n", l.Throughput)
		}
	default:
		err = fmt.Errorf("unknown command %q", cmd)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "loadgen:", err)
		os.Exit(1)
	}
}
