pub use upstream::*;
pub mod icons {
    use rune::Icon;
    // Lucide Static 0.468.0, see LICENSE-Lucide. Preserve the host lookup names.
    pub static ALIGN_RIGHT: Icon = Icon { name: upstream::icons::ALIGN_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 12H3" /> <path d="m11 18 6-6-6-6" /> <path d="M21 5v14" /></g>"# };
    pub static ARROW_UP: Icon = Icon { name: upstream::icons::ARROW_UP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 7-7 7 7" /> <path d="M12 19V5" /></g>"# };
    pub static ARROW_LEFT: Icon = Icon { name: upstream::icons::ARROW_LEFT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 19-7-7 7-7" /> <path d="M19 12H5" /></g>"# };
    pub static ARROW_RIGHT: Icon = Icon { name: upstream::icons::ARROW_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /> <path d="m12 5 7 7-7 7" /></g>"# };
    pub static ARCHIVE: Icon = Icon { name: upstream::icons::ARCHIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="5" x="2" y="3" rx="1" /> <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" /> <path d="M10 12h4" /></g>"# };
    pub static PROMPT: Icon = Icon { name: upstream::icons::PROMPT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z" /> <path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1" /></g>"# };
    pub static BRAIN: Icon = Icon { name: upstream::icons::BRAIN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z" /> <path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z" /> <path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4" /> <path d="M17.599 6.5a3 3 0 0 0 .399-1.375" /> <path d="M6.003 5.125A3 3 0 0 0 6.401 6.5" /> <path d="M3.477 10.896a4 4 0 0 1 .585-.396" /> <path d="M19.938 10.5a4 4 0 0 1 .585.396" /> <path d="M6 18a4 4 0 0 1-1.967-.516" /> <path d="M19.967 17.484A4 4 0 0 1 18 18" /></g>"# };
    pub static FORK: Icon = Icon { name: upstream::icons::FORK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="18" r="3" /> <circle cx="6" cy="6" r="3" /> <circle cx="18" cy="6" r="3" /> <path d="M18 9v2c0 .6-.4 1-1 1H7c-.6 0-1-.4-1-1V9" /> <path d="M12 12v3" /></g>"# };
    pub static WORKSPACE_ISOLATED: Icon = Icon { name: upstream::icons::WORKSPACE_ISOLATED.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="8" height="5" x="14" y="17" rx="1" /> <path d="M10 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v2.5" /> <path d="M20 17v-2a2 2 0 1 0-4 0v2" /></g>"# };
    pub static BULLET_LIST: Icon = Icon { name: upstream::icons::BULLET_LIST.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h.01" /> <path d="M3 18h.01" /> <path d="M3 6h.01" /> <path d="M8 12h13" /> <path d="M8 18h13" /> <path d="M8 6h13" /></g>"# };
    pub static CHEVRON_DOWN: Icon = Icon { name: upstream::icons::CHEVRON_DOWN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6" /></g>"# };
    pub static CHEVRON_LEFT: Icon = Icon { name: upstream::icons::CHEVRON_LEFT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6" /></g>"# };
    pub static CHEVRON_RIGHT: Icon = Icon { name: upstream::icons::CHEVRON_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6" /></g>"# };
    pub static CHEVRON_GRABBER_VERTICAL: Icon = Icon { name: upstream::icons::CHEVRON_GRABBER_VERTICAL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="12" r="1" /> <circle cx="9" cy="5" r="1" /> <circle cx="9" cy="19" r="1" /> <circle cx="15" cy="12" r="1" /> <circle cx="15" cy="5" r="1" /> <circle cx="15" cy="19" r="1" /></g>"# };
    pub static CHEVRON_DOUBLE_RIGHT: Icon = Icon { name: upstream::icons::CHEVRON_DOUBLE_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 17 5-5-5-5" /> <path d="m13 17 5-5-5-5" /></g>"# };
    pub static CIRCLE_X: Icon = Icon { name: upstream::icons::CIRCLE_X.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m15 9-6 6" /> <path d="m9 9 6 6" /></g>"# };
    pub static CLOSE: Icon = Icon { name: upstream::icons::CLOSE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18" /> <path d="m6 6 12 12" /></g>"# };
    pub static CHECKLIST: Icon = Icon { name: upstream::icons::CHECKLIST.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m3 17 2 2 4-4" /> <path d="m3 7 2 2 4-4" /> <path d="M13 6h8" /> <path d="M13 12h8" /> <path d="M13 18h8" /></g>"# };
    pub static TERMINAL: Icon = Icon { name: upstream::icons::TERMINAL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5" /> <line x1="12" x2="20" y1="19" y2="19" /></g>"# };
    pub static TERMINAL_ACTIVE: Icon = Icon { name: upstream::icons::TERMINAL_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m7 11 2-2-2-2" /> <path d="M11 13h4" /> <rect width="18" height="18" x="3" y="3" rx="2" ry="2" /></g>"# };
    pub static REVIEW: Icon = Icon { name: upstream::icons::REVIEW.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v14" /> <path d="M5 10h14" /> <path d="M5 21h14" /></g>"# };
    pub static REVIEW_ACTIVE: Icon = Icon { name: upstream::icons::REVIEW_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3" /> <circle cx="6" cy="6" r="3" /> <path d="M13 6h3a2 2 0 0 1 2 2v7" /> <path d="M11 18H8a2 2 0 0 1-2-2V9" /></g>"# };
    pub static EXPAND: Icon = Icon { name: upstream::icons::EXPAND.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9" /> <polyline points="9 21 3 21 3 15" /> <line x1="21" x2="14" y1="3" y2="10" /> <line x1="3" x2="10" y1="21" y2="14" /></g>"# };
    pub static COLLAPSE: Icon = Icon { name: upstream::icons::COLLAPSE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 14 10 14 10 20" /> <polyline points="20 10 14 10 14 4" /> <line x1="14" x2="21" y1="10" y2="3" /> <line x1="3" x2="10" y1="21" y2="14" /></g>"# };
    pub static CODE: Icon = Icon { name: upstream::icons::CODE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m18 16 4-4-4-4" /> <path d="m6 8-4 4 4 4" /> <path d="m14.5 4-5 16" /></g>"# };
    pub static CODE_LINES: Icon = Icon { name: upstream::icons::CODE_LINES.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 12.5 8 15l2 2.5" /> <path d="m14 12.5 2 2.5-2 2.5" /> <path d="M14 2v4a2 2 0 0 0 2 2h4" /> <path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z" /></g>"# };
    pub static CIRCLE_BAN_SIGN: Icon = Icon { name: upstream::icons::CIRCLE_BAN_SIGN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m4.9 4.9 14.2 14.2" /></g>"# };
    pub static CIRCLE_BAN_SIGN_BOLD: Icon = Icon { name: upstream::icons::CIRCLE_BAN_SIGN_BOLD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m4.9 4.9 14.2 14.2" /></g>"# };
    pub static EDIT_SMALL_2: Icon = Icon { name: upstream::icons::EDIT_SMALL_2.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" /> <path d="m15 5 4 4" /></g>"# };
    pub static EYE: Icon = Icon { name: upstream::icons::EYE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" /> <circle cx="12" cy="12" r="3" /></g>"# };
    pub static ENTER: Icon = Icon { name: upstream::icons::ENTER.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 10 4 15 9 20" /> <path d="M20 4v7a4 4 0 0 1-4 4H4" /></g>"# };
    pub static FOLDER: Icon = Icon { name: upstream::icons::FOLDER.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" /></g>"# };
    pub static FILE_TREE_ACTIVE: Icon = Icon { name: upstream::icons::FILE_TREE_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-2.5a1 1 0 0 1-.8-.4l-.9-1.2A1 1 0 0 0 15 3h-2a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M20 21a1 1 0 0 0 1-1v-3a1 1 0 0 0-1-1h-2.9a1 1 0 0 1-.88-.55l-.42-.85a1 1 0 0 0-.92-.6H13a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M3 5a2 2 0 0 0 2 2h3" /> <path d="M3 3v13a2 2 0 0 0 2 2h3" /></g>"# };
    pub static MAGNIFYING_GLASS: Icon = Icon { name: upstream::icons::MAGNIFYING_GLASS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8" /> <path d="m21 21-4.3-4.3" /></g>"# };
    pub static PLUS: Icon = Icon { name: upstream::icons::PLUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /> <path d="M12 5v14" /></g>"# };
    pub static NEW_SESSION: Icon = Icon { name: upstream::icons::NEW_SESSION.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" /> <path d="M18.375 2.625a1 1 0 0 1 3 3l-9.013 9.014a2 2 0 0 1-.853.505l-2.873.84a.5.5 0 0 1-.62-.62l.84-2.873a2 2 0 0 1 .506-.852z" /></g>"# };
    pub static NEW_SESSION_ACTIVE: Icon = Icon { name: upstream::icons::NEW_SESSION_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /> <path d="M12 7v6" /> <path d="M9 10h6" /></g>"# };
    pub static PENCIL_LINE: Icon = Icon { name: upstream::icons::PENCIL_LINE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9" /> <path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z" /> <path d="m15 5 3 3" /></g>"# };
    pub static MCP: Icon = Icon { name: upstream::icons::MCP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22v-5" /> <path d="M9 8V2" /> <path d="M15 8V2" /> <path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z" /></g>"# };
    pub static GLASSES: Icon = Icon { name: upstream::icons::GLASSES.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="15" r="4" /> <circle cx="18" cy="15" r="4" /> <path d="M14 15a2 2 0 0 0-2-2 2 2 0 0 0-2 2" /> <path d="M2.5 13 5 7c.7-1.3 1.4-2 3-2" /> <path d="M21.5 13 19 7c-.7-1.3-1.5-2-3-2" /></g>"# };
    pub static MAGNIFYING_GLASS_MENU: Icon = Icon { name: upstream::icons::MAGNIFYING_GLASS_MENU.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8" /> <path d="m21 21-4.3-4.3" /></g>"# };
    pub static TASK: Icon = Icon { name: upstream::icons::TASK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m3 17 2 2 4-4" /> <path d="m3 7 2 2 4-4" /> <path d="M13 6h8" /> <path d="M13 12h8" /> <path d="M13 18h8" /></g>"# };
    pub static STOP: Icon = Icon { name: upstream::icons::STOP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /></g>"# };
    pub static STATUS: Icon = Icon { name: upstream::icons::STATUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" /></g>"# };
    pub static STATUS_ACTIVE: Icon = Icon { name: upstream::icons::STATUS_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" x2="18" y1="20" y2="10" /> <line x1="12" x2="12" y1="20" y2="4" /> <line x1="6" x2="6" y1="20" y2="14" /></g>"# };
    pub static SIDEBAR: Icon = Icon { name: upstream::icons::SIDEBAR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /></g>"# };
    pub static SIDEBAR_ACTIVE: Icon = Icon { name: upstream::icons::SIDEBAR_ACTIVE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /> <path d="m16 15-3-3 3-3" /></g>"# };
    pub static LAYOUT_LEFT: Icon = Icon { name: upstream::icons::LAYOUT_LEFT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /></g>"# };
    pub static LAYOUT_LEFT_PARTIAL: Icon = Icon { name: upstream::icons::LAYOUT_LEFT_PARTIAL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /></g>"# };
    pub static LAYOUT_LEFT_FULL: Icon = Icon { name: upstream::icons::LAYOUT_LEFT_FULL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /></g>"# };
    pub static LAYOUT_RIGHT: Icon = Icon { name: upstream::icons::LAYOUT_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M15 3v18" /></g>"# };
    pub static LAYOUT_RIGHT_PARTIAL: Icon = Icon { name: upstream::icons::LAYOUT_RIGHT_PARTIAL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M15 3v18" /></g>"# };
    pub static LAYOUT_RIGHT_FULL: Icon = Icon { name: upstream::icons::LAYOUT_RIGHT_FULL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M15 3v18" /></g>"# };
    pub static OPEN_FILE: Icon = Icon { name: upstream::icons::OPEN_FILE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" /> <path d="M14 2v4a2 2 0 0 0 2 2h4" /></g>"# };
    pub static COMMENT: Icon = Icon { name: upstream::icons::COMMENT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></g>"# };
    pub static FOLDER_ADD_LEFT: Icon = Icon { name: upstream::icons::FOLDER_ADD_LEFT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 10v6" /> <path d="M9 13h6" /> <path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" /></g>"# };
    pub static GITHUB: Icon = Icon { name: upstream::icons::GITHUB.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4" /> <path d="M9 18c-4.51 2-5-2-7-2" /></g>"# };
    pub static DISCORD: Icon = Icon { name: upstream::icons::DISCORD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z" /> <path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1" /></g>"# };
    pub static LAYOUT_BOTTOM: Icon = Icon { name: upstream::icons::LAYOUT_BOTTOM.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M3 15h18" /></g>"# };
    pub static LAYOUT_BOTTOM_PARTIAL: Icon = Icon { name: upstream::icons::LAYOUT_BOTTOM_PARTIAL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M3 15h18" /></g>"# };
    pub static LAYOUT_BOTTOM_FULL: Icon = Icon { name: upstream::icons::LAYOUT_BOTTOM_FULL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M3 15h18" /></g>"# };
    pub static DOT_GRID: Icon = Icon { name: upstream::icons::DOT_GRID.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="1" /> <circle cx="19" cy="5" r="1" /> <circle cx="5" cy="5" r="1" /> <circle cx="12" cy="12" r="1" /> <circle cx="19" cy="12" r="1" /> <circle cx="5" cy="12" r="1" /> <circle cx="12" cy="19" r="1" /> <circle cx="19" cy="19" r="1" /> <circle cx="5" cy="19" r="1" /></g>"# };
    pub static CIRCLE_CHECK: Icon = Icon { name: upstream::icons::CIRCLE_CHECK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m9 12 2 2 4-4" /></g>"# };
    pub static CIRCLE_CHECK_BOLD: Icon = Icon { name: upstream::icons::CIRCLE_CHECK_BOLD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m9 12 2 2 4-4" /></g>"# };
    pub static COPY: Icon = Icon { name: upstream::icons::COPY.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2" /> <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /></g>"# };
    pub static CHECK: Icon = Icon { name: upstream::icons::CHECK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5" /></g>"# };
    pub static PHOTO: Icon = Icon { name: upstream::icons::PHOTO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" ry="2" /> <circle cx="9" cy="9" r="2" /> <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" /></g>"# };
    pub static SHARE: Icon = Icon { name: upstream::icons::SHARE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3" /> <circle cx="6" cy="12" r="3" /> <circle cx="18" cy="19" r="3" /> <line x1="8.59" x2="15.42" y1="13.51" y2="17.49" /> <line x1="15.41" x2="8.59" y1="6.51" y2="10.49" /></g>"# };
    pub static SHIELD: Icon = Icon { name: upstream::icons::SHIELD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z" /></g>"# };
    pub static DOWNLOAD: Icon = Icon { name: upstream::icons::DOWNLOAD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /> <polyline points="7 10 12 15 17 10" /> <line x1="12" x2="12" y1="15" y2="3" /></g>"# };
    pub static MENU: Icon = Icon { name: upstream::icons::MENU.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" x2="20" y1="12" y2="12" /> <line x1="4" x2="20" y1="6" y2="6" /> <line x1="4" x2="20" y1="18" y2="18" /></g>"# };
    pub static SERVER: Icon = Icon { name: upstream::icons::SERVER.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="8" x="2" y="2" rx="2" ry="2" /> <rect width="20" height="8" x="2" y="14" rx="2" ry="2" /> <line x1="6" x2="6.01" y1="6" y2="6" /> <line x1="6" x2="6.01" y1="18" y2="18" /></g>"# };
    pub static BRANCH: Icon = Icon { name: upstream::icons::BRANCH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="6" x2="6" y1="3" y2="15" /> <circle cx="18" cy="6" r="3" /> <circle cx="6" cy="18" r="3" /> <path d="M18 9a9 9 0 0 1-9 9" /></g>"# };
    pub static EDIT: Icon = Icon { name: upstream::icons::EDIT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" /> <path d="M18.375 2.625a1 1 0 0 1 3 3l-9.013 9.014a2 2 0 0 1-.853.505l-2.873.84a.5.5 0 0 1-.62-.62l.84-2.873a2 2 0 0 1 .506-.852z" /></g>"# };
    pub static HELP: Icon = Icon { name: upstream::icons::HELP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" /> <path d="M12 17h.01" /></g>"# };
    pub static HELP_BOLD: Icon = Icon { name: upstream::icons::HELP_BOLD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" /> <path d="M12 17h.01" /></g>"# };
    pub static SETTINGS_GEAR: Icon = Icon { name: upstream::icons::SETTINGS_GEAR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" /> <circle cx="12" cy="12" r="3" /></g>"# };
    pub static CLOUD_UPLOAD: Icon = Icon { name: upstream::icons::CLOUD_UPLOAD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 13v8" /> <path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242" /> <path d="m8 17 4-4 4 4" /></g>"# };
    pub static TRASH: Icon = Icon { name: upstream::icons::TRASH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18" /> <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" /> <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" /></g>"# };
    pub static SLIDERS: Icon = Icon { name: upstream::icons::SLIDERS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="21" x2="14" y1="4" y2="4" /> <line x1="10" x2="3" y1="4" y2="4" /> <line x1="21" x2="12" y1="12" y2="12" /> <line x1="8" x2="3" y1="12" y2="12" /> <line x1="21" x2="16" y1="20" y2="20" /> <line x1="12" x2="3" y1="20" y2="20" /> <line x1="14" x2="14" y1="2" y2="6" /> <line x1="8" x2="8" y1="10" y2="14" /> <line x1="16" x2="16" y1="18" y2="22" /></g>"# };
    pub static KEYBOARD: Icon = Icon { name: upstream::icons::KEYBOARD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 8h.01" /> <path d="M12 12h.01" /> <path d="M14 8h.01" /> <path d="M16 12h.01" /> <path d="M18 8h.01" /> <path d="M6 8h.01" /> <path d="M7 16h10" /> <path d="M8 12h.01" /> <rect width="20" height="16" x="2" y="4" rx="2" /></g>"# };
    pub static SELECTOR: Icon = Icon { name: upstream::icons::SELECTOR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m7 15 5 5 5-5" /> <path d="m7 9 5-5 5 5" /></g>"# };
    pub static ARROW_DOWN_TO_LINE: Icon = Icon { name: upstream::icons::ARROW_DOWN_TO_LINE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17V3" /> <path d="m6 11 6 6 6-6" /> <path d="M19 21H5" /></g>"# };
    pub static WARNING: Icon = Icon { name: upstream::icons::WARNING.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" /> <path d="M12 9v4" /> <path d="M12 17h.01" /></g>"# };
    pub static WARNING_BOLD: Icon = Icon { name: upstream::icons::WARNING_BOLD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" /> <path d="M12 9v4" /> <path d="M12 17h.01" /></g>"# };
    pub static RESET: Icon = Icon { name: upstream::icons::RESET.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /> <path d="M3 3v5h5" /></g>"# };
    pub static LINK: Icon = Icon { name: upstream::icons::LINK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" /> <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" /></g>"# };
    pub static PROVIDERS: Icon = Icon { name: upstream::icons::PROVIDERS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6.3 20.3a2.4 2.4 0 0 0 3.4 0L12 18l-6-6-2.3 2.3a2.4 2.4 0 0 0 0 3.4Z" /> <path d="m2 22 3-3" /> <path d="M7.5 13.5 10 11" /> <path d="M10.5 16.5 13 14" /> <path d="m18 3-4 4h6l-4 4" /></g>"# };
    pub static MODELS: Icon = Icon { name: upstream::icons::MODELS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.97 12.92A2 2 0 0 0 2 14.63v3.24a2 2 0 0 0 .97 1.71l3 1.8a2 2 0 0 0 2.06 0L12 19v-5.5l-5-3-4.03 2.42Z" /> <path d="m7 16.5-4.74-2.85" /> <path d="m7 16.5 5-3" /> <path d="M7 16.5v5.17" /> <path d="M12 13.5V19l3.97 2.38a2 2 0 0 0 2.06 0l3-1.8a2 2 0 0 0 .97-1.71v-3.24a2 2 0 0 0-.97-1.71L17 10.5l-5 3Z" /> <path d="m17 16.5-5-3" /> <path d="m17 16.5 4.74-2.85" /> <path d="M17 16.5v5.17" /> <path d="M7.97 4.42A2 2 0 0 0 7 6.13v4.37l5 3 5-3V6.13a2 2 0 0 0-.97-1.71l-3-1.8a2 2 0 0 0-2.06 0l-3 1.8Z" /> <path d="M12 8 7.26 5.15" /> <path d="m12 8 4.74-2.85" /> <path d="M12 13.5V8" /></g>"# };
    pub static APPEARANCE: Icon = Icon { name: upstream::icons::APPEARANCE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="13.5" cy="6.5" r=".5" fill="currentColor" /> <circle cx="17.5" cy="10.5" r=".5" fill="currentColor" /> <circle cx="8.5" cy="7.5" r=".5" fill="currentColor" /> <circle cx="6.5" cy="12.5" r=".5" fill="currentColor" /> <path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z" /></g>"# };
    pub static NOTIFICATIONS: Icon = Icon { name: upstream::icons::NOTIFICATIONS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.268 21a2 2 0 0 0 3.464 0" /> <path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326" /></g>"# };
    pub static EXTENSIONS: Icon = Icon { name: upstream::icons::EXTENSIONS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="7" height="7" x="14" y="3" rx="1" /> <path d="M10 21V8a1 1 0 0 0-1-1H4a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-5a1 1 0 0 0-1-1H3" /></g>"# };
    pub static CUBE: Icon = Icon { name: upstream::icons::CUBE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" /> <path d="m3.3 7 8.7 5 8.7-5" /> <path d="M12 22V12" /></g>"# };
    pub static POST_SKILL: Icon = Icon { name: upstream::icons::POST_SKILL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 12h-5" /> <path d="M15 8h-5" /> <path d="M19 17V5a2 2 0 0 0-2-2H4" /> <path d="M8 21h12a2 2 0 0 0 2-2v-1a1 1 0 0 0-1-1H11a1 1 0 0 0-1 1v1a2 2 0 1 1-4 0V5a2 2 0 1 0-4 0v2a1 1 0 0 0 1 1h3" /></g>"# };
    pub static OUTLINE_LIST_CHANGELOG: Icon = Icon { name: upstream::icons::OUTLINE_LIST_CHANGELOG.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /> <path d="M3 3v5h5" /> <path d="M12 7v5l4 2" /></g>"# };
    pub static OUTLINE_PAIR: Icon = Icon { name: upstream::icons::OUTLINE_PAIR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 17H7A5 5 0 0 1 7 7h2" /> <path d="M15 7h2a5 5 0 1 1 0 10h-2" /> <line x1="8" x2="16" y1="12" y2="12" /></g>"# };
    pub static LOCK: Icon = Icon { name: upstream::icons::LOCK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2" ry="2" /> <path d="M7 11V7a5 5 0 0 1 10 0v4" /></g>"# };
    pub static GLOBE: Icon = Icon { name: upstream::icons::GLOBE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" /> <path d="M2 12h20" /></g>"# };
    pub static SELECT_ELEMENT: Icon = Icon { name: upstream::icons::SELECT_ELEMENT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z" /></g>"# };
    pub static FLASK: Icon = Icon { name: upstream::icons::FLASK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2" /> <path d="M6.453 15h11.094" /> <path d="M8.5 2h7" /></g>"# };
    pub static GRID_PLUS: Icon = Icon { name: upstream::icons::GRID_PLUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="7" height="7" x="3" y="3" rx="1" /> <rect width="7" height="7" x="14" y="3" rx="1" /> <rect width="7" height="7" x="14" y="14" rx="1" /> <rect width="7" height="7" x="3" y="14" rx="1" /></g>"# };
    pub static INFO: Icon = Icon { name: upstream::icons::INFO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M12 16v-4" /> <path d="M12 8h.01" /></g>"# };
    pub static CIRCLE_EXCLAMATION: Icon = Icon { name: upstream::icons::CIRCLE_EXCLAMATION.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <line x1="12" x2="12" y1="8" y2="12" /> <line x1="12" x2="12.01" y1="16" y2="16" /></g>"# };
    pub static OUTLINE_MAGNIFIER_MINUS: Icon = Icon { name: upstream::icons::OUTLINE_MAGNIFIER_MINUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8" /> <line x1="21" x2="16.65" y1="21" y2="16.65" /> <line x1="8" x2="14" y1="11" y2="11" /></g>"# };
    pub static OUTLINE_MAGNIFIER_PLUS: Icon = Icon { name: upstream::icons::OUTLINE_MAGNIFIER_PLUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8" /> <line x1="21" x2="16.65" y1="21" y2="16.65" /> <line x1="11" x2="11" y1="8" y2="14" /> <line x1="8" x2="14" y1="11" y2="11" /></g>"# };
    pub static MINUS: Icon = Icon { name: upstream::icons::MINUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /></g>"# };
    pub static MONITOR: Icon = Icon { name: upstream::icons::MONITOR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="14" x="2" y="3" rx="2" /> <line x1="8" x2="16" y1="21" y2="21" /> <line x1="12" x2="12" y1="17" y2="21" /></g>"# };
    pub static WORKSPACE_NEW: Icon = Icon { name: upstream::icons::WORKSPACE_NEW.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 10v6" /> <path d="M9 13h6" /> <path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" /></g>"# };
    pub static WORKSPACE: Icon = Icon { name: upstream::icons::WORKSPACE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 17a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3.9a2 2 0 0 1-1.69-.9l-.81-1.2a2 2 0 0 0-1.67-.9H8a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2Z" /> <path d="M2 8v11a2 2 0 0 0 2 2h14" /></g>"# };
    pub static OUTLINE_WORKTREE: Icon = Icon { name: upstream::icons::OUTLINE_WORKTREE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="18" r="3" /> <circle cx="6" cy="6" r="3" /> <circle cx="18" cy="6" r="3" /> <path d="M18 9v2c0 .6-.4 1-1 1H7c-.6 0-1-.4-1-1V9" /> <path d="M12 12v3" /></g>"# };
    pub static OUTLINE_DOTS: Icon = Icon { name: upstream::icons::OUTLINE_DOTS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1" /> <circle cx="19" cy="12" r="1" /> <circle cx="5" cy="12" r="1" /></g>"# };
    pub static OUTLINE_EXPAND: Icon = Icon { name: upstream::icons::OUTLINE_EXPAND.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9" /> <polyline points="9 21 3 21 3 15" /> <line x1="21" x2="14" y1="3" y2="10" /> <line x1="3" x2="10" y1="21" y2="14" /></g>"# };
    pub static FILETREE: Icon = Icon { name: upstream::icons::FILETREE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-2.5a1 1 0 0 1-.8-.4l-.9-1.2A1 1 0 0 0 15 3h-2a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M20 21a1 1 0 0 0 1-1v-3a1 1 0 0 0-1-1h-2.9a1 1 0 0 1-.88-.55l-.42-.85a1 1 0 0 0-.92-.6H13a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M3 5a2 2 0 0 0 2 2h3" /> <path d="M3 3v13a2 2 0 0 0 2 2h3" /></g>"# };
    pub static SPLIT: Icon = Icon { name: upstream::icons::SPLIT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M12 3v18" /></g>"# };
    pub static UNIFIED: Icon = Icon { name: upstream::icons::UNIFIED.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M3 12h18" /></g>"# };
    pub static WINDOW_ANALYTICS: Icon = Icon { name: upstream::icons::WINDOW_ANALYTICS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v16a2 2 0 0 0 2 2h16" /> <path d="m19 9-5 5-4-4-3 3" /></g>"# };
    pub static OUTLINE_CODE_BRACKETS: Icon = Icon { name: upstream::icons::OUTLINE_CODE_BRACKETS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6" /> <polyline points="8 6 2 12 8 18" /></g>"# };
    pub static OUTLINE_QUOTE: Icon = Icon { name: upstream::icons::OUTLINE_QUOTE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z" /> <path d="M5 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z" /></g>"# };
    pub static OUTLINE_ARROW_UP_RIGHT: Icon = Icon { name: upstream::icons::OUTLINE_ARROW_UP_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h10v10" /> <path d="M7 17 17 7" /></g>"# };
    pub static OUTLINE_GLOBE_PLUS: Icon = Icon { name: upstream::icons::OUTLINE_GLOBE_PLUS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" /> <path d="M2 12h20" /></g>"# };
    pub static OUTLINE_COOKIE: Icon = Icon { name: upstream::icons::OUTLINE_COOKIE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a10 10 0 1 0 10 10 4 4 0 0 1-5-5 4 4 0 0 1-5-5" /> <path d="M8.5 8.5v.01" /> <path d="M16 15.5v.01" /> <path d="M12 12v.01" /> <path d="M11 17v.01" /> <path d="M7 14v.01" /></g>"# };
    pub static ARROW_UP_RIGHT: Icon = Icon { name: upstream::icons::ARROW_UP_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h10v10" /> <path d="M7 17 17 7" /></g>"# };
    pub static OUTLINE_SQUARE_ARROW: Icon = Icon { name: upstream::icons::OUTLINE_SQUARE_ARROW.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h6" /> <path d="m21 3-9 9" /> <path d="M15 3h6v6" /></g>"# };
    pub static OUTLINE_ARROW_TO_CORNER_TOP_RIGHT: Icon = Icon { name: upstream::icons::OUTLINE_ARROW_TO_CORNER_TOP_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h10v10" /> <path d="M7 17 17 7" /></g>"# };
    pub static OUTLINE_MAXIMIZE: Icon = Icon { name: upstream::icons::OUTLINE_MAXIMIZE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3H5a2 2 0 0 0-2 2v3" /> <path d="M21 8V5a2 2 0 0 0-2-2h-3" /> <path d="M3 16v3a2 2 0 0 0 2 2h3" /> <path d="M16 21h3a2 2 0 0 0 2-2v-3" /></g>"# };
    pub static OUTLINE_HEXAGONAL_WARNING: Icon = Icon { name: upstream::icons::OUTLINE_HEXAGONAL_WARNING.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16h.01" /> <path d="M12 8v4" /> <path d="M15.312 2a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586l-4.688-4.688A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2z" /></g>"# };
    pub static OUTLINE_SHARE: Icon = Icon { name: upstream::icons::OUTLINE_SHARE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3" /> <circle cx="6" cy="12" r="3" /> <circle cx="18" cy="19" r="3" /> <line x1="8.59" x2="15.42" y1="13.51" y2="17.49" /> <line x1="15.41" x2="8.59" y1="6.51" y2="10.49" /></g>"# };
    pub static OUTLINE_EYE_SLASH: Icon = Icon { name: upstream::icons::OUTLINE_EYE_SLASH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" /> <path d="M14.084 14.158a3 3 0 0 1-4.242-4.242" /> <path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" /> <path d="m2 2 20 20" /></g>"# };
    pub static REFRESH: Icon = Icon { name: upstream::icons::REFRESH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" /> <path d="M21 3v5h-5" /> <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" /> <path d="M8 16H3v5" /></g>"# };
    pub static FILL_TRIANGLE_DOWN: Icon = Icon { name: upstream::icons::FILL_TRIANGLE_DOWN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6" /></g>"# };
    pub static WAVEFORM: Icon = Icon { name: upstream::icons::WAVEFORM.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 10v3" /> <path d="M6 6v11" /> <path d="M10 3v18" /> <path d="M14 8v7" /> <path d="M18 5v13" /> <path d="M22 10v3" /></g>"# };
    pub static OUTLINE_STEER: Icon = Icon { name: upstream::icons::OUTLINE_STEER.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 14 20 9 15 4" /> <path d="M4 20v-7a4 4 0 0 1 4-4h12" /></g>"# };
    pub static OUTLINE_WAVE_AUDIO: Icon = Icon { name: upstream::icons::OUTLINE_WAVE_AUDIO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 13a2 2 0 0 0 2-2V7a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0V4a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0v-4a2 2 0 0 1 2-2" /></g>"# };
    pub static OUTLINE_TEXT: Icon = Icon { name: upstream::icons::OUTLINE_TEXT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 7 4 4 20 4 20 7" /> <line x1="9" x2="15" y1="20" y2="20" /> <line x1="12" x2="12" y1="4" y2="20" /></g>"# };
    pub static OUTLINE_PHOTO: Icon = Icon { name: upstream::icons::OUTLINE_PHOTO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2" ry="2" /> <circle cx="9" cy="9" r="2" /> <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" /></g>"# };
    pub static FILE_DOCUMENT: Icon = Icon { name: upstream::icons::FILE_DOCUMENT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" /> <path d="M14 2v4a2 2 0 0 0 2 2h4" /> <path d="M10 9H8" /> <path d="M16 13H8" /> <path d="M16 17H8" /></g>"# };
    pub static OUTLINE_AUDIO: Icon = Icon { name: upstream::icons::OUTLINE_AUDIO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a9 9 0 0 1 18 0v7a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3" /></g>"# };
    pub static OUTLINE_VIDEO: Icon = Icon { name: upstream::icons::OUTLINE_VIDEO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5" /> <rect x="2" y="6" width="14" height="12" rx="2" /></g>"# };
    pub static OUTLINE_BRAIN: Icon = Icon { name: upstream::icons::OUTLINE_BRAIN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z" /> <path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z" /> <path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4" /> <path d="M17.599 6.5a3 3 0 0 0 .399-1.375" /> <path d="M6.003 5.125A3 3 0 0 0 6.401 6.5" /> <path d="M3.477 10.896a4 4 0 0 1 .585-.396" /> <path d="M19.938 10.5a4 4 0 0 1 .585.396" /> <path d="M6 18a4 4 0 0 1-1.967-.516" /> <path d="M19.967 17.484A4 4 0 0 1 18 18" /></g>"# };
    pub static CLOSE_SMALL: Icon = Icon { name: upstream::icons::CLOSE_SMALL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18" /> <path d="m6 6 12 12" /></g>"# };
    pub static XMARK_SMALL: Icon = Icon { name: upstream::icons::XMARK_SMALL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18" /> <path d="m6 6 12 12" /></g>"# };
    pub static OUTLINE_XMARK: Icon = Icon { name: upstream::icons::OUTLINE_XMARK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18" /> <path d="m6 6 12 12" /></g>"# };
    pub static CIRCLE_XMARK: Icon = Icon { name: upstream::icons::CIRCLE_XMARK.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="m15 9-6 6" /> <path d="m9 9 6 6" /></g>"# };
    pub static CHECK_SMALL: Icon = Icon { name: upstream::icons::CHECK_SMALL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5" /></g>"# };
    pub static OUTLINE_COPY: Icon = Icon { name: upstream::icons::OUTLINE_COPY.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2" /> <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /></g>"# };
    pub static CODE_SLASH: Icon = Icon { name: upstream::icons::CODE_SLASH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m18 16 4-4-4-4" /> <path d="m6 8-4 4 4 4" /> <path d="m14.5 4-5 16" /></g>"# };
    pub static OUTLINE_SLIDERS: Icon = Icon { name: upstream::icons::OUTLINE_SLIDERS.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="21" x2="14" y1="4" y2="4" /> <line x1="10" x2="3" y1="4" y2="4" /> <line x1="21" x2="12" y1="12" y2="12" /> <line x1="8" x2="3" y1="12" y2="12" /> <line x1="21" x2="16" y1="20" y2="20" /> <line x1="12" x2="3" y1="20" y2="20" /> <line x1="14" x2="14" y1="2" y2="6" /> <line x1="8" x2="8" y1="10" y2="14" /> <line x1="16" x2="16" y1="18" y2="22" /></g>"# };
    pub static OUTLINE_TRASH: Icon = Icon { name: upstream::icons::OUTLINE_TRASH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18" /> <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" /> <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" /></g>"# };
    pub static OUTLINE_GLOBE: Icon = Icon { name: upstream::icons::OUTLINE_GLOBE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10" /> <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" /> <path d="M2 12h20" /></g>"# };
    pub static ARROW_UNDO_DOWN: Icon = Icon { name: upstream::icons::ARROW_UNDO_DOWN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14 4 9l5-5" /> <path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" /></g>"# };
    pub static OUTLINE_RESET: Icon = Icon { name: upstream::icons::OUTLINE_RESET.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /> <path d="M3 3v5h5" /></g>"# };
    pub static OUTLINE_UNDO: Icon = Icon { name: upstream::icons::OUTLINE_UNDO.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14 4 9l5-5" /> <path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" /></g>"# };
    pub static WINDOW_CURSOR: Icon = Icon { name: upstream::icons::WINDOW_CURSOR.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2" /> <path d="M10 4v4" /> <path d="M2 8h20" /> <path d="M6 4v4" /></g>"# };
    pub static GRADUATION_CAP: Icon = Icon { name: upstream::icons::GRADUATION_CAP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0z" /> <path d="M22 10v6" /> <path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5" /></g>"# };
    pub static OUTLINE_EYE: Icon = Icon { name: upstream::icons::OUTLINE_EYE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" /> <circle cx="12" cy="12" r="3" /></g>"# };
    pub static BRANCH_OUT: Icon = Icon { name: upstream::icons::BRANCH_OUT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="6" x2="6" y1="3" y2="15" /> <circle cx="18" cy="6" r="3" /> <circle cx="6" cy="18" r="3" /> <path d="M18 9a9 9 0 0 1-9 9" /></g>"# };
    pub static PLUS_SMALL: Icon = Icon { name: upstream::icons::PLUS_SMALL.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /> <path d="M12 5v14" /></g>"# };
    pub static DASH: Icon = Icon { name: upstream::icons::DASH.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /></g>"# };
    pub static DASH_BOLD: Icon = Icon { name: upstream::icons::DASH_BOLD.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /></g>"# };
    pub static FILE_TREE: Icon = Icon { name: upstream::icons::FILE_TREE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-2.5a1 1 0 0 1-.8-.4l-.9-1.2A1 1 0 0 0 15 3h-2a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M20 21a1 1 0 0 0 1-1v-3a1 1 0 0 0-1-1h-2.9a1 1 0 0 1-.88-.55l-.42-.85a1 1 0 0 0-.92-.6H13a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1Z" /> <path d="M3 5a2 2 0 0 0 2 2h3" /> <path d="M3 3v13a2 2 0 0 0 2 2h3" /></g>"# };
    pub static BUBBLE_5: Icon = Icon { name: upstream::icons::BUBBLE_5.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z" /> <path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1" /></g>"# };
    pub static SPEECH_BUBBLE: Icon = Icon { name: upstream::icons::SPEECH_BUBBLE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z" /></g>"# };
    pub static SQUARE_ARROW_TOP_RIGHT: Icon = Icon { name: upstream::icons::SQUARE_ARROW_TOP_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h6" /> <path d="m21 3-9 9" /> <path d="M15 3h6v6" /></g>"# };
    pub static CONSOLE: Icon = Icon { name: upstream::icons::CONSOLE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5" /> <line x1="12" x2="20" y1="19" y2="19" /></g>"# };
    pub static OUTLINE_CONSOLE: Icon = Icon { name: upstream::icons::OUTLINE_CONSOLE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5" /> <line x1="12" x2="20" y1="19" y2="19" /></g>"# };
    pub static OUTLINE_CHEVRON_DOWN: Icon = Icon { name: upstream::icons::OUTLINE_CHEVRON_DOWN.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6" /></g>"# };
    pub static OUTLINE_CHEVRON_RIGHT: Icon = Icon { name: upstream::icons::OUTLINE_CHEVRON_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6" /></g>"# };
    pub static OUTLINE_ARROW_LEFT: Icon = Icon { name: upstream::icons::OUTLINE_ARROW_LEFT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 19-7-7 7-7" /> <path d="M19 12H5" /></g>"# };
    pub static OUTLINE_ARROW_RIGHT: Icon = Icon { name: upstream::icons::OUTLINE_ARROW_RIGHT.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14" /> <path d="m12 5 7 7-7 7" /></g>"# };
    pub static TEXT_WRAP: Icon = Icon { name: upstream::icons::TEXT_WRAP.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="3" x2="21" y1="6" y2="6" /> <path d="M3 12h15a3 3 0 1 1 0 6h-4" /> <polyline points="16 16 14 18 16 20" /> <line x1="3" x2="10" y1="18" y2="18" /></g>"# };
    pub static OUTLINE_ROTATE_CLOCKWISE: Icon = Icon { name: upstream::icons::OUTLINE_ROTATE_CLOCKWISE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" /> <path d="M21 3v5h-5" /></g>"# };
    pub static OUTLINE_BROWSER_ANNOTATE: Icon = Icon { name: upstream::icons::OUTLINE_BROWSER_ANNOTATE.name, view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z" /></g>"# };
    pub static PROJECT_FOLDER: Icon = Icon { name: "project-folder", view: 24.0, body: r#"<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2" /></g>"# };
    pub static ALL: &[&Icon] = &[
        &ALIGN_RIGHT,
        &ARROW_UP,
        &ARROW_LEFT,
        &ARROW_RIGHT,
        &ARCHIVE,
        &PROMPT,
        &BRAIN,
        &FORK,
        &WORKSPACE_ISOLATED,
        &BULLET_LIST,
        &CHEVRON_DOWN,
        &CHEVRON_LEFT,
        &CHEVRON_RIGHT,
        &CHEVRON_GRABBER_VERTICAL,
        &CHEVRON_DOUBLE_RIGHT,
        &CIRCLE_X,
        &CLOSE,
        &CHECKLIST,
        &TERMINAL,
        &TERMINAL_ACTIVE,
        &REVIEW,
        &REVIEW_ACTIVE,
        &EXPAND,
        &COLLAPSE,
        &CODE,
        &CODE_LINES,
        &CIRCLE_BAN_SIGN,
        &CIRCLE_BAN_SIGN_BOLD,
        &EDIT_SMALL_2,
        &EYE,
        &ENTER,
        &FOLDER,
        &FILE_TREE_ACTIVE,
        &MAGNIFYING_GLASS,
        &PLUS,
        &NEW_SESSION,
        &NEW_SESSION_ACTIVE,
        &PENCIL_LINE,
        &MCP,
        &GLASSES,
        &MAGNIFYING_GLASS_MENU,
        &TASK,
        &STOP,
        &STATUS,
        &STATUS_ACTIVE,
        &SIDEBAR,
        &SIDEBAR_ACTIVE,
        &LAYOUT_LEFT,
        &LAYOUT_LEFT_PARTIAL,
        &LAYOUT_LEFT_FULL,
        &LAYOUT_RIGHT,
        &LAYOUT_RIGHT_PARTIAL,
        &LAYOUT_RIGHT_FULL,
        &OPEN_FILE,
        &COMMENT,
        &FOLDER_ADD_LEFT,
        &GITHUB,
        &DISCORD,
        &LAYOUT_BOTTOM,
        &LAYOUT_BOTTOM_PARTIAL,
        &LAYOUT_BOTTOM_FULL,
        &DOT_GRID,
        &CIRCLE_CHECK,
        &CIRCLE_CHECK_BOLD,
        &COPY,
        &CHECK,
        &PHOTO,
        &SHARE,
        &SHIELD,
        &DOWNLOAD,
        &MENU,
        &SERVER,
        &BRANCH,
        &EDIT,
        &HELP,
        &HELP_BOLD,
        &SETTINGS_GEAR,
        &CLOUD_UPLOAD,
        &TRASH,
        &SLIDERS,
        &KEYBOARD,
        &SELECTOR,
        &ARROW_DOWN_TO_LINE,
        &WARNING,
        &WARNING_BOLD,
        &RESET,
        &LINK,
        &PROVIDERS,
        &MODELS,
        &APPEARANCE,
        &NOTIFICATIONS,
        &EXTENSIONS,
        &CUBE,
        &POST_SKILL,
        &OUTLINE_LIST_CHANGELOG,
        &OUTLINE_PAIR,
        &LOCK,
        &GLOBE,
        &SELECT_ELEMENT,
        &FLASK,
        &GRID_PLUS,
        &INFO,
        &CIRCLE_EXCLAMATION,
        &OUTLINE_MAGNIFIER_MINUS,
        &OUTLINE_MAGNIFIER_PLUS,
        &MINUS,
        &MONITOR,
        &WORKSPACE_NEW,
        &WORKSPACE,
        &OUTLINE_WORKTREE,
        &OUTLINE_DOTS,
        &OUTLINE_EXPAND,
        &FILETREE,
        &SPLIT,
        &UNIFIED,
        &WINDOW_ANALYTICS,
        &OUTLINE_CODE_BRACKETS,
        &OUTLINE_QUOTE,
        &OUTLINE_ARROW_UP_RIGHT,
        &OUTLINE_GLOBE_PLUS,
        &OUTLINE_COOKIE,
        &ARROW_UP_RIGHT,
        &OUTLINE_SQUARE_ARROW,
        &OUTLINE_ARROW_TO_CORNER_TOP_RIGHT,
        &OUTLINE_MAXIMIZE,
        &OUTLINE_HEXAGONAL_WARNING,
        &OUTLINE_SHARE,
        &OUTLINE_EYE_SLASH,
        &REFRESH,
        &FILL_TRIANGLE_DOWN,
        &WAVEFORM,
        &OUTLINE_STEER,
        &OUTLINE_WAVE_AUDIO,
        &OUTLINE_TEXT,
        &OUTLINE_PHOTO,
        &FILE_DOCUMENT,
        &OUTLINE_AUDIO,
        &OUTLINE_VIDEO,
        &OUTLINE_BRAIN,
        &CLOSE_SMALL,
        &XMARK_SMALL,
        &OUTLINE_XMARK,
        &CIRCLE_XMARK,
        &CHECK_SMALL,
        &OUTLINE_COPY,
        &CODE_SLASH,
        &OUTLINE_SLIDERS,
        &OUTLINE_TRASH,
        &OUTLINE_GLOBE,
        &ARROW_UNDO_DOWN,
        &OUTLINE_RESET,
        &OUTLINE_UNDO,
        &WINDOW_CURSOR,
        &GRADUATION_CAP,
        &OUTLINE_EYE,
        &BRANCH_OUT,
        &PLUS_SMALL,
        &DASH,
        &DASH_BOLD,
        &FILE_TREE,
        &BUBBLE_5,
        &SPEECH_BUBBLE,
        &SQUARE_ARROW_TOP_RIGHT,
        &CONSOLE,
        &OUTLINE_CONSOLE,
        &OUTLINE_CHEVRON_DOWN,
        &OUTLINE_CHEVRON_RIGHT,
        &OUTLINE_ARROW_LEFT,
        &OUTLINE_ARROW_RIGHT,
        &TEXT_WRAP,
        &OUTLINE_ROTATE_CLOCKWISE,
        &OUTLINE_BROWSER_ANNOTATE,
        &PROJECT_FOLDER,
    ];
}
