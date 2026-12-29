//! User-supplied ArcNave motion, sampled at the original SVG keyframes.
//! Rune owns playback. All chat status animations loop unless reduced motion is enabled.
use rune::{El, Image, ImageCache, SurfaceFit};
use std::{cell::RefCell, collections::HashMap, sync::Arc};

thread_local! {
    static CACHE: ImageCache = ImageCache::new(Arc::new(|| {}));
    static MARKS: RefCell<HashMap<&'static str, Image>> = RefCell::default();
}

pub fn mark(tool: &str, running: bool, failed: bool, still: bool, width: f32) -> El {
    if tool == "create" {
        return render_square("arcnave-brand-mark", include_bytes!("../assets/arcnave-mark.png"), width);
    }
    status(tool, running, failed, still, width)
}

pub fn status(tool: &str, running: bool, failed: bool, still: bool, width: f32) -> El {
    macro_rules! asset {
        ($name:literal) => {
            (
                $name,
                &include_bytes!(concat!("../assets/status/", $name, ".png"))[..],
            )
        };
    }
    let (name, bytes) = match (tool, running, failed) {
        _ if still => asset!("still"),
        ("search", true, _) => asset!("search-running"),
        ("search", false, true) => asset!("search-failed"),
        ("search", false, false) => asset!("search-done"),
        ("read", true, _) => asset!("read-running"),
        ("read", false, true) => asset!("read-failed"),
        ("read", false, false) => asset!("read-done"),
        ("create", true, _) => asset!("create-running"),
        ("create", false, true) => asset!("create-failed"),
        ("create", false, false) => asset!("create-done"),
        ("code", true, _) => asset!("code-running"),
        ("code", false, true) => asset!("code-failed"),
        ("code", false, false) => asset!("code-done"),
        ("command", true, _) => asset!("command-running"),
        ("command", false, true) => asset!("command-failed"),
        ("command", false, false) => asset!("command-done"),
        _ => asset!("still"),
    };
    render(name, bytes, width)
}

fn render_square(name: &'static str, bytes: &'static [u8], size: f32) -> El {
    MARKS.with_borrow_mut(|marks| {
        let image = marks.entry(name).or_insert_with(|| CACHE.with(|cache| cache.load(bytes)));
        rune::el()
            .size(size, size)
            .pixels_fit(image.pixels(), SurfaceFit::Fit)
            .a11y_hidden()
            .inert()
    })
}

fn render(name: &'static str, bytes: &'static [u8], width: f32) -> El {
    MARKS.with_borrow_mut(|marks| {
        let image = marks.entry(name).or_insert_with(|| CACHE.with(|cache| cache.load(bytes)));
        rune::el()
            .size(width, width * 52.0 / 64.0)
            .pixels_fit(image.pixels(), SurfaceFit::Fit)
            .a11y_hidden()
            .inert()
    })
}
