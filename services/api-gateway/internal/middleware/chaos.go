package middleware

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"math/rand"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"
	"github.com/rs/zerolog"
)

const (
	// ChaosHeader is the request header that selects the faults to inject.
	ChaosHeader = "X-Otter-Chaos"
	// ChaosInjectedHeader is set on responses that had a fault injected.
	ChaosInjectedHeader = "X-Otter-Chaos-Injected"

	// MaxChaosLatency caps latency=<ms> well inside the server's 15s read
	// timeout so delayed requests can still read their bodies and respond.
	MaxChaosLatency = 10 * time.Second
	// maxChaosHeaderLen bounds the header we parse and log.
	maxChaosHeaderLen = 256

	defaultJitterStatus = http.StatusServiceUnavailable
)

var chaosFaultsTotal = promauto.NewCounterVec(
	prometheus.CounterOpts{
		Namespace: "api_gateway",
		Name:      "chaos_faults_injected_total",
		Help:      "Total number of faults injected by the X-Otter-Chaos middleware.",
	},
	[]string{"mode", "path"},
)

// ChaosConfig configures the fault-injection middleware.
type ChaosConfig struct {
	// Enabled turns the middleware on (CHAOS_ENABLED=true).
	Enabled bool
	// Env is the deployment environment (ENV). "production" hard-disables chaos.
	Env    string
	Logger zerolog.Logger
	// Rand returns a float in [0,1); defaults to math/rand.Float64.
	Rand func() float64
}

// ChaosActive reports whether chaos injection is allowed for this config.
func ChaosActive(cfg ChaosConfig) bool {
	return cfg.Enabled && !strings.EqualFold(strings.TrimSpace(cfg.Env), "production")
}

// chaosSpec is a parsed X-Otter-Chaos header.
type chaosSpec struct {
	latency   time.Duration
	status    int
	drop      bool
	jitterPct float64
	hasJitter bool
}

// parseChaosHeader parses a comma-separated list of directives:
// latency=<ms>, error=<status>, drop, jitter=<pct>.
func parseChaosHeader(value string) (chaosSpec, error) {
	var spec chaosSpec
	if len(value) > maxChaosHeaderLen {
		return chaosSpec{}, fmt.Errorf("header longer than %d bytes", maxChaosHeaderLen)
	}
	for _, raw := range strings.Split(value, ",") {
		token := strings.TrimSpace(raw)
		if token == "" {
			continue
		}
		key, val, hasVal := strings.Cut(token, "=")
		key = strings.ToLower(strings.TrimSpace(key))
		val = strings.TrimSpace(val)

		switch key {
		case "latency":
			ms, err := strconv.Atoi(val)
			if !hasVal || err != nil || ms < 0 {
				return chaosSpec{}, fmt.Errorf("invalid latency %q: want non-negative milliseconds", val)
			}
			spec.latency = time.Duration(ms) * time.Millisecond
			if spec.latency > MaxChaosLatency {
				spec.latency = MaxChaosLatency
			}
		case "error":
			status, err := strconv.Atoi(val)
			if !hasVal || err != nil || status < 400 || status > 599 {
				return chaosSpec{}, fmt.Errorf("invalid error status %q: want 400-599", val)
			}
			spec.status = status
		case "drop":
			if hasVal {
				return chaosSpec{}, errors.New("drop takes no value")
			}
			spec.drop = true
		case "jitter":
			pct, err := strconv.ParseFloat(strings.TrimSuffix(val, "%"), 64)
			if !hasVal || err != nil || math.IsNaN(pct) || pct < 0 || pct > 100 {
				return chaosSpec{}, fmt.Errorf("invalid jitter %q: want 0-100", val)
			}
			spec.jitterPct = pct
			spec.hasJitter = true
		default:
			return chaosSpec{}, fmt.Errorf("unknown chaos mode %q", key)
		}
	}
	if spec.latency == 0 && spec.status == 0 && !spec.drop && !spec.hasJitter {
		return chaosSpec{}, errors.New("no chaos modes specified")
	}
	return spec, nil
}

// Chaos returns middleware that injects faults into requests carrying the
// X-Otter-Chaos header. It is a no-op unless cfg.Enabled is true and cfg.Env is
// not "production".
//
// latency is applied first. Without jitter, error and drop always fire. With
// jitter=<pct>, the request fails with probability pct/100 using drop, the
// error=<status> code, or 503 by default.
func Chaos(cfg ChaosConfig) func(http.Handler) http.Handler {
	if !ChaosActive(cfg) {
		return func(next http.Handler) http.Handler { return next }
	}
	rnd := cfg.Rand
	if rnd == nil {
		rnd = rand.Float64
	}
	logger := cfg.Logger.With().Str("component", "chaos").Logger()

	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			header := r.Header.Get(ChaosHeader)
			if header == "" {
				next.ServeHTTP(w, r)
				return
			}
			if len(header) > maxChaosHeaderLen {
				header = header[:maxChaosHeaderLen]
			}

			path := normalizePath(r.URL.Path)
			event := func(mode string) *zerolog.Event {
				return logger.Warn().
					Str("request_id", GetRequestID(r.Context())).
					Str("method", r.Method).
					Str("path", r.URL.Path).
					Str("chaos_header", header).
					Str("chaos_mode", mode)
			}

			spec, err := parseChaosHeader(r.Header.Get(ChaosHeader))
			if err != nil {
				event("invalid").Err(err).Msg("ignoring invalid chaos header")
				next.ServeHTTP(w, r)
				return
			}

			if spec.latency > 0 {
				chaosFaultsTotal.WithLabelValues("latency", path).Inc()
				event("latency").Int64("latency_ms", spec.latency.Milliseconds()).Msg("chaos fault injected")
				timer := time.NewTimer(spec.latency)
				select {
				case <-timer.C:
				case <-r.Context().Done():
					timer.Stop()
					return
				}
				w.Header().Set(ChaosInjectedHeader, "latency="+strconv.FormatInt(spec.latency.Milliseconds(), 10))
			}

			mode := ""
			switch {
			case spec.hasJitter:
				if rnd()*100 < spec.jitterPct {
					mode = "jitter"
				}
			case spec.drop:
				mode = "drop"
			case spec.status != 0:
				mode = "error"
			}
			if mode == "" {
				next.ServeHTTP(w, r)
				return
			}

			chaosFaultsTotal.WithLabelValues(mode, path).Inc()
			if spec.drop {
				event(mode).Msg("chaos fault injected: dropping connection")
				dropConnection(w)
				return
			}

			status := spec.status
			if status == 0 {
				status = defaultJitterStatus
			}
			event(mode).Int("status", status).Msg("chaos fault injected")
			w.Header().Add(ChaosInjectedHeader, mode+"="+strconv.Itoa(status))
			w.Header().Set("Content-Type", "application/json")
			w.Header().Set("Cache-Control", "no-store")
			w.WriteHeader(status)
			json.NewEncoder(w).Encode(map[string]interface{}{
				"error":  "chaos fault injected",
				"status": status,
			})
		})
	}
}

// dropConnection closes the client connection without writing a response.
func dropConnection(w http.ResponseWriter) {
	conn, _, err := http.NewResponseController(w).Hijack()
	if err == nil {
		conn.Close()
		return
	}
	// Hijacking is unsupported (e.g. HTTP/2); abort the handler so net/http
	// resets the stream instead of sending a response.
	panic(http.ErrAbortHandler)
}
