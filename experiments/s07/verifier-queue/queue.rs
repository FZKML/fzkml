//! Bounded, single-owner admission state. Workers run the jobs outside this module
//! and return an opaque verifier result. Only the authority can commit that result.
use std::collections::{HashMap, VecDeque};

pub type Digest = [u8; 32];

/// The authority derives these identifiers after authenticating the request.
/// Include the canonical contribution and all verification inputs in `payload`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Request {
    pub context: Digest,
    pub client: Digest,
    pub payload: Digest,
}

impl Request {
    fn key(self) -> (Digest, Digest) {
        (self.context, self.client)
    }
}

/// The caller uses a fresh authority generation after restart. Tickets from one
/// queue generation can never complete a later generation's active job.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ticket {
    generation: u64,
    sequence: u64,
    request: Request,
}

#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub workers: usize,
    pub waiting: usize,
    pub items: usize,
    pub bytes: usize,
    pub item_bytes: usize,
    pub terminal: usize,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Usage {
    pub waiting: usize,
    pub running: usize,
    pub bytes: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum End {
    VerdictDelivered,
    Cancelled,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Submit {
    Queued(Ticket),
    Coalesced(Ticket),
    Terminal(End),
    Conflict,
    Oversized,
    Backpressure,
    GenerationExhausted,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cancel {
    WaitingCancelled,
    RunningCancellationPending,
    Terminal(End),
    Stale,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Completion<V> {
    Verdict(V),
    Cancelled,
    Stale,
}

enum Job<J> {
    Waiting(J),
    Running { cancelled: bool },
}

struct Entry<J> {
    ticket: Ticket,
    bytes: usize,
    job: Job<J>,
}

pub struct Queue<J> {
    generation: u64,
    sequence: u64,
    limits: Limits,
    usage: Usage,
    active: HashMap<(Digest, Digest), Entry<J>>,
    waiting: VecDeque<Ticket>,
    terminal: VecDeque<(Ticket, End)>,
}

impl<J> Queue<J> {
    pub fn new(generation: u64, limits: Limits) -> Option<Self> {
        if generation == 0
            || limits.workers == 0
            || limits.waiting == 0
            || limits.items == 0
            || limits.item_bytes == 0
            || limits.item_bytes > limits.bytes
        {
            return None;
        }
        Some(Self {
            generation,
            sequence: 0,
            limits,
            usage: Usage::default(),
            active: HashMap::new(),
            waiting: VecDeque::new(),
            terminal: VecDeque::new(),
        })
    }

    pub fn usage(&self) -> Usage {
        self.usage
    }

    /// Charge the canonical encoded length measured by the transport. Invoke
    /// `make_job` only for a newly queued request.
    pub fn submit(
        &mut self,
        request: Request,
        encoded_bytes: usize,
        make_job: impl FnOnce() -> J,
    ) -> Submit {
        if encoded_bytes == 0 || encoded_bytes > self.limits.item_bytes {
            return Submit::Oversized;
        }
        if let Some(entry) = self.active.get(&request.key()) {
            return if entry.ticket.request == request && entry.bytes == encoded_bytes {
                Submit::Coalesced(entry.ticket)
            } else {
                Submit::Conflict
            };
        }
        if let Some((ticket, end)) = self
            .terminal
            .iter()
            .find(|(ticket, _)| ticket.request.key() == request.key())
        {
            return if ticket.request == request {
                Submit::Terminal(*end)
            } else {
                Submit::Conflict
            };
        }
        if self.usage.waiting >= self.limits.waiting
            || self.active.len() >= self.limits.items
            || encoded_bytes > self.limits.bytes - self.usage.bytes
        {
            return Submit::Backpressure;
        }
        let Some(sequence) = self.sequence.checked_add(1) else {
            return Submit::GenerationExhausted;
        };
        let ticket = Ticket {
            generation: self.generation,
            sequence,
            request,
        };
        let job = make_job();
        self.sequence = sequence;
        self.active.insert(
            request.key(),
            Entry {
                ticket,
                bytes: encoded_bytes,
                job: Job::Waiting(job),
            },
        );
        self.waiting.push_back(ticket);
        self.usage.waiting += 1;
        self.usage.bytes += encoded_bytes;
        Submit::Queued(ticket)
    }

    /// Give one job to an available verifier. The reservation stays with the
    /// queue until that worker returns the matching ticket.
    pub fn start(&mut self) -> Option<(Ticket, J)> {
        if self.usage.running >= self.limits.workers {
            return None;
        }
        let ticket = self.waiting.pop_front()?;
        let entry = self
            .active
            .get_mut(&ticket.request.key())
            .expect("queued entry exists");
        let Job::Waiting(job) =
            std::mem::replace(&mut entry.job, Job::Running { cancelled: false })
        else {
            unreachable!("waiting list contains only waiting tickets");
        };
        self.usage.waiting -= 1;
        self.usage.running += 1;
        Some((ticket, job))
    }

    pub fn cancel(&mut self, ticket: Ticket) -> Cancel {
        let Some(entry) = self
            .active
            .get_mut(&ticket.request.key())
            .filter(|entry| entry.ticket == ticket)
        else {
            return self
                .terminal
                .iter()
                .find(|(saved, _)| *saved == ticket)
                .map_or(Cancel::Stale, |(_, end)| Cancel::Terminal(*end));
        };
        if let Job::Running { cancelled } = &mut entry.job {
            *cancelled = true;
            return Cancel::RunningCancellationPending;
        }
        self.waiting.retain(|queued| *queued != ticket);
        self.usage.waiting -= 1;
        self.usage.bytes -= entry.bytes;
        self.active.remove(&ticket.request.key());
        self.remember(ticket, End::Cancelled);
        Cancel::WaitingCancelled
    }

    /// Return a worker verdict once. A stale or cancelled result is dropped
    /// before the caller can hand it to the authority's commit operation.
    pub fn complete<V>(&mut self, ticket: Ticket, verdict: V) -> Completion<V> {
        let Some(entry) = self
            .active
            .get(&ticket.request.key())
            .filter(|entry| entry.ticket == ticket)
        else {
            return Completion::Stale;
        };
        let Job::Running { cancelled } = entry.job else {
            return Completion::Stale;
        };
        self.usage.running -= 1;
        self.usage.bytes -= entry.bytes;
        self.active.remove(&ticket.request.key());
        if cancelled {
            self.remember(ticket, End::Cancelled);
            Completion::Cancelled
        } else {
            self.remember(ticket, End::VerdictDelivered);
            Completion::Verdict(verdict)
        }
    }

    /// Store only recent terminal classifications. The durable ledger provides
    /// accepted-state idempotence after eviction or authority restart.
    fn remember(&mut self, ticket: Ticket, end: End) {
        if self.limits.terminal == 0 {
            return;
        }
        if self.terminal.len() == self.limits.terminal {
            self.terminal.pop_front();
        }
        self.terminal.push_back((ticket, end));
    }
}
