//! Atomic sibling-file writes for saving raw tool output without the `tempfile` crate.

use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static SAVE_SEQ: AtomicU64 = AtomicU64::new(0);

struct UnlinkGuard {
    path: PathBuf,
    armed: bool,
}

impl Drop for UnlinkGuard {
    fn drop(&mut self) {
        if self.armed {
            std::fs::remove_file(&self.path).ok();
        }
    }
}

fn create_sibling_temp(dir: &Path) -> io::Result<(UnlinkGuard, File)> {
    let pid = std::process::id();
    let mut opts = OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt as _;
        opts.mode(0o600);
    }
    for _ in 0..64 {
        let seq = SAVE_SEQ.fetch_add(1, Ordering::Relaxed);
        let path = dir.join(format!(".opencode-output-{pid}-{seq}.tmp"));
        match opts.open(&path) {
            Ok(file) => return Ok((UnlinkGuard { path, armed: true }, file)),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    }
    Err(io::Error::new(
        io::ErrorKind::AlreadyExists,
        "failed to allocate unique sibling temp file",
    ))
}

fn write_and_sync(mut file: File, bytes: &[u8]) -> io::Result<()> {
    file.write_all(bytes)?;
    file.sync_all()
}

/// Atomically writes `bytes` to `path` via an exclusive sibling temp file (`create_new`),
/// `sync_all`, handle close, and `std::fs::rename` (which replaces an existing target on Unix and
/// Windows). Removes the sibling temp file automatically on any failure or unwind.
pub(crate) fn write_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    commit(path, |file| write_and_sync(file, bytes))
}

pub(crate) fn copy_atomic(source: &Path, path: &Path) -> io::Result<()> {
    let mut input = File::open(source)?;
    if !input.metadata()?.is_file() { return Err(io::ErrorKind::InvalidInput.into()); }
    commit(path, |mut file| {
        io::copy(&mut input, &mut file)?;
        file.sync_all()
    })
}

fn commit(path: &Path, write: impl FnOnce(File) -> io::Result<()>) -> io::Result<()> {
    let dir = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    let (mut guard, file) = create_sibling_temp(dir)?;
    // Close `file` before renaming (or error cleanup) so Windows never hits
    // `ERROR_SHARING_VIOLATION` on an open handle.
    write(file)?;
    std::fs::rename(&guard.path, path)?;
    guard.armed = false;
    Ok(())
}

/// Resolves a Python interpreter for offline Word/PowerPoint document export:
/// 1. `ARCNAVE_PYTHON` environment variable (explicit override / managed deployment)
/// 2. Bundled interpreter next to the ArcNave binary (`python/python.exe` or `python/bin/python3`)
/// 3. Standard PATH interpreters (`python3`, `python`, or Windows Python launcher / user installs)
fn find_python() -> Option<PathBuf> {
    if let Some(explicit) = std::env::var_os("ARCNAVE_PYTHON") {
        let p = PathBuf::from(explicit);
        if p.is_file() {
            return Some(p);
        }
    }
    if let Ok(exe) = std::env::current_exe()
        && let Some(dir) = exe.parent()
    {
        #[cfg(windows)]
        let bundled = [dir.join("python").join("python.exe"), dir.join("python.exe")];
        #[cfg(not(windows))]
        let bundled = [dir.join("python").join("bin").join("python3"), dir.join("python3")];
        for candidate in bundled {
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    #[cfg(windows)]
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        let base = PathBuf::from(local).join("Programs").join("Python");
        for ver in ["Python313", "Python312", "Python311", "Python310"] {
            let candidate = base.join(ver).join("python.exe");
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    #[cfg(windows)]
    let names = ["python.exe", "python3.exe"];
    #[cfg(not(windows))]
    let names = ["python3", "python"];
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            for name in names {
                let candidate = dir.join(name);
                if candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
    }
    None
}

pub(crate) fn export(format: &str, data: &str, path: &Path) -> io::Result<()> {
    if matches!(format, "txt" | "md" | "csv" | "json") {
        return write_atomic(path, data.as_bytes());
    }
    use std::process::{Command, Stdio};
    let python = find_python().ok_or_else(|| {
        io::Error::new(
            io::ErrorKind::NotFound,
            "Python interpreter not found. Install Python or set ARCNAVE_PYTHON for document export.",
        )
    })?;
    let mut cmd = Command::new(python);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    // Only the fixed formatter is executable. Model output travels on stdin.
    let mut child = cmd
        .args(["-I", "-B", "-c", include_str!("export.py"), format])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    let sent = child.stdin.take().ok_or(io::ErrorKind::BrokenPipe)?.write_all(data.as_bytes());
    let output = child.wait_with_output()?;
    if !output.status.success() || output.stdout.is_empty() {
        return Err(io::Error::other("Document conversion failed. Check the Python document libraries."));
    }
    sent?;
    write_atomic(path, &output.stdout)
}
