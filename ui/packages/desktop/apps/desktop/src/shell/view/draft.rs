use super::*;

/// Whether the new-session Easter egg is live and requires mounting the composer inline outside
/// `RetainedRegion`.
pub(super) fn egg_live(s: &App) -> bool {
    #[cfg(not(target_arch = "wasm32"))]
    {
        s.kernel.slots.untracked(&crate::egg::EGG).live.is_some()
    }
    #[cfg(target_arch = "wasm32")]
    {
        let _ = s;
        false
    }
}

/// Untracked inputs shared between `draft` and its nested `draft-composer` region.
pub(super) fn composer_stamp(s: &App, p: &Pal) -> u64 {
    use std::hash::{Hash, Hasher};
    let missing = crate::location_missing::replaces_composer(s);
    let slot = s.kernel.slots.try_untracked(&super::composer::COMPOSER_EDITOR_REGION);
    let retained = !missing && !egg_live(s) && slot.is_some();
    // Refresh during every `Route::Draft` full view pass (including `draft_region` cache hits)
    // so `composer_on_change` re-arms `retained_only` once the sidebar has rendered the new title.
    if let Some(slot) = slot {
        slot.last_draft_title_hash
            .set(retained.then(|| super::composer::draft_title_hash(s)));
    }
    // When falling back to a plain inline composer (egg active or region slot absent), keep
    // stamping raw `s.composer` version because `composer_edit` reads it untracked.
    let fallback_edit_ver = (!missing && !retained).then(|| rune::Tracked::version(&s.composer));
    let pill_tip_ver = crate::plugin_host::ui::tooltip::slot_version_any(s, &["pill:"]);
    let draft_pills_hash = match rune::Tracked::untracked(&s.route) {
        Route::Draft(id) => crate::plugin_host::surfaces::session_composer_pills_semantic_hash(
            s,
            &format!("draft:{id}"),
            pill_tip_ver,
        ),
        _ => 0,
    };
    let mut h = std::hash::DefaultHasher::new();
    (
        super::shell_region_stamp(p),
        session_view::style::dock_w().to_bits(),
        (s.narrow(), s.layout.narrow.sm()),
        crate::speech::listening(s),
        super::project_servers_stamp(),
        (
            crate::plugin_host::composer_surfaces_version(s),
            pill_tip_ver,
            draft_pills_hash,
            crate::plugin_host::services::composer_state::ghost_version(s),
        ),
        (
            s.kernel.slots.version(&crate::egg::EGG),
            s.kernel.slots.version(&crate::new_worktree::NEW_WORKTREE),
            s.kernel.slots.version(&crate::location_missing::LOCATION_MISSING),
            missing,
            retained,
            super::draft_location::used_state(),
            s.draft_project().is_some_and(|proj| opencode_kit::model::project_git(&proj.id)),
        ),
        super::composer::selected_model_badge(s),
        (
            super::composer::composer_chrome_stamp_hash(s),
            super::composer::composer_draft_body_hash(s, p),
            fallback_edit_ver,
            super::composer::composer_launch_token(s),
        ),
    )
        .hash(&mut h);
    h.finish()
}

/// Only the swap that launches the session retires the draft this way. Rune has already
/// lifted the prompt and matched the composer, leaving the wordmark and location below
/// them. Clear the old ink before the dock passes it, so it can't reappear above the dock.
pub(crate) fn draft_handoff(s: &App, panel: El) -> El {
    use rune::{Curve, Easing, Transition};
    if let Route::Session { id, .. } = rune::Tracked::untracked(&s.route)
        && !s.settings_open()
        && rune::Tracked::untracked(&s.queue.starts).header_launching(id)
        && super::composer::composer_launch_token(s).is_some()
    {
        // The tray clears first. A broad feather passes up through the wordmark
        // as the whole page drifts down and slightly across, under the prompt.
        let mut exit = Transition::offset(1.5, 6.0).combined(Transition::opacity());
        exit.removal.reveal = Some(rune::Reveal { edge: rune::Edge::Top, feather: 288.0 });
        panel.child_exit(exit).child_exit_motion(Curve::tween(0.14, Easing::LINEAR))
    } else {
        panel
    }
}

fn draft_heading() -> El {
    let label = opencode_i18n::t!("command.session.new");
    el().key("draft-heading")
        .absolute(0.0, 0.0)
        .w(1.0)
        .h(1.0)
        .clip_soft(0.0)
        .role("heading")
        .level(1)
        .label_static(label)
        .child(rune::text(label).color(rune::Color::TRANSPARENT).nowrap())
}

/// The new-session page, as Desktop's `new-session/view.tsx`: the wordmark about a quarter of
/// the way down, the composer 32 below it with where the session will start under that, and the
/// wordmark's Easter egg (`egg`) about them while it's out.
/// `panel_sz`: the panel's `(width, height)` last frame, so Frame 1 positions the wordmark at
/// its resting position without waiting a frame for `layout_with("draft")` (preventing any mid-fade jump).
pub(crate) fn draft_page(s: &App, p: &Pal, panel_sz: (f32, f32)) -> El {
    let (width, panel_h) = panel_sz;
    // A server that refused our credentials or runs an incompatible version covers the draft
    // (`new-session/route.tsx:42-102`); one that's away leaves it mounted and editable.
    if let Route::Draft(id) = &*s.route
        && let Some(tab) = s.tab(id)
        && let Some(cover) = super::server_unavailable::cover(&tab.server)
    {
        if let Some(slot) = s.kernel.slots.try_untracked(&super::composer::COMPOSER_EDITOR_REGION) {
            slot.last_draft_chrome_stamp.set(None);
            slot.last_draft_submit_flags.set(None);
            slot.last_draft_multiline_fade.set(false);
            slot.last_draft_title_hash.set(None);
        }
        return col()
            .key("draft")
            .transition(rune::Transition::none())
            .grow(1.0)
            .w_full()
            .children(crate::speech::listening(s).then(draft_heading))
            .child(super::server_unavailable::panel(p, cover, &tab.server, Some(id)));
    }
    // Keep the composer near 40% of the available height (`view.tsx:105`), under the 48 pt header;
    // fall back to the already-laid-out `panel` height (minus 28 pt debug status bar when visible)
    // on Frame 1 so there is zero vertical jump.
    let fallback_h = (panel_h > 0.0).then(|| if *s.diag.debug { (panel_h - 28.0).max(0.0) } else { panel_h });
    let draft_h = rune::memo::layout_with("draft", |r| r[3]).or(fallback_h);
    let above_h = draft_h.map(|h| (0.40 * h - 168.0).max(0.0));
    // Isolate `draft-composer` from raw `panel_sz`: only the folder path visibility
    // (`width > 560.0`) depends on panel width, so wide-window sidebar toggles still update
    // `egg::view::wordmark` with exact `width` (preserving `#3720` splash alignment and egg
    // pointer geometry) while reusing the entire composer + location subtree untouched.
    let show_folder = width > 560.0;
    let missing = crate::location_missing::replaces_composer(s);
    let egg = egg_live(s);
    if let Some(slot) = s.kernel.slots.try_untracked(&super::composer::COMPOSER_EDITOR_REGION) {
        let retained = !missing && !egg;
        slot.last_draft_chrome_stamp
            .set(retained.then(|| super::composer::composer_chrome_stamp_hash(s)));
        if !retained {
            slot.last_draft_submit_flags.set(None);
            slot.last_draft_multiline_fade.set(false);
        }
    }
    let location_inputs = (
        super::shell_region_stamp(p),
        super::project_servers_stamp(),
        s.kernel.slots.version(&crate::new_worktree::NEW_WORKTREE),
        super::draft_location::used_state(),
        s.draft_project().is_some_and(|proj| opencode_kit::model::project_git(&proj.id)),
        show_folder,
    );
    // Sibling region keeps `has_retained` from propagating onto the location bar; the inner
    // wrapper preserves `"location"` as the row's layout key for `draft_location::folder`.
    let location = rune::region_with("draft-location", location_inputs, || {
        col()
            .transition(rune::Transition::none())
            .shrink().min_w(0.0)
            .child(super::draft_location::location(s, p, false))
    });
    let wrap = rune::region_with("draft-composer", (composer_stamp(s, p), show_folder), || {
        let primary = if missing {
            crate::location_missing::panel(s, p).max_w(612.0)
        } else if !egg
            && let Some(slot) = s.kernel.slots.try_untracked(&super::composer::COMPOSER_EDITOR_REGION)
        {
            composer_retained(s, p, &slot.draft_region, &slot.draft_submit_region).max_w(880.0)
        } else {
            composer(s, p).max_w(612.0)
        };
        #[cfg(not(target_arch = "wasm32"))]
        {
            let composer = crate::egg::view::composer_part(s, primary);
            let composer = if egg { composer.paint_order(1) } else { composer };
            let wrap = col()
                .key("draft-composer")
                .w_full()
                .mt(61.0)
                .gap(4.0)
                .child(composer)
                .children(crate::egg::view::front(s));
            crate::egg::view::composer_wrap(s, wrap)
        }
        #[cfg(target_arch = "wasm32")]
        col()
            .key("draft-composer")
            .w_full()
            .mt(61.0)
            .gap(4.0)
            .child(primary)
    });
    let draft_pills = match &*s.route {
        Route::Draft(id) => crate::plugin_host::draft_pill_views(s, p, id),
        _ => Vec::new(),
    };
    let after = crate::plugin_host::draft_composer_after_slots(s, p);
    let content = col()
        .key("draft-content")
        .w_full()
        .max_w(612.0)
        .child(crate::egg::view::wordmark(s, p, width, above_h.map(|a| 48.0 + a), p.dark))
        .child(row().key("welcome").w_full().h(31.0).mt(29.0).center()
            .children((!egg && width > 400.0).then(|| {
                let title = if opencode_i18n::locale().tag().starts_with("en") { "What do you want to know?" } else { opencode_i18n::t!("command.session.new") };
                text(title).font(TextStyle::new(16.0, 400.0).lh(24.0).tracking(-0.25)).color(p.muted).truncate()
            })))
        .child(wrap)
        .children((!after.is_empty()).then(|| col().key("plugin-draft-composer-after").w_full().mt(12.0).gap(8.0).children(after)));
    let above = match above_h {
        Some(h) => el().key("above").h(h).shrink(),
        None => el().key("above").grow(0.3),
    };
    let root = col()
        .key("draft")
        .paint_order(-1)
        .transition(rune::Transition::none())
        .grow(1.0)
        .w_full()
        .children(crate::speech::listening(s).then(draft_heading));
    #[cfg(not(target_arch = "wasm32"))]
    let root = root.children(crate::egg::view::under(s).into_iter().flatten());
    #[cfg(not(target_arch = "wasm32"))]
    let root = if egg || opencode_ui::odometer::reduced_motion() { root } else {
        root.on_pointer_move_local(|app: &mut App, e: rune::PointerEvent, _: &mut rune::Tx| {
            let state = app.kernel.slots.untracked(&crate::egg::EGG);
            let geo = state.rest.get();
            let scale = ((geo.panel[2] - 64.0) / 248.0).clamp(0.45, 1.0);
            let dx = e.x as f64 - geo.panel[2]*0.5 + 100.0*scale;
            let dy = e.y as f64 - geo.logo[1] - geo.logo[3]*0.5 + 5.0*scale;
            let r = dx.hypot(dy).max(90.0);
            let gaze = ((10.0*dx/r).round() as i8, (7.0*dy/r).round() as i8);
            if gaze != state.gaze { app.kernel.slots.get_mut(&crate::egg::EGG).gaze = gaze; }
        })
    };
    let root = root
        .child(row().key("header").h(48.0).pl(14.0).center_y().pr(9.0).window_drag().child(collapsed_slot(s)).child(el().grow(1.0)).child(location))
        .child(above)
        .child(col().key("draft-column").w_full().px(29.0).center().child(content))
        .child(el().key("below").grow(0.7))
        .children(super::home::tip::new_session(s, p));
    #[cfg(not(target_arch = "wasm32"))]
    let root = root.children(crate::egg::view::over(s, p));
    root
}
