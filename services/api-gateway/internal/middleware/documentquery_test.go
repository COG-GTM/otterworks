package middleware

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func newDocumentQueryHandler(reached *bool) http.Handler {
	return DocumentListQueryValidation(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		*reached = true
		w.WriteHeader(http.StatusOK)
	}))
}

func documentListURL(path string, params url.Values) string {
	return path + "?" + params.Encode()
}

func TestDocumentListQueryValidation_AllowsValidFilters(t *testing.T) {
	cases := []url.Values{
		{},
		{"title": {"Quarterly report"}},
		{"title": {"O'Brien"}},
		{"title": {`x' OR '1'='1`}},
		{"title": {`50% "off" -- ; /* */ <b>`}},
		{"title": {"Café résumé 日本語"}},
		{"title": {strings.Repeat("a", DocumentListMaxTitleLength)}},
		{"title": {""}},
		{"content_type": {"text/markdown"}},
		{"content_type": {"text/html; charset=utf-8"}},
		{"content_type": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}},
		{"sort": {"title"}, "direction": {"asc"}},
		{"sort": {" Updated_At "}, "direction": {" DESC "}},
		{"owner_id": {"aaaaaaaa-0000-4000-8000-00000000000a"}},
		{"folder_id": {"bbbbbbbb-0000-4000-8000-00000000000b"}},
		{"page": {"2"}, "size": {"10"}},
	}
	for _, path := range []string{"/api/v1/documents", "/api/v1/documents/"} {
		for _, params := range cases {
			reached := false
			rec := httptest.NewRecorder()
			newDocumentQueryHandler(&reached).ServeHTTP(rec,
				httptest.NewRequest(http.MethodGet, documentListURL(path, params), nil))
			assert.Equal(t, http.StatusOK, rec.Code, "%s %v", path, params)
			assert.True(t, reached, "%s %v", path, params)
		}
	}
}

func TestDocumentListQueryValidation_RejectsInvalidFilters(t *testing.T) {
	cases := []struct {
		params url.Values
		error  string
	}{
		{url.Values{"sort": {"id;select 1"}}, "invalid sort"},
		{url.Values{"sort": {"title; DROP TABLE documents"}}, "invalid sort"},
		{url.Values{"sort": {"password"}}, "invalid sort"},
		{url.Values{"sort": {""}}, "invalid sort"},
		{url.Values{"sort": {"title", "id;select 1"}}, "invalid sort"},
		{url.Values{"direction": {"sideways"}}, "invalid direction"},
		{url.Values{"direction": {"asc, (select 1)"}}, "invalid direction"},
		{url.Values{"owner_id": {"' OR '1'='1"}}, "invalid owner_id"},
		{url.Values{"owner_id": {""}}, "invalid owner_id"},
		{url.Values{"folder_id": {"not-a-uuid"}}, "invalid folder_id"},
		{url.Values{"title": {strings.Repeat("a", DocumentListMaxTitleLength+1)}}, "invalid title"},
		{url.Values{"title": {"report\x00"}}, "invalid title"},
		{url.Values{"title": {"line\nbreak"}}, "invalid title"},
		{url.Values{"title": {"tab\there"}}, "invalid title"},
		{url.Values{"title": {"\x7f"}}, "invalid title"},
		{url.Values{"title": {"\xff"}}, "invalid title"},
		{url.Values{"content_type": {"text/markdown' OR '1'='1"}}, "invalid content_type"},
		{url.Values{"content_type": {"text"}}, "invalid content_type"},
		{url.Values{"content_type": {"text/html; charset='utf-8' OR '1'='1"}}, "invalid content_type"},
		{url.Values{"content_type": {"text/html;"}}, "invalid content_type"},
	}
	for _, path := range []string{"/api/v1/documents", "/api/v1/documents/"} {
		for _, tc := range cases {
			reached := false
			rec := httptest.NewRecorder()
			newDocumentQueryHandler(&reached).ServeHTTP(rec,
				httptest.NewRequest(http.MethodGet, documentListURL(path, tc.params), nil))
			assert.Equal(t, http.StatusBadRequest, rec.Code, "%s %v", path, tc.params)
			assert.False(t, reached, "%s %v", path, tc.params)
			assert.Equal(t, "application/json", rec.Header().Get("Content-Type"))
			var body map[string]string
			require.NoError(t, json.NewDecoder(rec.Body).Decode(&body))
			assert.Equal(t, tc.error, body["error"], "%s %v", path, tc.params)
		}
	}
}

func TestDocumentListQueryValidation_RejectsMalformedQueryString(t *testing.T) {
	reached := false
	rec := httptest.NewRecorder()
	newDocumentQueryHandler(&reached).ServeHTTP(rec,
		httptest.NewRequest(http.MethodGet, "/api/v1/documents?title=%zz", nil))
	assert.Equal(t, http.StatusBadRequest, rec.Code)
	assert.False(t, reached)
}

func TestDocumentListQueryValidation_IgnoresOtherPathsAndMethods(t *testing.T) {
	bad := url.Values{"sort": {"id;select 1"}}
	requests := []*http.Request{
		httptest.NewRequest(http.MethodGet, documentListURL("/api/v1/documents/exports", bad), nil),
		httptest.NewRequest(http.MethodGet, documentListURL("/api/v1/documents/search", bad), nil),
		httptest.NewRequest(http.MethodGet, documentListURL("/api/v1/files", bad), nil),
		httptest.NewRequest(http.MethodPost, documentListURL("/api/v1/documents/", bad), nil),
	}
	for _, req := range requests {
		reached := false
		rec := httptest.NewRecorder()
		newDocumentQueryHandler(&reached).ServeHTTP(rec, req)
		assert.Equal(t, http.StatusOK, rec.Code, "%s %s", req.Method, req.URL)
		assert.True(t, reached, "%s %s", req.Method, req.URL)
	}
}
