//! Per-action observations only. Never serialized into a battle, never draws RNG.
use serde_json::{json, Value};
use std::cell::RefCell;

#[derive(Default)]
struct Trace {
    events: Vec<Value>,
    truncated: bool,
    paused: bool,
}

thread_local! {
    static TRACE: RefCell<Option<Trace>> = const { RefCell::new(None) };
}

pub fn capture<T>(f: impl FnOnce() -> T) -> (T, Vec<Value>) {
    struct Reset;
    impl Drop for Reset {
        fn drop(&mut self) { TRACE.with(|t| { t.take(); }); }
    }
    TRACE.with(|t| { t.replace(Some(Trace::default())); });
    let _reset = Reset;
    let result = f();
    let mut trace = TRACE.with(|t| t.take().unwrap_or_default());
    if trace.truncated { trace.events.push(json!({"kind":"truncated"})); }
    (result, trace.events)
}

/// Alternative branches must not inflate the main action's RNG consumption.
pub fn pause() {
    TRACE.with(|t| {
        if let Some(trace) = t.borrow_mut().as_mut() { trace.paused = true; }
    });
}

pub(crate) fn record(event: impl FnOnce() -> Value) {
    TRACE.with(|t| {
        let mut current = t.borrow_mut();
        let Some(trace) = current.as_mut() else { return; };
        if trace.paused { return; }
        if trace.events.len() >= 32 {
            trace.truncated = true;
        } else {
            trace.events.push(event());
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn trace_is_bounded_and_does_not_change_the_stream() {
        let mut rng = crate::ClientRandom { initial_seed: 1382131764, seed: 1382131764, draws: 0 };
        let mut reference = rng.clone();
        let mut cards = (0..20).collect::<Vec<_>>();
        let mut control = cards.clone();
        reference.shuffle(&mut control).unwrap();
        let expected = reference.card_index(3).unwrap();
        let (pick, log) = capture(|| {
            rng.shuffle(&mut cards).unwrap();
            let pick = rng.card_index(3).unwrap();
            pause();
            let _ = rng.clone().card_index(5);
            pick
        });
        assert_eq!(cards, control);
        assert_eq!(&cards[..3], &[9,18,11]);
        assert_eq!(pick, expected);
        assert_eq!((rng.seed, rng.draws), (reference.seed, 27));
        assert_eq!(log.len(), 2);
        assert_eq!(log[1]["burn"], 5);
        let (_, events) = capture(|| { for _ in 0..100 { record(|| json!(1)); } });
        assert_eq!(events.len(), 33);
        assert_eq!(events.last().unwrap()["kind"], "truncated");
    }
}
