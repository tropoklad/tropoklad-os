//! Contract boundary for the author's keyless AI. No direct server requests
//! in this prototype: a live, author-approved client transport is still needed.
//! Responses cannot contain executable commands or choose arbitrary software.
//! The action names follow the publicly described Tropo gateway vocabulary.

use crate::Intent;

pub const MAX_RESPONSE_BYTES: usize = 64 * 1024;
pub const ACTIONS: &[&str] = &[
    "check",
    "sound",
    "internet",
    "space",
    "show_sound",
    "history",
    "about",
    "none",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GateError {
    ConsentRequired,
    Unavailable,
    TooManyRequests,
    Forbidden,
    InvalidResponse,
}

/// Live transports must be authorized by the service operator, send only a
/// user-approved phrase and a list of supported actions, never invent a
/// device identity, and respect server authentication, quotas and retry policy.
pub trait Transport {
    fn choose(&mut self, phrase: &str, actions: &[&str]) -> Result<String, GateError>;
}

pub struct Gate<T> {
    transport: T,
    consent: bool,
}
impl<T: Transport> Gate<T> {
    pub fn new(transport: T) -> Self {
        Self {
            transport,
            consent: false,
        }
    }
    pub fn consent(&mut self, enabled: bool) {
        self.consent = enabled;
    }
    pub fn choose(&mut self, phrase: &str) -> Result<Intent, GateError> {
        if !self.consent {
            return Err(GateError::ConsentRequired);
        }
        if phrase.is_empty() || phrase.chars().count() > 500 {
            return Err(GateError::InvalidResponse);
        }
        let answer = self.transport.choose(phrase, ACTIONS)?;
        parse(&answer)
    }
}

/// Disabled deliberately rather than silently using an unrelated paid model.
pub struct NoLiveTransport;
impl Transport for NoLiveTransport {
    fn choose(&mut self, _: &str, _: &[&str]) -> Result<String, GateError> {
        Err(GateError::Unavailable)
    }
}

pub fn parse(body: &str) -> Result<Intent, GateError> {
    if body.len() > MAX_RESPONSE_BYTES {
        return Err(GateError::InvalidResponse);
    }
    let obj: serde_json::Value =
        serde_json::from_str(body).map_err(|_| GateError::InvalidResponse)?;
    let action = obj
        .get("dejstvie")
        .and_then(|v| v.as_str())
        .ok_or(GateError::InvalidResponse)?;
    Ok(match action {
        "check" => Intent::Check,
        "sound" => Intent::Sound,
        "internet" => Intent::Net,
        "space" => Intent::Space,
        "show_sound" => Intent::SoundSettings,
        "history" => Intent::History,
        "about" => Intent::About,
        "none" => Intent::Unknown,
        _ => return Err(GateError::InvalidResponse),
    })
}

pub fn status_error(status: u16) -> GateError {
    match status {
        401 | 403 => GateError::Forbidden,
        429 => GateError::TooManyRequests,
        _ => GateError::Unavailable,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    struct Fake {
        calls: usize,
        answer: &'static str,
    }
    impl Transport for Fake {
        fn choose(&mut self, _: &str, actions: &[&str]) -> Result<String, GateError> {
            self.calls += 1;
            assert_eq!(actions, ACTIONS);
            Ok(self.answer.into())
        }
    }
    #[test]
    fn no_consent_no_network() {
        let mut g = Gate::new(Fake {
            calls: 0,
            answer: r#"{"dejstvie":"sound"}"#,
        });
        assert_eq!(g.choose("помоги"), Err(GateError::ConsentRequired));
        assert_eq!(g.transport.calls, 0);
        g.consent(true);
        assert_eq!(g.choose("помоги"), Ok(Intent::Sound));
        assert_eq!(g.transport.calls, 1);
        g.consent(false);
        assert_eq!(g.choose("помоги"), Err(GateError::ConsentRequired));
        assert_eq!(g.transport.calls, 1);
    }
    #[test]
    fn arbitrary_commands_rejected() {
        for s in [
            r#"{"dejstvie":"run","command":"whoami"}"#,
            r#"{"dejstvie":"install","nazvanie":"evil"}"#,
            "not json",
            "[]",
        ] {
            assert_eq!(parse(s), Err(GateError::InvalidResponse));
        }
    }
    #[test]
    fn actions_and_limits() {
        assert_eq!(
            parse(r#"{"dejstvie":"show_sound"}"#),
            Ok(Intent::SoundSettings)
        );
        assert_eq!(
            parse(&" ".repeat(MAX_RESPONSE_BYTES + 1)),
            Err(GateError::InvalidResponse)
        );
        assert_eq!(status_error(429), GateError::TooManyRequests);
        assert_eq!(status_error(403), GateError::Forbidden);
    }
}
