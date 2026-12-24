//! Settings page routing metadata (`settings/route.ts`, `settings/pages.ts`): root tabs,
//! plugin pages, project sub-pages, rail labels, and icons.

use opencode_i18n::t;
use rune::Icon;
use rune_theme_opencode::icons as ic;

use super::project;

/// A page of Settings: Desktop's root tabs (`SettingsRootTab`), a plugin's page, or a project's tab.
#[derive(Clone, Debug, Default, PartialEq, Eq, Hash)]
pub enum Page {
    Providers,
    Models,
    Roles,
    Extensions,
    Projects,
    Worktrees,
    /// Preferences (`general`).
    #[default]
    General,
    Appearance,
    Notifications,
    Shortcuts,
    Servers,
    Experimental,
    About,
    /// A plugin's own page (`SettingsPage` without a host page), by its contribution key.
    Plugin(String),
    /// A project's own pages (`SettingsProjectView`), by its folder.
    Project(String, project::Tab),
}

impl Page {
    /// The tab id Desktop's route names it by (`?tab=`), for settings search and plugins.
    pub fn id(&self) -> &str {
        match self {
            Page::Providers => "providers",
            Page::Models => "models",
            Page::Roles => "roles",
            Page::Extensions => "extensions",
            Page::Projects => "projects",
            Page::Worktrees => "workspaces",
            Page::General => "general",
            Page::Appearance => "appearance",
            Page::Notifications => "notifications",
            Page::Shortcuts => "shortcuts",
            Page::Servers => "servers",
            Page::Experimental => "experimental",
            Page::About => "about",
            Page::Plugin(id) => id,
            Page::Project(_, tab) => tab.id(),
        }
    }

    /// The page tab `id` names; a plugin's page otherwise. `plugins` for the old Plugins page,
    /// which is Extensions' Plugins tab now.
    pub fn parse(id: &str) -> Page {
        match id {
            "providers" => Page::Providers,
            "models" => Page::Models,
            "roles" => Page::Roles,
            "extensions" | "plugins" => Page::Extensions,
            "projects" => Page::Projects,
            "workspaces" | "worktrees" => Page::Worktrees,
            "general" | "preferences" | "" => Page::General,
            "appearance" => Page::Appearance,
            "notifications" => Page::Notifications,
            "shortcuts" | "keybinds" => Page::Shortcuts,
            "servers" | "server" => Page::Servers,
            "experimental" => Page::Experimental,
            "about" => Page::About,
            // A project's page names no project; its list stands in.
            "project-general" | "project-workspaces" | "project-extensions" => Page::Projects,
            other => Page::Plugin(other.to_owned()),
        }
    }

    /// Its name (`pageLabels`), as settings search places a result.
    pub fn label(&self) -> &'static str {
        match self {
            Page::Providers => t!("settings.providers.title"),
            Page::Models => t!("settings.models.title"),
            Page::Roles => t!("settings.roles.title"),
            Page::Extensions => t!("settings.tab.extensions"),
            Page::Projects => t!("settings.tab.projects"),
            Page::Worktrees => t!("settings.tab.workspaces"),
            Page::General => t!("settings.tab.preferences"),
            Page::Appearance => t!("settings.general.section.appearance"),
            Page::Notifications => t!("settings.tab.notifications"),
            Page::Shortcuts => t!("settings.shortcuts.title"),
            Page::Servers => t!("settings.section.server"),
            Page::Experimental => t!("settings.tab.experimental"),
            Page::About => t!("settings.tab.about"),
            Page::Plugin(_) => "",
            Page::Project(_, tab) => tab.label(),
        }
    }

    /// Its name in the rail (`rootClientTabs`, `serverTabs`), which calls Shortcuts by its short name.
    pub fn tab_label(&self) -> &'static str {
        match self {
            Page::Shortcuts => t!("settings.tab.shortcuts"),
            other => other.label(),
        }
    }

    /// It shows one server's settings (`serverTabs` and a project's pages): Settings' own server
    /// ([`super::servers::Scope`]), with the switcher, or the unavailable page while it can't load.
    pub fn per_server(&self) -> bool {
        matches!(
            self,
            Page::Providers | Page::Models | Page::Roles | Page::Extensions | Page::Projects | Page::Worktrees | Page::Project(..)
        )
    }

    /// Its rail icon (`pageIcons`).
    pub fn icon(&self) -> &'static Icon {
        match self {
            Page::Providers => &rune::Icon { name:"arc-Providers", view:24.0, body:r#"<path d="M3 12a5 5 0 0 1 5-5h3M13 17h3a5 5 0 0 0 5-5M8 12h8M16 3v5M13.5 5.5h5M5 16v5M2.5 18.5h5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Models => &rune::Icon { name:"arc-Models", view:24.0, body:r#"<path d="M12 2 22 7 12 12 2 7Z M2 12l10 5 10-5M2 17l10 5 10-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Roles => &ic::OUTLINE_BRAIN,
            Page::Extensions | Page::Plugin(_) => &rune::Icon { name:"arc-Extensions", view:24.0, body:r#"<path d="M3 3h7v7H3zM3 14h7v7H3zM14 14h7v7h-7zM17.5 3v7M14 6.5h7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Projects => &rune::Icon { name:"arc-Projects", view:24.0, body:r#"<path d="M2 8V6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Worktrees => &rune::Icon { name:"arc-Worktrees", view:24.0, body:r#"<path d="M6 3v12M6 15q0-4 6-4t6-4M15 5a3 3 0 1 0 6 0a3 3 0 1 0-6 0M3 18a3 3 0 1 0 6 0a3 3 0 1 0-6 0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::General => &rune::Icon { name:"arc-General", view:24.0, body:r#"<path d="M4 4h16v16H4z M4 10h16M10 10v10M7 7h1" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Appearance => &rune::Icon { name:"arc-Appearance", view:24.0, body:r#"<path d="M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20M12 2v20M16 6v12M19 9v6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Notifications => &rune::Icon { name:"arc-Notifications", view:24.0, body:r#"<path d="M5 11q0-7 7-7t7 7v3l2 3H3l2-3z M10 20q2 2 4 0M3 4 1.8 6M21 4l1.2 2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Shortcuts => &rune::Icon { name:"arc-Shortcuts", view:24.0, body:r#"<path d="M5 5h14q3 0 3 3v8q0 3-3 3H5q-3 0-3-3V8q0-3 3-3M6 9h.4M10 9h.4M14 9h.4M18 9h.4M6 12h.4M10 12h.4M14 12h.4M18 12h.4M8 15.5h8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Servers => &rune::Icon { name:"arc-Servers", view:24.0, body:r#"<path d="M4 4h16v12H4zM8 20h8M12 16v4M8 9l2 2-2 2M13 13h3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::Experimental => &rune::Icon { name:"arc-Experimental", view:24.0, body:r#"<path d="M8 3h8M10 3v6L4 18q-1 3 2 3h12q3 0 2-3l-6-9V3M8 14q2-2 4 0t5 0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>"# },
            Page::About => &opencode_ui::widgets::OPENCODE_LOGO,
            Page::Project(_, tab) => tab.icon(),
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum ExtensionsTab {
    #[default]
    Mcps,
    Plugins,
    Skills,
}
