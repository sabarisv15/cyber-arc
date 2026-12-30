//! A sent prompt's attachments, over its bubble, as Desktop's user message draws them
//! (`session-ui/src/message/message-content.tsx:505-648`, `message-part.css:26-125`,
//! `attachment-card.css`): first the files it named by path (`metadata.attachments`) as cards,
//! then its own files: an image as a 132×88 thumbnail that opens the viewer, anything else as a
//! card that shows the file. 8 apart, wrapping, flush right in the bubble's `min(82%, 64ch)`.

use std::borrow::Cow;
use std::collections::{HashMap, HashSet};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::path::Path;

use opencode_kit::model::{self, Assistant, Attachment, Message, Part};
use opencode_ui::virtual_key::{format_index_key, with_prefixed_key};
use rune::{El, FileDialogOptions, SurfaceFit, Tx, col, el, icon, row, text};

use crate::TimelineHost;
use crate::composer::attachments::{card_ink, card_slot, file_subtitle, path_subtitle};
use crate::images::{Fetched, OUTLINE_PHOTO, Strip, opens};
use crate::palette::Pal;
use crate::style::{UI, bubble_max};

/// All image states share one footprint (OpenCode 26f2522e60, `message-part.css`, `message-content.tsx`).
const THUMB: (f32, f32) = (132.0, 88.0);

/// Whether prompt `id` has anything [`view`] draws.
pub fn any(id: &str) -> bool {
    !model::user_files(id).is_empty() || !opencode_kit::mention::user_path_attachments(id).is_empty()
}

mod ops {
    use std::sync::Arc;

    use opencode_kit::model::Attachment;
    use rune::El;

    use super::{file_card, thumb};
    use crate::TimelineHost;
    use crate::palette::Pal;
    use crate::working::Fades;

    pub(super) trait AttachmentsOps: 'static {
        fn reduced_motion(&self) -> bool;
        fn clock(&self) -> f64;
        fn fades(&self) -> &Fades;
        fn thumb(&self, p: &Pal, message: &str, files: &Arc<[Attachment]>, i: usize) -> El;
        fn file_card(&self, card: El, i: usize, f: &Attachment) -> El;
    }

    const _: Option<&dyn AttachmentsOps> = None;

    impl<S: TimelineHost> AttachmentsOps for S {
        fn reduced_motion(&self) -> bool { <S as TimelineHost>::reduced_motion(self) }
        fn clock(&self) -> f64 { <S as TimelineHost>::clock(self) }
        fn fades(&self) -> &Fades { &<S as TimelineHost>::working_state(self).fades }
        fn thumb(&self, p: &Pal, message: &str, files: &Arc<[Attachment]>, i: usize) -> El { thumb(self, p, message, files, i) }
        fn file_card(&self, card: El, i: usize, f: &Attachment) -> El { file_card::<S>(card, i, f) }
    }
}

#[inline]
#[cfg(all(target_arch = "wasm32", rune_wasm_split))]
pub fn view<S: TimelineHost>(s: &S, p: &Pal, id: &str) -> Option<El> {
    crate::composer::attachments::split_bridge::timeline_view(s, p, id)
}

#[inline]
#[cfg(not(all(target_arch = "wasm32", rune_wasm_split)))]
pub fn view<S: TimelineHost>(s: &S, p: &Pal, id: &str) -> Option<El> {
    view_inner(s, p, id)
}

#[cfg(all(target_arch = "wasm32", rune_wasm_split))]
#[inline(never)]
pub(crate) fn view_impl<S: TimelineHost>(s: &S, p: &Pal, id: &str) -> Option<El> {
    view_inner(s, p, id)
}

#[inline(never)]
fn view_inner(s: &dyn ops::AttachmentsOps, p: &Pal, id: &str) -> Option<El> {
    let files = model::user_files(id);
    let refs = opencode_kit::mention::user_path_attachments(id);
    if files.is_empty() && refs.is_empty() {
        return None;
    }
    let mut items = row().key("attachments").w_frac(0.82).max_w(bubble_max()).gap(8.0).flex_wrap().justify_end().items_start();
    // One tray count and one text-bearing card share an origin. A mixed
    // strip or a thumbnail has no such one-to-one handoff.
    let single = refs.len() + files.len() == 1 && !files.iter().any(|f| f.is_image());
    let delivery = if single && !s.reduced_motion() {
        s.fades().file_delivery(id, s.clock())
    } else { None };
    let delivered_card = |name: &str, mime: &str| {
        let sub = if mime == "application/pdf" {
            file_subtitle(p, "PDF".to_owned())
        } else {
            path_subtitle(p, name, mime == opencode_kit::prompt::DIRECTORY_MIME)
        };
        let card = card_ink(p, name, sub, delivery.as_ref().map(|d| &d.caption))
            .fill(p.hover).box_shadow(Pal::ring_in(p.border));
        match &delivery {
            Some(d) => card.origin(0.0, 0.0).live_scale(&d.grow).live_opacity(&d.surface),
            None => card,
        }
    };
    let mut key_buf = [0u8; 32];
    // A file or folder named by path shows as its card, its path on hover; the server reads it.
    for (i, r) in refs.iter().enumerate() {
        let key = format_index_key(b"ref-", i, &mut key_buf);
        items = items.child(delivered_card(&r.name, &r.mime).key(&*key).help(r.path.clone()));
    }
    for (i, f) in files.iter().enumerate() {
        items = items.child(if f.is_image() {
            s.thumb(p, id, &files, i)
        } else {
            let card = delivered_card(opencode_kit::path::basename(&f.name), &f.mime);
            s.file_card(card, i, f)
        });
    }
    if let Some(d) = delivery {
        // The real title stays first for launch_gated and never changes parent.
        // Bound long translations to the moving plate without shrinking the
        // departing glyphs on the first frame.
        let label = text(opencode_i18n::plural!("session.queue.attachments", 1))
            .key("delivery-count").font(UI).color(p.text).w_full().truncate_fade()
            .live_opacity(&d.count).live_blur(&d.soften);
        let overlay = row().pin(Some(0.0), Some(0.0), Some(0.0), None).justify_end()
            .inert().a11y_hidden().transition(rune::Transition::none())
            .child(card_slot().origin(0.0, 0.0).live_w_frac(&d.grow).clip_fade_x_edges(0.0, 8.0).child(label));
        items = items.child(overlay);
    }
    Some(row().w_full().justify_end().child(items))
}

/// An image: its picture cropped to fill, with a 0.5 hairline over it, opening the viewer.
/// Still loading it holds the same space; failed, the photo glyph in it, and a press
/// asks again (`attachment-media-machine.ts`, `message-file.ts`).
fn thumb<S: TimelineHost>(s: &S, p: &Pal, message: &str, files: &std::sync::Arc<[Attachment]>, i: usize) -> El {
    let f = &files[i];
    let store = s.media_store();
    let mut key_buf = [0u8; 32];
    let key = format_index_key(b"file-", i, &mut key_buf);
    let (w, h) = THUMB;
    let ring = el().key("ring").absolute(0.0, 0.0).size(w, h).radius(6.0).box_shadow(Pal::ring_in(p.border)).inert().a11y_hidden();
    let tile = el().key(&*key).label(f.name.clone()).size(w, h).radius(6.0).fill(p.layer2);
    let inner = match store.image_sized(f, 264.0) {
        Some(img) if !img.is_ready() => tile.child(ring),
        Some(img) if img.error().is_none() => {
            let thumb = tile.pixels_fit(img.pixels(), SurfaceFit::Fill).child(ring);
            let held = with_prefixed_key(&key, "-held", |k| el().key(k)).size(w, h);
            opens(s, thumb, held, Strip::new(format!("user-attachments:{message}"), files.clone(), i), img, Some(message))
        }
        None if store.fetched(f) == Some(Fetched::Loading) => tile.child(ring),
        _ => {
            let retry = f.clone();
            tile.role("button")
                .label(opencode_i18n::t!("ui.fileMedia.state.error", kind = opencode_i18n::t!("ui.fileMedia.kind.image")))
                .center()
                .on_press(move |s: &mut S, tx: &mut Tx| {
                    tx.instant();
                    s.media_store().retry(&retry);
                })
                .child(icon(&OUTLINE_PHOTO, 20.0).color(p.icon_faint))
                .child(ring)
        }
    };
    let mut flight_buf = [0u8; 32];
    let flight_key = format_index_key(b"thumb-flight-", i, &mut flight_buf);
    let shell = el().key(&*flight_key).size(w, h).radius(6.0);
    let shell = match s.working_state().fades.launched_epoch(message) {
        Some(epoch) => shell
            .matched(format!("composer-att-{epoch}-{}", crate::images::identity(f)))
            .matched_motion(opencode_ui::roll::SLIDE),
        None => shell,
    };
    shell.child(inner)
}

/// Anything else: its card, titled by its file name with its type under it, that shows the
/// file where it is, or saves it when it has no path here (`region.tsx` `openAttachment`).
fn file_card<S: TimelineHost>(card: El, i: usize, f: &Attachment) -> El {
    let file = f.clone();
    let mut key_buf = [0u8; 32];
    let key = format_index_key(b"file-", i, &mut key_buf);
    card
        .key(&*key)
        .role("button")
        .focusable(true)
        .help(f.name.clone())
        .on_press(move |s: &mut S, tx: &mut Tx| open(s, &file, tx))
}

fn open<S: TimelineHost>(s: &mut S, f: &Attachment, tx: &mut Tx) {
    let path = Path::new(&f.name);
    if path.is_absolute() && s.reveal_file(path) {
        return;
    }
    #[cfg(not(target_arch = "wasm32"))]
    let Some(bytes) = s.media_store().bytes(f) else { return };
    #[cfg(target_arch = "wasm32")]
    if s.media_store().bytes(f).is_none() {
        return;
    }
    let name = opencode_kit::path::basename(&f.name);
    let options = FileDialogOptions { file_name: Some(if name.is_empty() { "attachment".into() } else { name.to_owned() }), ..Default::default() };
    #[cfg(not(target_arch = "wasm32"))]
    tx.save_file(options, move |_: &mut S, answer, _| {
        if let Ok(Some(path)) = answer
            && let Err(e) = std::fs::write(&path, &bytes)
        {
            std::io::Write::write_fmt(&mut std::io::stderr(), format_args!("save attachment: {e}\n")).ok();
        }
    });
    #[cfg(target_arch = "wasm32")]
    tx.save_file(options, |_: &mut S, _, _| {});
}

const DEDUP_HASH_THRESHOLD: usize = 16;
const TOOL_INDEX_THRESHOLD: usize = 2;

/// Unique source tool call IDs in a folded group whose results carry displayable images, in step
/// order (`packages/session-ui/src/timeline-next/tools/context-group.tsx:370-373`).
#[allow(dead_code)]
pub(super) fn group_tool_image_ids(steps: &[crate::turns::Step<'_>]) -> Vec<String> {
    let mut tools: Vec<&str> = Vec::new();
    let mut seen: Option<HashSet<&str>> = None;
    for st in steps {
        if let Some(t) = st.tool_ref()
            && crate::images::shows(t.files)
        {
            let call_id = t.summary().raw_source_call_id().filter(|s| !s.is_empty()).unwrap_or(t.id);
            if seen.is_none() && tools.len() < DEDUP_HASH_THRESHOLD {
                if !tools.contains(&call_id) {
                    tools.push(call_id);
                }
                continue;
            }
            let set = seen.get_or_insert_with(|| {
                let mut set = HashSet::with_capacity(tools.len() + 1);
                set.extend(tools.iter().copied());
                set
            });
            if set.insert(call_id) {
                tools.push(call_id);
            }
        }
    }
    tools.into_iter().map(str::to_owned).collect()
}

fn message_step(m: &Message) -> Option<&Assistant> {
    match m {
        Message::Assistant(a) => Some(a),
        Message::Note { step, .. } => Some(step),
        _ => None,
    }
}

fn find_tool_files<'a>(messages: &'a [Message], tool_id: &str) -> Option<&'a [Attachment]> {
    messages.iter().find_map(|m| {
        message_step(m)?.parts.iter().find_map(|part| match part {
            Part::Tool(t) if &*t.id == tool_id => Some(t.files()),
            _ => None,
        })
    })
}

/// Visits the first matching `Part::Tool` slice in `messages` for each ID in `tools`,
/// preserving `tools` order (including `Some(&[])` hits and `None` misses).
fn for_each_tool_files<'a>(
    messages: &'a [Message],
    tools: &[String],
    visit: &mut dyn FnMut(Option<&'a [Attachment]>),
) {
    if messages.is_empty() || tools.len() <= TOOL_INDEX_THRESHOLD {
        for tool_id in tools {
            visit(find_tool_files(messages, tool_id));
        }
        return;
    }
    let mut index: HashMap<&str, Option<&'a [Attachment]>> = HashMap::with_capacity(tools.len());
    for tool_id in tools {
        index.insert(tool_id.as_str(), None);
    }
    let mut remaining = index.len();
    'messages: for m in messages {
        let Some(step) = message_step(m) else { continue };
        for part in &step.parts {
            if let Part::Tool(t) = part
                && let Some(slot) = index.get_mut(&*t.id)
                && slot.is_none()
            {
                *slot = Some(t.files());
                remaining -= 1;
                if remaining == 0 {
                    break 'messages;
                }
            }
        }
    }
    for tool_id in tools {
        visit(index.get(tool_id.as_str()).copied().flatten());
    }
}

/// Content/identity fingerprint of the attachment slices matched by `tools` in `messages`.
pub(super) fn tool_images_stamp(messages: &[Message], tools: &[String]) -> u64 {
    let mut h = DefaultHasher::new();
    for_each_tool_files(messages, tools, &mut |found| match found {
        Some(files) => {
            (true, files.len()).hash(&mut h);
            for f in files {
                (f.mime.as_str(), f.name.as_str(), f.bytes.as_ptr() as usize, f.bytes.len(), f.media.as_deref()).hash(&mut h);
            }
        }
        None => false.hash(&mut h),
    });
    h.finish()
}

/// One combined gallery for all image-returning tool calls in a group, placed `--timeline-gap-s`
/// (16 pt) below the group row's 6 pt bottom overhang (`timeline-next.css:757-759`,
/// `context-group.tsx:370-373`).
pub(super) fn tool_images<S: TimelineHost>(s: &S, p: &Pal, messages: &[Message], tools: &[String]) -> El {
    let files: Cow<'_, [Attachment]> = if let [only] = tools {
        Cow::Borrowed(find_tool_files(messages, only).unwrap_or(&[]))
    } else {
        let mut combined = Vec::new();
        for_each_tool_files(messages, tools, &mut |found| {
            if let Some(f) = found {
                combined.extend(f.iter().cloned());
            }
        });
        Cow::Owned(combined)
    };
    let cfg = crate::media::Config::read(s.transcript_media(), s.knobs());
    let named = if cfg.enabled && cfg.dedupe == crate::media::Dedupe::Reply {
        crate::media::turn::turn_media(messages, "", &[])
    } else {
        Vec::new()
    };
    let render = |key: &str| crate::media::tools::gallery_for_tool(s, p, key, &files, &named);
    let gallery = match tools.first() {
        Some(id) => with_prefixed_key("tool-images-", id, render),
        None => render("tool-images"),
    };
    gallery.map_or_else(col, |g| g.pt(super::rhythm::S - super::rhythm::LINE_INSET))
}

// No file probes during layout. Validate the local source on explicit Save As.
pub(super) fn downloads<'a, S: TimelineHost>(s: &S, p: &Pal, session: &str, body: &'a str, draft: Option<(String, &'a str)>) -> Vec<El> {
    use rune::{Transition, Curve, Easing};
    use rune_theme_opencode::icons as ic;
    use crate::style::{UI_MED, UI_SMALL};
    let mut cards = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let mut fenced = false;
    if draft.is_none() {
        let mut names = std::collections::HashSet::new();
        for block in body.match_indices("```arcnave:").map(|(i, _)| &body[i..]) {
            if let Some((name, data)) = inline_export(block) {
                let mut unique = name.clone();
                let mut n = 1;
                while !names.insert(unique.to_lowercase()) {
                    n += 1;
                    let (stem, ext) = name.rsplit_once('.').unwrap();
                    unique = format!("{stem}-{n}.{ext}");
                }
                cards.extend(downloads(s, p, session, "", Some((unique, data))));
            }
        }
        if !cards.is_empty() { return cards; }
    }
    let export = draft;
    let inline_name = export.as_ref().map(|(name, _)| name.as_str()).unwrap_or("");
    let listing = if export.is_some() { inline_name } else { body };
    for line in listing.lines() {
        let line = line.trim();
        if line.starts_with("```") || line.starts_with("~~~") { fenced = !fenced; continue; }
        if fenced { continue; }
        // A prose response can contain "(Saved to C:\...\My file.txt.)".
        // Start at the drive letter, retaining whitespace inside the filename.
        let prose = line.as_bytes().windows(3).position(|w| {
            w[0].is_ascii_alphabetic() && w[1] == b':' && matches!(w[2], b'/' | b'\\')
        }).map(|i| line[i..].trim_end_matches(['.', ')', '*', '_', '"', '>', ' ', '`']));
        let paths = line.split('`').skip(1).step_by(2).map(|v| (v, true))
            .chain(line.split("](").skip(1).filter_map(|v| v.split_once(')').map(|v| (v.0, true))))
            .chain(prose.into_iter().map(|v| (v, false)))
            .chain(std::iter::once((line, false)));
        for (raw, tagged) in paths {
            let raw = raw.trim_matches([' ', '"', '\'', '<', '>']);
            if raw.is_empty()
                || raw.contains("://")
                || raw.starts_with(r"\\")
                || raw.starts_with("//")
                || raw.contains(['`', '\u{202e}'])
                || raw.split(['/', '\\']).any(|seg| seg == "..")
            {
                continue;
            }
            let path = Path::new(raw);
            let is_abs = path.is_absolute() || raw.starts_with('/');
            let is_rel_tagged = tagged && !raw.contains(char::is_whitespace);
            if export.is_none() && !is_abs && !is_rel_tagged { continue; }
            let Some(name) = path.file_name().and_then(|n| n.to_str()) else { continue };
            let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
            let (kind, glyph, _, _) = match ext.as_str() {
                "docx" | "doc" | "odt" | "rtf" => ("Document", &ic::FILE_DOCUMENT, p.info, Transition::offset(0.0, 7.0)),
                "pdf" => ("PDF document", &ic::FILE_DOCUMENT, p.danger, Transition::offset(0.0, -6.0)),
                "xlsx" | "xls" | "csv" | "ods" => ("Spreadsheet", &ic::CODE_LINES, p.success, Transition::offset(-7.0, 0.0)),
                "pptx" | "ppt" | "odp" => ("Presentation", &ic::PHOTO, p.accent, Transition::offset(7.0, 0.0)),
                "png" | "jpg" | "jpeg" | "webp" | "gif" | "svg" | "mp4" | "mp3" | "wav" => ("Media", &ic::PHOTO, p.info, Transition::scale(0.78)),
                "zip" | "7z" | "gz" | "tar" => ("Archive", &ic::ARCHIVE, p.muted, Transition::scale(0.88)),
                "ttf" | "otf" | "woff" | "woff2" => ("Font", &ic::FILE_DOCUMENT, p.info, Transition::scale(0.88)),
                "txt" | "md" | "json" => ("Text", &ic::FILE_DOCUMENT, p.accent, Transition::offset(-4.0, 3.0)),
                _ => continue,
            };
            if !seen.insert(raw.to_ascii_lowercase()) { continue; }
            let source = raw.to_owned();
            let filename = name.to_owned();
            let payload = export.as_ref().map(|(_, data)| std::sync::Arc::<str>::from(*data));
            use rune::{Beat, LoopSpec, Sequence};
            use rune::Icon;
            const WRITE: &[Beat] = &[Beat::new(0.0),Beat::new(0.45).scale(0.22),Beat::new(1.25),Beat::new(6.0)];
            const BAR: &[Beat] = &[Beat::new(0.0),Beat::new(1.2).scale(0.4),Beat::new(2.5).scale(1.12),Beat::new(3.7).scale(0.82),Beat::new(4.8),Beat::new(6.0)];
            const SHOW: &[Beat] = &[Beat::new(0.0),Beat::new(1.8),Beat::new(2.4).translate(-5.0,0.0).opacity(0.0),Beat::new(4.5).translate(-5.0,0.0).opacity(0.0),Beat::new(5.2),Beat::new(6.0)];
            const NEXT: &[Beat] = &[Beat::new(0.0).opacity(0.0),Beat::new(1.8).translate(5.0,0.0).opacity(0.0),Beat::new(2.4),Beat::new(4.5),Beat::new(5.2).translate(5.0,0.0).opacity(0.0),Beat::new(6.0).opacity(0.0)];
            const FAN: &[Beat] = &[Beat::new(0.0),Beat::new(0.7),Beat::new(1.45).translate(-6.0,-4.0).rotate(-0.24),Beat::new(2.0).translate(-2.0,-3.0).rotate(-0.1),Beat::new(4.2).translate(-2.0,-3.0).rotate(-0.1),Beat::new(4.8).translate(-6.0,-4.0).rotate(-0.24),Beat::new(5.4),Beat::new(6.0)];
            static SCREEN: Icon = Icon {name:"arc-screen",view:40.0,body:r#"<path d="M2 5H38M5 5V29H35V5M20 29V34M13 38L20 34 27 38" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>"#};
            static PIE: Icon = Icon {name:"arc-pie",view:40.0,body:r#"<path d="M10 11H26M23 17H30M23 22H28M15 15V20H20A5 5 0 1 1 15 15" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/>"#};
            static TREND: Icon = Icon {name:"arc-trend",view:40.0,body:r#"<path d="M10 23L15 17 20 20 30 11M24 11H30V17" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/>"#};
            static SIGN: Icon = Icon {name:"arc-sign",view:40.0,body:r#"<path d="M4 34C14 25 22 0 15 5S24 38 36 28 0 26 4 34Z" fill="none" stroke="currentColor" stroke-width="2.6"/>"#};
            let animate = !s.reduced_motion();
            let play = |node: El, frames: &'static [Beat], delay: f64| {
                if !animate { return node; }
                node.looping(LoopSpec::sequence(Sequence::new(frames).delay(delay).repeating().fps(60.0)))
            };
            let (light, dark) = match kind {
                "Document" => (("#e2efff", "#23548e"), ("#2d3d4d", "#a5cdfe")),
                "PDF document" => (("#fbe6ed", "#913b4f"), ("#3e383f", "#fdb4c4")),
                "Spreadsheet" => (("#dcf3e9", "#136556"), ("#283f43", "#8fdec9")),
                "Presentation" => (("#ffead9", "#923f2a"), ("#3e3a3b", "#fdbfa7")),
                "Media" => (("#eee6fc", "#5f4a8d"), ("#353949", "#cebfff")),
                "Archive" => (("#faf0d8", "#805d22"), ("#3c3930", "#efd299")),
                _ => (("#e5f1f5", "#326276"), ("#283e47", "#9ed4e6")),
            };
            let (paper, tone) = if p.dark { dark } else { light };
            let paper = rune::color::hex(paper).unwrap_or(p.layer1);
            let tone = rune::color::hex(tone).unwrap_or(p.text);
            let arrow = rune::color::hex(if p.dark { "#dfeaf0" } else { "#375563" }).unwrap_or(p.text);
            let button = rune::color::hex(if p.dark { "#384953" } else { "#dfeaf0" }).unwrap_or(p.layer1);
            let mut mark=el().size(40.0,40.0);
            match kind {
                "Document"|"Text"=>for (i,w) in [28.0,35.0,31.0,35.0,20.0].into_iter().enumerate(){
                    mark=mark.child(play(el().absolute(2.0,2.0+i as f32*8.0).size(w,if i==0{4.5}else{2.6}).radius(2.0)
                        .origin(0.0,0.5).fill(tone.alpha(if i==0{1.0}else{0.68})),WRITE,i as f64*0.32));
                },
                "Spreadsheet"=>for (i,h) in [14.0,26.0,18.0,33.0].into_iter().enumerate(){
                    mark=mark.child(play(el().absolute(1.0+i as f32*10.0,38.0-h).size(7.0,h).radius(2.0)
                        .origin(0.5,1.0).fill(tone),BAR,i as f64*0.38));
                },
                "Presentation"=>{
                    mark=mark.child(icon(&SCREEN,40.0).absolute(0.0,0.0).color(tone))
                        .child(play(icon(&PIE,40.0).absolute(0.0,0.0).color(tone),SHOW,0.0));
                    if animate { mark=mark.child(play(icon(&TREND,40.0).absolute(0.0,0.0).color(tone),NEXT,0.0)); }
                },
                "PDF document"=>mark=mark.child(play(icon(&SIGN,39.0).color(tone).origin(0.2,0.7),WRITE,0.0)),
                "Media"=>{
                    mark=mark.child(icon(glyph,34.0).absolute(7.0,0.0).color(tone.alpha(0.58)).rotate(0.18))
                        .child(play(el().absolute(0.0,6.0).size(34.0,34.0).radius(6.0).fill(paper).rotate(-0.09)
                            .child(icon(glyph,34.0).color(tone)),FAN,0.0));
                },
                _=>mark=mark.child(icon(glyph,36.0).color(tone)),
            }
            let ease=Curve::tween(0.2,Easing::EASE_OUT);
            let mut card=col().key("preview").size(124.0,124.0).padding(11.0).radius(17.0).fill(paper).hover_group();
            let mut action=el().key("download").absolute(91.0,7.0).size(26.0,26.0).radius(13.0).center()
                .fill(button).hover(arrow.alpha(0.18))
                .child(icon(&ic::ARROW_DOWN_TO_LINE,16.0).color(arrow));
            if animate {
                mark=mark.group_scale(1.10).hover_motion(ease,ease);
                action=action.hover_scale(1.1).press_scale(0.9).hover_motion(ease,ease);
                card=card.press_scale(0.98).hover_motion(ease,ease);
            }
            let sid=session.to_owned();
            let preview=payload.clone();
            let target=source.clone();
            let title=path.file_stem().unwrap_or_default().to_string_lossy().replace('_'," ");
            let card=card.role("button").focusable(true).label(format!("Preview {name}")).help(format!("Preview {name}"))
                .child(mark).child(el().grow(1.0))
                .child(text(title).font(UI_MED).color(p.text).w_full().wrap_anywhere().max_lines(2))
                .child(text(ext.to_ascii_uppercase()).font(UI_SMALL).color(tone))
                .on_press(move |s:&mut S,tx:&mut Tx|s.preview_output(&sid,target.clone(),preview.clone(),tx));
            let sid_dl=session.to_owned();
            cards.push(el().key(format!("download-{raw}")).size(124.0,124.0).child(card)
                .child(action.role("button").focusable(true).label(format!("Download {name}")).help(format!("Download {name}"))
                .on_press(move |s: &mut S, tx: &mut Tx| {
                    let content = payload.clone();
                    let format = ext.clone();
                    let verified = if content.is_some() { None } else { s.download_source(&source) };
                    let remote_sid = sid_dl.clone();
                    let remote_source = source.clone();
                    let options = FileDialogOptions { title: "Save As".into(), file_name: Some(filename.clone()), ..Default::default() };
                    tx.save_file(options, move |s: &mut S, answer, _| match answer {
                        Ok(Some(mut dest)) => {
                            if dest.extension().is_none() { dest.set_extension(&format); }
                            if content.is_none() && verified.is_none() {
                                s.save_remote_artifact(&remote_sid, remote_source, dest);
                                return;
                            }
                            // A page has no filesystem to export to (`tools::save` is native-only).
                            #[cfg(target_arch = "wasm32")]
                            {
                                let _ = (content, verified, dest, &format);
                                s.output_save_failed(std::io::Error::from(std::io::ErrorKind::Unsupported).to_string());
                            }
                            #[cfg(not(target_arch = "wasm32"))]
                            {
                                let report = s.output_save_reporter();
                                if let Err(e) = rune::task::spawn("save-artifact", move || {
                                    let result = match (content, verified) {
                                        (Some(bytes), _) => crate::tools::save::export(&format, &bytes, &dest),
                                        (_, Some(path)) => crate::tools::save::copy_atomic(Path::new(&path), &dest),
                                        _ => return,
                                    };
                                    if let Err(e) = result { report(e.to_string()); }
                                }) { s.output_save_failed(e.to_string()); }
                            }
                        }
                        Err(e) => s.output_save_failed(e.to_string()),
                        Ok(None) => {}
                    });
                })));
        }
    }
    cards
}

pub(super) fn inline_export(body: &str) -> Option<(String, &str)> {
    let (_, block) = body.split_once("```arcnave:")?;
    let (name, rest) = block.split_once('\n')?;
    let (data, _) = rest.split_once("\n```")?;
    let (stem, ext) = name.trim().rsplit_once('.')?;
    let ext = ext.to_ascii_lowercase();
    if !matches!(ext.as_str(), "txt" | "md" | "csv" | "json" | "docx" | "pptx" | "xlsx" | "pdf") || data.trim().is_empty() { return None; }
    let stem: String = stem.chars().filter(|c| c.is_alphanumeric() || matches!(c, '-' | '_' | ' ')).take(90).collect();
    let stem = if stem.trim().is_empty() { "Document" } else { stem.trim() };
    Some((format!("{stem}.{ext}"),data))
}
