package middleware

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/rs/zerolog"
)

func TestLogger_RedactsQueryValues(t *testing.T) {
	var buf bytes.Buffer
	handler := Logger(zerolog.New(&buf))(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodGet,
		"/api/v1/documents?title=Confidential+Merger+Plan&owner_id=11111111-2222-3333-4444-555555555555&sort=title", nil)
	handler.ServeHTTP(httptest.NewRecorder(), req)

	line := buf.String()
	for _, secret := range []string{"Confidential", "Merger", "11111111-2222"} {
		if strings.Contains(line, secret) {
			t.Fatalf("access log leaked %q: %s", secret, line)
		}
	}
	if !strings.Contains(line, `"query":"owner_id=REDACTED&sort=REDACTED&title=REDACTED"`) {
		t.Fatalf("expected redacted query keys in log, got: %s", line)
	}
	if !strings.Contains(line, `"path":"/api/v1/documents"`) {
		t.Fatalf("expected path in log, got: %s", line)
	}
}

func TestRedactQuery(t *testing.T) {
	cases := map[string]string{
		"":                "",
		"title=O%27Brien": "title=REDACTED",
		"title=a&title=b": "title=REDACTED&title=REDACTED",
		"content_type=text%2Fhtml%3B%20charset%3Dutf-8": "content_type=REDACTED",
		"title=%zz": "REDACTED",
	}
	for raw, want := range cases {
		if got := redactQuery(raw); got != want {
			t.Errorf("redactQuery(%q) = %q, want %q", raw, got, want)
		}
	}
}
