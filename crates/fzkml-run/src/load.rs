//! Load bounds of a serving role (#77): connections, waiting submissions, reserved
//! incoming bytes, verification workers, and how long each may take.
//!
//! Work that does not fit is refused, never queued without limit, and a refusal happens
//! before any proof is checked or any ledger row is written. Refusals are not recorded as
//! submission rejections: the same bytes may be sent again.
use crate::Result;
use crate::transport::MAX_FRAME;
use fzkml_core::ContractError;
use serde::Serialize;
use std::collections::{BTreeMap, VecDeque};
use std::sync::{Condvar, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

/// Too many submissions wait, too many bytes are reserved, or the wait took too long.
pub const QUEUE_FULL: &str = "verification-queue-full";
/// The role serves as many connections as it accepts.
pub const CONNECTION_LIMIT: &str = "connection-limit";

/// Whether `code` is a refusal for load: nothing was verified or recorded, and an exact
/// retry is safe.
pub fn overloaded(code: &str) -> bool {
    code == QUEUE_FULL || code == CONNECTION_LIMIT
}

#[derive(Clone, Debug, Serialize)]
pub struct Bounds {
    /// Open connections, whoever holds them.
    pub connections: usize,
    /// Of these, connections whose hello named a client. The rest stays available for
    /// the coordinator and the operator (`cancel` must work under a client flood).
    pub client_connections: usize,
    /// Frame bytes read or held at once for clients and peers without a hello.
    pub bytes: usize,
    /// Further frame bytes only the coordinator and the operator may use.
    pub control_bytes: usize,
    /// Submissions waiting for a worker, in all and for one client key.
    pub waiting: usize,
    pub waiting_per_key: usize,
    /// Proofs the authority checks at once.
    pub workers: usize,
    /// Longest wait for a worker.
    pub queue_delay: Duration,
    /// From accepting a connection to its complete hello.
    pub hello: Duration,
    /// From the first byte of a later frame to its last, and to write one reply.
    pub frame: Duration,
    /// Between two frames.
    pub idle: Duration,
    /// A connection takes no new frame after this.
    pub lifetime: Duration,
    /// Once the role stops: time for connected peers to finish.
    pub drain: Duration,
}

/// Bounds of every pilot-a1 role. A round has three clients and one coordinator.
pub const PILOT_A1: Bounds = Bounds {
    connections: 32,
    client_connections: 16,
    bytes: 16 * MAX_FRAME,
    control_bytes: 4 * MAX_FRAME,
    waiting: 8,
    waiting_per_key: 2,
    workers: 2,
    queue_delay: Duration::from_secs(30),
    hello: Duration::from_secs(5),
    frame: Duration::from_secs(10),
    idle: Duration::from_secs(120),
    lifetime: Duration::from_secs(900),
    drain: Duration::from_secs(5),
};

/// How often a refused sender tries again, and its waits: 0.2 s doubling to 5 s, each
/// shortened at random by up to half so that refused senders do not return together.
pub const RETRIES: u32 = 8;
pub fn backoff(attempt: u32) -> Duration {
    let full = (200u64 << attempt.min(5)).min(5_000);
    let cut = rand::Rng::gen_range(&mut rand::rngs::OsRng, 0..=full / 2);
    Duration::from_millis(full - cut)
}
/// Run `work` again, at most `RETRIES` times, while it is refused for load.
pub fn retry_overload<T>(mut work: impl FnMut() -> Result<T>) -> Result<T> {
    let mut attempt = 0;
    loop {
        match work() {
            Err(e) if overloaded(e.0) && attempt < RETRIES => {
                std::thread::sleep(backoff(attempt));
                attempt += 1;
            }
            other => return other,
        }
    }
}

pub(crate) fn locked<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// A count that cannot pass a limit. The reservation ends when its guard is dropped.
pub struct Budget {
    name: &'static str,
    used: Mutex<usize>,
}
pub struct Reserved<'a> {
    budget: &'a Budget,
    amount: usize,
}
impl Budget {
    pub fn new(name: &'static str) -> Self {
        Self {
            name,
            used: Mutex::new(0),
        }
    }
    pub fn reserve(&self, amount: usize, limit: usize) -> Option<Reserved<'_>> {
        let mut used = locked(&self.used);
        let next = used.checked_add(amount).filter(|next| *next <= limit)?;
        *used = next;
        drop(used);
        note(|load| load.peak(self.name, next));
        Some(Reserved {
            budget: self,
            amount,
        })
    }
}
impl Drop for Reserved<'_> {
    fn drop(&mut self) {
        *locked(&self.budget.used) -= self.amount;
    }
}

#[derive(Default)]
struct Line {
    next: u64,
    running: usize,
    /// Waiting turns, first come first served; the key of a counted submission.
    waiting: VecDeque<(u64, Option<[u8; 32]>)>,
}
/// A first-come first-served line in front of `workers` workers.
pub struct Gate {
    name: &'static str,
    workers: usize,
    line: Mutex<Line>,
    moved: Condvar,
}
/// A worker, held until dropped.
pub struct Turn<'a> {
    gate: &'a Gate,
    started: Instant,
}
impl Gate {
    pub fn new(name: &'static str, workers: usize) -> Self {
        Self {
            name,
            workers,
            line: Mutex::new(Line::default()),
            moved: Condvar::new(),
        }
    }
    /// Wait for a worker as the submission of `key`, within `bounds`; otherwise
    /// `verification-queue-full`.
    pub fn submission(&self, key: [u8; 32], bounds: &Bounds) -> Result<Turn<'_>> {
        self.enter(Some((key, bounds)))
    }
    /// Wait for a worker as the coordinator or the operator: not counted and not timed
    /// out, because these connections are few (`Bounds::connections`).
    pub fn control(&self) -> Result<Turn<'_>> {
        self.enter(None)
    }
    fn enter(&self, counted: Option<([u8; 32], &Bounds)>) -> Result<Turn<'_>> {
        let arrived = Instant::now();
        let mut line = locked(&self.line);
        let waits = line.running >= self.workers || !line.waiting.is_empty();
        if let Some((key, bounds)) = counted {
            // A submission that starts at once does not wait and is not counted.
            let all = line.waiting.iter().filter(|(_, k)| k.is_some()).count();
            let own = line.waiting.iter().filter(|(_, k)| *k == Some(key)).count();
            if waits && (all >= bounds.waiting || own >= bounds.waiting_per_key) {
                return Err(ContractError(QUEUE_FULL));
            }
        }
        let turn = line.next;
        line.next += 1;
        line.waiting.push_back((turn, counted.map(|(key, _)| key)));
        let depth = if waits { line.waiting.len() } else { 0 };
        while line.running >= self.workers || line.waiting.front().map(|w| w.0) != Some(turn) {
            let left = counted.map(|(_, b)| b.queue_delay.saturating_sub(arrived.elapsed()));
            line = match left {
                Some(Duration::ZERO) => {
                    line.waiting.retain(|w| w.0 != turn);
                    self.moved.notify_all();
                    return Err(ContractError(QUEUE_FULL));
                }
                Some(left) => {
                    self.moved
                        .wait_timeout(line, left)
                        .unwrap_or_else(PoisonError::into_inner)
                        .0
                }
                None => self
                    .moved
                    .wait(line)
                    .unwrap_or_else(PoisonError::into_inner),
            };
        }
        line.waiting.pop_front();
        line.running += 1;
        let running = line.running;
        drop(line);
        // Another worker may be free for the next in line.
        self.moved.notify_all();
        note(|load| {
            let queue = load.queues.entry(self.name).or_default();
            queue.peak_waiting = queue.peak_waiting.max(depth);
            queue.peak_running = queue.peak_running.max(running);
            queue.wait.add(arrived.elapsed());
        });
        Ok(Turn {
            gate: self,
            started: Instant::now(),
        })
    }
}
impl Drop for Turn<'_> {
    fn drop(&mut self) {
        locked(&self.gate.line).running -= 1;
        self.gate.moved.notify_all();
        note(|load| {
            let queue = load.queues.entry(self.gate.name).or_default();
            queue.work.add(self.started.elapsed());
        });
    }
}

// ------------------------------------------------------------------- measurements

/// Durations in 40 buckets, each twice as wide as the one before: fixed memory however
/// long the role runs. A percentile is the upper edge of its bucket.
#[derive(Clone)]
struct Times {
    buckets: [u64; 40],
    max: u64,
}
impl Default for Times {
    fn default() -> Self {
        Self {
            buckets: [0; 40],
            max: 0,
        }
    }
}
impl Times {
    fn add(&mut self, time: Duration) {
        let micros = u64::try_from(time.as_micros()).unwrap_or(u64::MAX);
        let bucket = (64 - micros.leading_zeros() as usize).min(39);
        self.buckets[bucket] += 1;
        self.max = self.max.max(micros);
    }
    fn percentile(&self, percent: u64) -> u64 {
        let count: u64 = self.buckets.iter().sum();
        let rank = (count * percent).div_ceil(100).max(1);
        let mut seen = 0;
        for (bucket, n) in self.buckets.iter().enumerate() {
            seen += n;
            if seen >= rank {
                return ((1u64 << bucket) - 1).min(self.max);
            }
        }
        self.max
    }
    fn report(&self) -> serde_json::Value {
        serde_json::json!({
            "count": self.buckets.iter().sum::<u64>(),
            "p50": self.percentile(50),
            "p95": self.percentile(95),
            "p99": self.percentile(99),
            "max": self.max,
        })
    }
}
#[derive(Clone, Default)]
struct QueueLoad {
    peak_waiting: usize,
    peak_running: usize,
    wait: Times,
    work: Times,
}
/// What one role process has seen since it started.
#[derive(Default)]
pub struct Load {
    peaks: BTreeMap<&'static str, usize>,
    refused: BTreeMap<&'static str, u64>,
    queues: BTreeMap<&'static str, QueueLoad>,
    /// Refusal codes logged lately (`refusal_logged`).
    logged: BTreeMap<&'static str, Instant>,
}
impl Load {
    fn peak(&mut self, name: &'static str, value: usize) {
        let peak = self.peaks.entry(name).or_default();
        *peak = (*peak).max(value);
    }
}
static LOAD: Mutex<Option<Load>> = Mutex::new(None);
fn note<T>(change: impl FnOnce(&mut Load) -> T) -> T {
    change(locked(&LOAD).get_or_insert_with(Load::default))
}

/// Count a refused connection, hello or frame. True at most once a second per code: a
/// flood is counted in full but must not fill the disk with log lines.
pub(crate) fn refused(code: &'static str) -> bool {
    note(|load| {
        *load.refused.entry(code).or_default() += 1;
        let quiet = load
            .logged
            .get(code)
            .is_some_and(|at| at.elapsed() < Duration::from_secs(1));
        if !quiet {
            load.logged.insert(code, Instant::now());
        }
        !quiet
    })
}

/// The `load` object of a role's metrics file. Times are in microseconds.
pub fn report() -> serde_json::Value {
    note(|load| {
        let queues: BTreeMap<_, _> = load
            .queues
            .iter()
            .map(|(name, queue)| {
                let value = serde_json::json!({
                    "peak_waiting": queue.peak_waiting,
                    "peak_running": queue.peak_running,
                    "wait_us": queue.wait.report(),
                    "work_us": queue.work.report(),
                });
                (*name, value)
            })
            .collect();
        serde_json::json!({"peak": load.peaks, "refused": load.refused, "queues": queues})
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    fn bounds(waiting: usize, waiting_per_key: usize, delay_ms: u64) -> Bounds {
        Bounds {
            waiting,
            waiting_per_key,
            queue_delay: Duration::from_millis(delay_ms),
            ..PILOT_A1
        }
    }
    fn waiting(gate: &Gate) -> usize {
        locked(&gate.line).waiting.len()
    }
    fn until(ready: impl Fn() -> bool) {
        let start = Instant::now();
        while !ready() {
            assert!(start.elapsed() < Duration::from_secs(20), "never ready");
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    #[test]
    fn waiting_is_capped_in_all_and_per_key_and_starts_in_order() {
        let gate = Gate::new("test-order", 1);
        let b = bounds(3, 2, 60_000);
        let order = Mutex::new(Vec::new());
        std::thread::scope(|scope| {
            let first = gate.submission([0; 32], &b).unwrap();
            for (n, key) in [1u8, 1, 2].into_iter().enumerate() {
                let (gate, b, order) = (&gate, &b, &order);
                scope.spawn(move || {
                    let _turn = gate.submission([key; 32], b).unwrap();
                    locked(order).push(n);
                });
                until(|| waiting(gate) == n + 1);
                if n == 1 {
                    // Key 1 has its two places; another key still gets one.
                    assert_eq!(
                        gate.submission([1; 32], b).err(),
                        Some(ContractError(QUEUE_FULL))
                    );
                }
            }
            assert_eq!(
                gate.submission([3; 32], &b).err(),
                Some(ContractError(QUEUE_FULL))
            );
            // The operator is not refused for a full line of submissions.
            let (gate, order) = (&gate, &order);
            scope.spawn(move || {
                let _turn = gate.control().unwrap();
                locked(order).push(9);
            });
            until(|| waiting(gate) == 4);
            drop(first);
        });
        assert_eq!(*locked(&order), [0, 1, 2, 9]);
        assert_eq!((waiting(&gate), locked(&gate.line).running), (0, 0));
    }

    #[test]
    fn a_wait_that_takes_too_long_is_refused_and_leaves_the_line() {
        let gate = Gate::new("test-delay", 1);
        let held = gate.control().unwrap();
        let start = Instant::now();
        assert_eq!(
            gate.submission([1; 32], &bounds(1, 1, 50)).err(),
            Some(ContractError(QUEUE_FULL))
        );
        assert!(start.elapsed() >= Duration::from_millis(50));
        assert_eq!(waiting(&gate), 0);
        drop(held);
        drop(gate.submission([1; 32], &bounds(1, 1, 50)).unwrap());
    }

    #[test]
    fn workers_are_never_exceeded_and_a_panicking_worker_is_released() {
        let gate = Gate::new("test-workers", 2);
        let b = bounds(64, 64, 60_000);
        let (running, most) = (AtomicUsize::new(0), AtomicUsize::new(0));
        std::thread::scope(|scope| {
            for n in 0..32u8 {
                let (gate, b, running, most) = (&gate, &b, &running, &most);
                scope.spawn(move || {
                    let _turn = gate.submission([n; 32], b).unwrap();
                    most.fetch_max(running.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                    std::thread::sleep(Duration::from_millis(1));
                    running.fetch_sub(1, Ordering::SeqCst);
                });
            }
        });
        assert_eq!(most.load(Ordering::SeqCst), 2);
        let crashed = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _turn = gate.control().unwrap();
            panic!("worker");
        }));
        assert!(crashed.is_err());
        assert_eq!(locked(&gate.line).running, 0);
    }

    #[test]
    fn budget_never_passes_its_limit_and_returns_what_it_lent() {
        let budget = Budget::new("test-budget");
        let a = budget.reserve(6, 10).unwrap();
        assert!(budget.reserve(5, 10).is_none());
        assert!(budget.reserve(usize::MAX, usize::MAX).is_none());
        // The part kept for the coordinator and the operator is a higher limit.
        let b = budget.reserve(5, 12).unwrap();
        drop(a);
        assert!(budget.reserve(6, 10).is_none());
        drop(b);
        assert!(budget.reserve(10, 10).is_some());
        assert_eq!(*locked(&budget.used), 0);
    }

    #[test]
    fn percentiles_bound_the_samples_from_above() {
        let mut times = Times::default();
        for micros in 1..=1000 {
            times.add(Duration::from_micros(micros));
        }
        for percent in [50, 95, 99] {
            let value = times.percentile(percent);
            assert!(value >= percent * 10 && value < percent * 20, "{value}");
        }
        assert_eq!((times.percentile(100), times.max), (1000, 1000));
        assert_eq!(Times::default().percentile(99), 0);
    }

    #[test]
    fn retries_stop_and_only_follow_a_refusal_for_load() {
        let mut calls = 0;
        let other: Result<()> = retry_overload(|| {
            calls += 1;
            Err(ContractError("revoked-credential"))
        });
        assert_eq!(
            (other, calls),
            (Err(ContractError("revoked-credential")), 1)
        );
        let mut calls = 0;
        let third = retry_overload(|| {
            calls += 1;
            if calls < 3 {
                Err(ContractError(QUEUE_FULL))
            } else {
                Ok(calls)
            }
        });
        assert_eq!(third, Ok(3));
        for attempt in 0..64 {
            let wait = backoff(attempt);
            assert!(wait >= Duration::from_millis(100) && wait <= Duration::from_secs(5));
        }
    }
}
