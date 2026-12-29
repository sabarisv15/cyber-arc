//! Resolves the product identity from the build-time environment into compile-time literals for
//! `src/product.rs` (`env!` + `concat!` need literals, which `option_env!` cannot give).
//!
//! `ARCNAVE_PRODUCT_ID` (default `in.arcnave.desktop`) and `ARCNAVE_APP_NAME` (default `ArcNave`)
//! let one source tree build ArcNave and Cyber-Arc with separate app IDs, data folders,
//! single-instance locks and URL schemes.

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=ARCNAVE_PRODUCT_ID");
    println!("cargo:rerun-if-env-changed=ARCNAVE_APP_NAME");

    let id = setting("ARCNAVE_PRODUCT_ID", "in.arcnave.desktop");
    // Reverse-DNS: the Windows AppUserModelID, the macOS bundle ID and a folder name.
    let id_ok = id.len() <= 100
        && id.split('.').count() >= 2
        && id.split('.').all(|part| {
            !part.is_empty()
                && part.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
                && !part.starts_with('-')
        });
    assert!(id_ok, "ARCNAVE_PRODUCT_ID must be a reverse-DNS ID such as in.arcnave.desktop, got {id:?}");

    let name = setting("ARCNAVE_APP_NAME", "ArcNave");
    // A window title, a shortcut name and a folder name on every OS.
    let name_ok = name.len() <= 40
        && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == ' ')
        && name.starts_with(|c: char| c.is_ascii_alphabetic())
        && !name.ends_with(' ');
    assert!(name_ok, "ARCNAVE_APP_NAME must be letters, digits, spaces and hyphens, got {name:?}");

    // RFC 3986 scheme: a letter, then letters, digits, `+`, `-` or `.`.
    let scheme: String = name
        .chars()
        .map(|c| if c == ' ' { '-' } else { c.to_ascii_lowercase() })
        .collect();

    println!("cargo:rustc-env=ARCNAVE_PRODUCT_ID_RESOLVED={id}");
    println!("cargo:rustc-env=ARCNAVE_APP_NAME_RESOLVED={name}");
    println!("cargo:rustc-env=ARCNAVE_URL_SCHEME_RESOLVED={scheme}");

    // The per-user data folder. ArcNave keeps the name its installs already use, so an upgrade
    // keeps its sessions; every other product gets a folder of its own, named by its ID.
    let data = if id == "in.arcnave.desktop" { "rune-opencode" } else { id.as_str() };
    println!("cargo:rustc-env=ARCNAVE_DATA_ID_RESOLVED={data}");
}

fn setting(key: &str, default: &str) -> String {
    std::env::var(key)
        .ok()
        .map(|v| v.trim().to_owned())
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| default.to_owned())
}
