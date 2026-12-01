//! `Content-Disposition` values for downloads (RFC 6266 + RFC 5987).
//!
//! Every value carries an ASCII-only `filename="..."` fallback for legacy
//! clients and a `filename*=UTF-8''...` parameter with the exact name.

use percent_encoding::{utf8_percent_encode, AsciiSet, NON_ALPHANUMERIC};

/// Characters left unescaped in an RFC 5987 `ext-value` (`attr-char`).
const ATTR_CHAR: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'!')
    .remove(b'#')
    .remove(b'$')
    .remove(b'&')
    .remove(b'+')
    .remove(b'-')
    .remove(b'.')
    .remove(b'^')
    .remove(b'_')
    .remove(b'`')
    .remove(b'|')
    .remove(b'~');

const DEFAULT_NAME: &str = "download";

/// Build an `attachment` (save-as) disposition for `name`.
pub fn attachment(name: &str) -> String {
    build("attachment", name)
}

/// Build an `inline` (render in browser) disposition for `name`.
pub fn inline(name: &str) -> String {
    build("inline", name)
}

fn build(disposition_type: &str, name: &str) -> String {
    let name = sanitize(name);
    format!(
        "{disposition_type}; filename=\"{}\"; filename*=UTF-8''{}",
        ascii_fallback(&name),
        utf8_percent_encode(&name, ATTR_CHAR)
    )
}

/// Unicode bidi controls that can visually reorder a name (e.g. disguise
/// `.exe` as `.pdf`). Plain RTL letters are unaffected.
fn is_bidi_control(c: char) -> bool {
    matches!(
        c,
        '\u{061C}' | '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}'
    )
}

/// Drop control characters (CR/LF header injection), bidi controls and path
/// separators.
fn sanitize(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .filter(|c| !c.is_control() && !is_bidi_control(*c))
        .map(|c| if c == '/' || c == '\\' { '_' } else { c })
        .collect();
    if cleaned.trim().is_empty() {
        DEFAULT_NAME.to_string()
    } else {
        cleaned
    }
}

/// Printable ASCII only, safe inside a quoted-string: non-ASCII, `"`, `\`,
/// `;` and `%` become `_`. A stem left with nothing readable becomes
/// `download`, keeping the extension.
fn ascii_fallback(name: &str) -> String {
    let fallback: String = name
        .chars()
        .map(|c| match c {
            '"' | '\\' | ';' | '%' => '_',
            ' '..='~' => c,
            _ => '_',
        })
        .collect();
    let (stem, ext) = match fallback.rsplit_once('.') {
        Some((stem, ext)) => (stem, Some(ext)),
        None => (fallback.as_str(), None),
    };
    if stem.chars().any(|c| c.is_ascii_alphanumeric()) {
        return fallback;
    }
    match ext {
        Some(ext) if !ext.is_empty() && ext.chars().all(|c| c.is_ascii_alphanumeric()) => {
            format!("{DEFAULT_NAME}.{ext}")
        }
        _ => DEFAULT_NAME.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use percent_encoding::percent_decode_str;

    /// Split a disposition into its (`filename`, decoded `filename*`) params.
    fn parse(value: &str) -> (String, String) {
        let rest = value.strip_prefix("attachment; filename=\"").unwrap();
        let (fallback, ext) = rest.split_once("\"; filename*=UTF-8''").unwrap();
        let decoded = percent_decode_str(ext).decode_utf8().unwrap().into_owned();
        (fallback.to_string(), decoded)
    }

    fn assert_header_safe(value: &str) {
        assert!(value.is_ascii(), "header must be ASCII: {value}");
        assert!(
            !value.chars().any(|c| c.is_control()),
            "control char in {value}"
        );
        let ext = value.split("filename*=UTF-8''").nth(1).unwrap();
        assert!(
            ext.bytes()
                .all(|b| b == b'%' || b.is_ascii_alphanumeric() || b"!#$&+-.^_`|~".contains(&b)),
            "unescaped non attr-char in {ext}"
        );
    }

    fn assert_roundtrip(name: &str) -> String {
        let value = attachment(name);
        assert_header_safe(&value);
        let (fallback, decoded) = parse(&value);
        assert_eq!(decoded, name);
        fallback
    }

    #[test]
    fn plain_ascii_name_is_unchanged() {
        assert_eq!(
            attachment("report.pdf"),
            "attachment; filename=\"report.pdf\"; filename*=UTF-8''report.pdf"
        );
    }

    #[test]
    fn emoji_name() {
        let value = attachment("🦦 quarterly-report.pdf");
        assert_eq!(
            value,
            "attachment; filename=\"_ quarterly-report.pdf\"; \
             filename*=UTF-8''%F0%9F%A6%A6%20quarterly-report.pdf"
        );
        assert_roundtrip("🦦 quarterly-report.pdf");
    }

    #[test]
    fn cjk_name() {
        let value = attachment("报告.docx");
        assert_eq!(
            value,
            "attachment; filename=\"download.docx\"; filename*=UTF-8''%E6%8A%A5%E5%91%8A.docx"
        );
        assert_eq!(assert_roundtrip("报告.docx"), "download.docx");
        assert_eq!(assert_roundtrip("レポート 2026.xlsx"), "____ 2026.xlsx");
    }

    #[test]
    fn rtl_arabic_and_hebrew_names() {
        assert_eq!(assert_roundtrip("تقرير.pdf"), "download.pdf");
        assert_eq!(assert_roundtrip("דוח שנתי.pdf"), "download.pdf");
        assert_eq!(assert_roundtrip("סיכום-Q3.txt"), "_____-Q3.txt");
    }

    #[test]
    fn quotes_and_semicolons_cannot_break_out_of_params() {
        let name = "a\"b; filename=evil.exe;c\\d.txt";
        let value = attachment(name);
        assert_eq!(
            value,
            "attachment; filename=\"a_b_ filename=evil.exe_c_d.txt\"; \
             filename*=UTF-8''a%22b%3B%20filename%3Devil.exe%3Bc_d.txt"
        );
        assert_eq!(value.matches("filename=\"").count(), 1);
        assert_eq!(value.matches(';').count(), 2);
        let (_, decoded) = parse(&value);
        assert_eq!(decoded, "a\"b; filename=evil.exe;c_d.txt");
    }

    #[test]
    fn percent_in_name_is_encoded() {
        let value = attachment("100% done.txt");
        assert_eq!(
            value,
            "attachment; filename=\"100_ done.txt\"; filename*=UTF-8''100%25%20done.txt"
        );
    }

    #[test]
    fn control_chars_and_path_separators_are_stripped() {
        let value = attachment("../evil\r\nSet-Cookie: x=1.txt");
        assert_header_safe(&value);
        let (fallback, decoded) = parse(&value);
        assert_eq!(decoded, ".._evilSet-Cookie: x=1.txt");
        assert_eq!(fallback, ".._evilSet-Cookie: x=1.txt");
    }

    #[test]
    fn bidi_overrides_are_stripped() {
        let value = attachment("invoice\u{202E}fdp.exe");
        assert_header_safe(&value);
        assert_eq!(parse(&value).1, "invoicefdp.exe");
        let isolates = "\u{2066}\u{2067}\u{2068}\u{2069}\u{200E}\u{200F}\u{061C}\u{202A}\u{202B}\u{202C}\u{202D}";
        assert_eq!(parse(&attachment(&format!("a{isolates}b.txt"))).1, "ab.txt");
    }

    #[test]
    fn surrounding_whitespace_is_preserved() {
        assert_eq!(assert_roundtrip(" report .pdf "), " report .pdf ");
    }

    #[test]
    fn inline_uses_same_filename_params() {
        let name = "报告 🦦.pdf";
        assert_eq!(
            inline(name).strip_prefix("inline"),
            attachment(name).strip_prefix("attachment")
        );
    }

    #[test]
    fn empty_or_unrepresentable_names_fall_back() {
        assert_eq!(parse(&attachment("")).0, "download");
        assert_eq!(parse(&attachment("   ")).1, "download");
        assert_eq!(parse(&attachment("🦦🦦")).0, "download");
    }
}
