package middleware

import (
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/google/uuid"
)

// DocumentListMaxTitleLength bounds the title filter accepted on the document list.
const DocumentListMaxTitleLength = 200

// documentSortColumns mirrors document-service's DocumentQueryRepository.COLUMNS.
var documentSortColumns = map[string]bool{
	"id": true, "title": true, "content": true, "content_type": true,
	"owner_id": true, "folder_id": true, "is_deleted": true, "is_template": true,
	"word_count": true, "version": true, "created_at": true, "updated_at": true,
}

var contentTypePattern = regexp.MustCompile(
	`^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}` +
		`(\s*;\s*[A-Za-z0-9!#$&^_.+-]{1,127}=[A-Za-z0-9!#$&^_.+-]{1,127}){0,4}$`,
)

// DocumentListQueryValidation rejects malformed filter parameters on
// GET /api/v1/documents[/] before the request is proxied to document-service.
// Sub-paths and other methods pass through untouched.
func DocumentListQueryValidation(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet &&
			(r.URL.Path == "/api/v1/documents" || r.URL.Path == "/api/v1/documents/") {
			if msg := validateDocumentListQuery(r.URL.RawQuery); msg != "" {
				writeJSONError(w, http.StatusBadRequest, msg)
				return
			}
		}
		next.ServeHTTP(w, r)
	})
}

// validateDocumentListQuery returns an error message, or "" when the query is acceptable.
// Every value of a repeated parameter is checked, since the backend may read any of them.
func validateDocumentListQuery(rawQuery string) string {
	query, err := url.ParseQuery(rawQuery)
	if err != nil {
		return "invalid query string"
	}
	for _, v := range query["sort"] {
		if !documentSortColumns[strings.ToLower(strings.TrimSpace(v))] {
			return "invalid sort"
		}
	}
	for _, v := range query["direction"] {
		d := strings.ToLower(strings.TrimSpace(v))
		if d != "asc" && d != "desc" {
			return "invalid direction"
		}
	}
	for _, name := range []string{"owner_id", "folder_id"} {
		for _, v := range query[name] {
			if _, err := uuid.Parse(v); err != nil {
				return "invalid " + name
			}
		}
	}
	for _, v := range query["title"] {
		if !utf8.ValidString(v) || utf8.RuneCountInString(v) > DocumentListMaxTitleLength ||
			strings.IndexFunc(v, unicode.IsControl) >= 0 {
			return "invalid title"
		}
	}
	for _, v := range query["content_type"] {
		if !contentTypePattern.MatchString(v) {
			return "invalid content_type"
		}
	}
	return ""
}
