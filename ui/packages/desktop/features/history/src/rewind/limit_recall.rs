//! Recall of a prompt refused by a usage or Go limit (`session.step.failed`);
//! `region.tsx:258-290`, `opencode#68522`, `#69590`, `#69823`. Puts the failed turn's user
//! prompt back in the composer without rewinding the session, provided the user has not started
//! typing something else.

use opencode_kit::model::{Message, NoticeKind};
use serde_json::Value;

use super::{RewindHost, draft_from_message};

fn recall_step_failure(host: &mut dyn RewindHost, session: &str, ty: &str, assistant_id: &str, created_ms: i64) -> bool {
    if !matches!(ty, "provider.free-limit" | "provider.go-limit" | "provider.go-access" | "provider.go-active") || assistant_id.is_empty() {
        return false;
    }
    let end = host
        .transcript(session)
        .and_then(|t| t.messages.iter().position(|m| matches!(m, Message::Assistant(a) if a.id == assistant_id)));
    // The history may not hold the refused step yet.
    let Some(end) = end else {
        return false;
    };
    if !host.owns_draft(session) {
        return false;
    }
    let server = host.rewind_server();
    let key = format!("{server}\0{session}:{assistant_id}:{created_ms}");
    {
        let recalled = &mut host.rewind_mut().recalled;
        if recalled.contains(&key) {
            return false;
        }
        if recalled.len() >= 256 {
            recalled.clear();
        }
        recalled.insert(key);
    }
    let current = host.capture_draft(session);
    if !current.entry.text.is_empty()
        || !current.entry.pills.is_empty()
        || !current.files.is_empty()
        || !current.dehydrated.is_empty()
        || !current.paths.is_empty()
        || !current.context.is_empty()
        || !current.quotes.is_empty()
    {
        return false;
    }
    let found = host.transcript(session).and_then(|t| {
        for item in t.messages.get(..end)?.iter().rev() {
            match item {
                Message::Note { .. } | Message::Compaction(_) => return None,
                Message::Notice(n)
                    if matches!(n.kind, NoticeKind::Idle(_) | NoticeKind::Restart | NoticeKind::Finished(_) | NoticeKind::Job { .. }) =>
                {
                    return None;
                }
                Message::User { id, text } => {
                    let pending = host.inbox(session).is_some_and(|i| i.items.iter().any(|x| x.id == *id));
                    if !pending {
                        return Some((id.clone(), text.as_cow().into_owned()));
                    }
                }
                Message::Assistant(_) | Message::Notice(_) => {}
            }
        }
        None
    });
    let Some((id, text)) = found else {
        return false;
    };
    let draft = draft_from_message(host, &id, &text);
    host.exit_shell();
    host.apply_draft(session, draft);
    true
}

/// When `session.step.failed` reports a free allowance, Go usage limit, Go standing, or Go-active
/// free-limit refusal (`provider.free-limit`, `provider.go-limit`, `provider.go-access`,
/// `provider.go-active`; `region.tsx:258-290`, `opencode#68522`, `#69590`, `#69823`), puts the
/// failed turn's user prompt back in the composer without
/// rewinding the session, provided the user has not started typing something else.
pub fn recall_on_limit(host: &mut dyn RewindHost, session: &str, data: &Value) -> bool {
    let Some(ty) = data["error"]["type"].as_str() else {
        return false;
    };
    let Some(assistant_id) = data["assistantMessageID"].as_str().filter(|id| !id.is_empty()) else {
        return false;
    };
    let created_ms = data["eventCreated"].as_i64().unwrap_or_else(|| host.now_ms());
    recall_step_failure(host, session, ty, assistant_id, created_ms)
}
