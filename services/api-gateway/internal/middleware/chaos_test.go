package middleware

import (
	"bytes"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus/testutil"
	"github.com/rs/zerolog"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func chaosHandler(cfg ChaosConfig) (http.Handler, *bool) {
	called := false
	h := Chaos(cfg)(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		called = true
		w.WriteHeader(http.StatusOK)
	}))
	return h, &called
}

func chaosRequest(h http.Handler, header string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, "/api/v1/files/123", nil)
	if header != "" {
		req.Header.Set(ChaosHeader, header)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestParseChaosHeader(t *testing.T) {
	spec, err := parseChaosHeader("latency=150, error=502")
	require.NoError(t, err)
	assert.Equal(t, 150*time.Millisecond, spec.latency)
	assert.Equal(t, 502, spec.status)

	spec, err = parseChaosHeader("drop")
	require.NoError(t, err)
	assert.True(t, spec.drop)

	spec, err = parseChaosHeader("jitter=25%")
	require.NoError(t, err)
	assert.True(t, spec.hasJitter)
	assert.Equal(t, 25.0, spec.jitterPct)

	spec, err = parseChaosHeader("latency=999999")
	require.NoError(t, err)
	assert.Equal(t, MaxChaosLatency, spec.latency)

	for _, bad := range []string{"", "latency=abc", "latency=-1", "error=200", "error=600", "drop=1", "jitter=101", "jitter=NaN", "explode", "latency=1" + strings.Repeat(",latency=1", 100)} {
		_, err := parseChaosHeader(bad)
		assert.Error(t, err, "header %q should be rejected", bad)
	}
}

func TestChaos_DisabledByDefault(t *testing.T) {
	h, called := chaosHandler(ChaosConfig{Enabled: false, Logger: zerolog.Nop()})
	rec := chaosRequest(h, "error=500")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.True(t, *called)
}

func TestChaos_HardDisabledInProduction(t *testing.T) {
	for _, env := range []string{"production", "Production", " production "} {
		cfg := ChaosConfig{Enabled: true, Env: env, Logger: zerolog.Nop()}
		assert.False(t, ChaosActive(cfg))
		h, called := chaosHandler(cfg)
		rec := chaosRequest(h, "error=500")
		assert.Equal(t, http.StatusOK, rec.Code, "env %q", env)
		assert.True(t, *called)
	}
}

func TestChaos_NoHeaderPassesThrough(t *testing.T) {
	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop()})
	rec := chaosRequest(h, "")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.True(t, *called)
}

func TestChaos_InvalidHeaderPassesThrough(t *testing.T) {
	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop()})
	rec := chaosRequest(h, "error=abc")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.True(t, *called)
}

func TestChaos_ErrorModeLogsAndCounts(t *testing.T) {
	var logs bytes.Buffer
	before := testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("error", "/api/v1/files"))

	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.New(&logs)})
	rec := chaosRequest(h, "error=503")

	assert.Equal(t, http.StatusServiceUnavailable, rec.Code)
	assert.False(t, *called)
	assert.Equal(t, "error=503", rec.Header().Get(ChaosInjectedHeader))
	assert.Equal(t, "no-store", rec.Header().Get("Cache-Control"))
	assert.Contains(t, rec.Body.String(), "chaos fault injected")
	assert.Equal(t, before+1, testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("error", "/api/v1/files")))
	assert.Contains(t, logs.String(), `"chaos_mode":"error"`)
	assert.Contains(t, logs.String(), `"status":503`)
}

func TestChaos_LatencyMode(t *testing.T) {
	before := testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("latency", "/api/v1/files"))
	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop()})

	start := time.Now()
	rec := chaosRequest(h, "latency=50")

	assert.GreaterOrEqual(t, time.Since(start), 50*time.Millisecond)
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.True(t, *called)
	assert.Equal(t, "latency=50", rec.Header().Get(ChaosInjectedHeader))
	assert.Equal(t, before+1, testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("latency", "/api/v1/files")))
}

func TestChaos_LatencyThenError(t *testing.T) {
	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop()})
	rec := chaosRequest(h, "latency=10,error=504")
	assert.Equal(t, http.StatusGatewayTimeout, rec.Code)
	assert.False(t, *called)
	assert.Equal(t, []string{"latency=10", "error=504"}, rec.Header().Values(ChaosInjectedHeader))
}

func TestChaos_Jitter(t *testing.T) {
	roll := 0.0
	cfg := ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop(), Rand: func() float64 { return roll }}

	// Roll below the threshold: request fails with the default 503.
	roll = 0.10
	before := testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("jitter", "/api/v1/files"))
	h, called := chaosHandler(cfg)
	rec := chaosRequest(h, "jitter=25")
	assert.Equal(t, http.StatusServiceUnavailable, rec.Code)
	assert.False(t, *called)
	assert.Equal(t, before+1, testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("jitter", "/api/v1/files")))

	// Jitter uses the error=<status> code when given.
	h, _ = chaosHandler(cfg)
	rec = chaosRequest(h, "jitter=25,error=500")
	assert.Equal(t, http.StatusInternalServerError, rec.Code)

	// Roll above the threshold: request passes through untouched.
	roll = 0.90
	h, called = chaosHandler(cfg)
	rec = chaosRequest(h, "jitter=25,error=500")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.True(t, *called)
}

func TestChaos_DropClosesConnection(t *testing.T) {
	before := testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("drop", "/api/v1/files"))
	h, called := chaosHandler(ChaosConfig{Enabled: true, Env: "development", Logger: zerolog.Nop()})
	srv := httptest.NewServer(h)
	defer srv.Close()

	req, err := http.NewRequest(http.MethodGet, srv.URL+"/api/v1/files/123", nil)
	require.NoError(t, err)
	req.Header.Set(ChaosHeader, "drop")

	resp, err := http.DefaultClient.Do(req)
	if resp != nil {
		io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
	}
	assert.Error(t, err, "client should see the connection closed")
	assert.False(t, *called)
	assert.Equal(t, before+1, testutil.ToFloat64(chaosFaultsTotal.WithLabelValues("drop", "/api/v1/files")))
}
