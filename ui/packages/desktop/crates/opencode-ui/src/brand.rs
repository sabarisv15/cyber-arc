//! Central product brand metadata and display-name normalization for ArcNave.
//!
//! Internal wire protocol identifiers, crate names, and CLI compatibility keys remain
//! upstream (`opencode`) so the UI interoperates with stock OpenCode / Arc Harness servers
//! and merges cleanly with upstream releases. User-facing text uses these constants.

pub const NAME: &str = "ArcNave";
pub const LOWER: &str = "arcnave";
pub const DOMAIN: &str = "arcnave.in";
pub const THEME_ID: &str = "arcnave";
pub const LEGACY_THEME_ID: &str = "lagoon";

/// Replaces any ASCII case-variant of the upstream brand name (`OpenCode`, `opencode`,
/// `OPENCODE`) in user-facing display labels with [`NAME`].
pub fn display_name(raw: &str) -> String {
    const NEEDLE: &[u8] = b"opencode";
    let bytes = raw.as_bytes();
    if bytes.len() < NEEDLE.len() {
        return raw.to_owned();
    }
    let mut out = String::with_capacity(raw.len());
    let mut i = 0;
    while i < bytes.len() {
        if i + NEEDLE.len() <= bytes.len() && bytes[i..i + NEEDLE.len()].eq_ignore_ascii_case(NEEDLE) {
            out.push_str(NAME);
            i += NEEDLE.len();
        } else {
            let ch = raw[i..].chars().next().unwrap();
            out.push(ch);
            i += ch.len_utf8();
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::display_name;

    #[test]
    fn normalizes_all_ascii_cases() {
        assert_eq!(display_name("OpenCode"), "ArcNave");
        assert_eq!(display_name("opencode"), "ArcNave");
        assert_eq!(display_name("OPENCODE Zen"), "ArcNave Zen");
        assert_eq!(display_name("Local llama.cpp"), "Local llama.cpp");
    }
}
