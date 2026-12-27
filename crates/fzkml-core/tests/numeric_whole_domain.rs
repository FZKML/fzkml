//! The host code equals the Python oracle on the whole `fzknum-1.0.0` domain, and the
//! constrained circuit accepts the oracle result for every rounding a valid batch can reach
//! (#26, #28, #34). `docs/NUMERIC-DOMAIN-CHECK.md` states what this does and does not show.
use fzkml_core::{
    Batch, aggregation::local_update, evaluate, proof::check_constraints, round_even,
};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

const EXPECTED: &str = include_str!("../../../specs/numeric-domain-v1.json");
const SIDE: i64 = 32;

/// One client's trace: input (x, y) and its prediction, gradient and update.
#[derive(Clone, Copy)]
struct Row {
    x: i64,
    y: i64,
    prediction: i64,
    gradient: i64,
    update: i64,
}

/// Every (x, y) for one weight, from `evaluate`, checked against `local_update`.
fn rows(w: i64) -> Vec<Row> {
    let mut pairs: Vec<(i64, i64)> = (-SIDE..=SIDE)
        .flat_map(|x| (-SIDE..=SIDE).map(move |y| (x, y)))
        .collect();
    let count = pairs.len();
    pairs.extend_from_within(..2);
    let mut rows = Vec::with_capacity(pairs.len());
    for three in pairs.chunks_exact(3) {
        let batch = Batch {
            w,
            x: std::array::from_fn(|i| three[i].0),
            y: std::array::from_fn(|i| three[i].1),
            counts: [1; 3],
        };
        let witness = evaluate(&batch).unwrap();
        for (i, &(x, y)) in three.iter().enumerate() {
            // The protected relation has its own host function; it must be the same map.
            assert_eq!(local_update(w, x, y), Ok(witness.updates[i]));
            rows.push(Row {
                x,
                y,
                prediction: witness.predictions[i],
                gradient: witness.gradients[i],
                update: witness.updates[i],
            });
        }
    }
    rows.truncate(count);
    rows
}
fn digest(values: impl IntoIterator<Item = i64>) -> String {
    let mut hash = Sha256::new();
    for value in values {
        hash.update(i16::try_from(value).unwrap().to_le_bytes());
    }
    format!("{:x}", hash.finalize())
}

/// (Index of the weight, counts, updates) of one batch.
type Choice = (usize, [i64; 3], [i64; 3]);

/// One batch for every (divisor, numerator) of the aggregate that valid inputs reach. Swapping clients changes neither, so sorted counts suffice.
fn aggregates(table: &[Vec<Row>]) -> BTreeMap<(i64, i64), Choice> {
    let mut found = BTreeMap::new();
    let mut seen = vec![false; 13 * 1921];
    for (k, rows) in table.iter().enumerate() {
        let updates: BTreeSet<i64> = rows.iter().map(|row| row.update).collect();
        for a in 1..=4 {
            for b in a..=4 {
                for c in b..=4 {
                    for &u in &updates {
                        for &v in &updates {
                            for &t in &updates {
                                let (d, n) = (a + b + c, a * u + b * v + c * t);
                                let slot = &mut seen[(d * 1921 + n + 960) as usize];
                                if !std::mem::replace(slot, true) {
                                    found.insert((d, n), (k, [a, b, c], [u, v, t]));
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    found
}

#[test]
fn host_equals_the_oracle_on_every_local_update_and_aggregate() {
    let expected: Value = serde_json::from_str(EXPECTED).unwrap();
    assert_eq!(
        expected["contract_sha256"],
        fzkml_core::contract_digest().as_str()
    );
    let table: Vec<Vec<Row>> = (-SIDE..=SIDE).map(rows).collect();
    let digests = expected["local_update"]["sha256_by_w_from_minus_32"]
        .as_array()
        .unwrap();
    assert_eq!(digests.len(), table.len());
    for (k, rows) in table.iter().enumerate() {
        let actual = digest(
            rows.iter()
                .flat_map(|row| [row.prediction, row.gradient, row.update]),
        );
        assert_eq!(digests[k], actual.as_str(), "w = {}", k as i64 - SIDE);
    }
    let reached = aggregates(&table);
    assert_eq!(expected["aggregate"]["rows"], reached.len());
    let actual = digest(reached.keys().flat_map(|&(d, n)| {
        let output = round_even(n.into(), d.into()).unwrap();
        [d, n, i64::try_from(output).unwrap()]
    }));
    assert_eq!(expected["aggregate"]["sha256"], actual.as_str());
}

/// A division as (stage, divisor, numerator).
type Division = (u8, i64, i64);
fn local_divisions(w: i64, row: &Row) -> [Division; 3] {
    [
        (0, 16, w * row.x),
        (1, 16, (row.prediction - row.y) * row.x),
        (2, 4, row.gradient),
    ]
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "thousands of circuits; runs in release (scripts/validate-aggregation)"
)]
fn circuit_accepts_the_oracle_result_for_every_reachable_rounding() {
    let table: Vec<Vec<Row>> = (-SIDE..=SIDE).map(rows).collect();
    let mut open: BTreeSet<Division> = table
        .iter()
        .enumerate()
        .flat_map(|(k, rows)| rows.iter().map(move |row| (k as i64 - SIDE, row)))
        .flat_map(|(w, row)| local_divisions(w, row))
        .collect();
    let all_local = open.clone();
    let all_aggregates = aggregates(&table);
    let mut batches: Vec<Batch> = Vec::new();
    let mut push = |k: usize, chosen: [Row; 3], counts: [i64; 3]| {
        batches.push(Batch {
            w: k as i64 - SIDE,
            x: chosen.map(|row| row.x),
            y: chosen.map(|row| row.y),
            counts: counts.map(|count| u32::try_from(count).unwrap()),
        });
    };
    // First every aggregate; each client uses an input with a division still open, if any.
    for &(k, counts, updates) in all_aggregates.values() {
        let w = k as i64 - SIDE;
        let chosen = updates.map(|update| {
            let fits = || table[k].iter().filter(|row| row.update == update);
            let row = *fits()
                .find(|row| local_divisions(w, row).iter().any(|d| open.contains(d)))
                .or_else(|| fits().next())
                .unwrap();
            for division in local_divisions(w, &row) {
                open.remove(&division);
            }
            row
        });
        push(k, chosen, counts);
    }
    // Then what is left, three clients at a time.
    for (k, rows) in table.iter().enumerate() {
        let mut waiting = Vec::new();
        for row in rows {
            let mut useful = false;
            for division in local_divisions(k as i64 - SIDE, row) {
                useful |= open.remove(&division);
            }
            if useful {
                waiting.push(*row);
            }
        }
        for rows in waiting.chunks(3) {
            push(
                k,
                std::array::from_fn(|i| rows[i.min(rows.len() - 1)]),
                [1; 3],
            );
        }
    }
    assert!(open.is_empty());

    // Recount what the batches really divide, instead of trusting the selection above.
    let (mut local, mut aggregate) = (BTreeSet::new(), BTreeSet::new());
    for batch in &batches {
        let witness = evaluate(batch).unwrap();
        for i in 0..3 {
            let row = Row {
                x: batch.x[i],
                y: batch.y[i],
                prediction: witness.predictions[i],
                gradient: witness.gradients[i],
                update: witness.updates[i],
            };
            local.extend(local_divisions(batch.w, &row));
        }
        let counts = batch.counts.map(i64::from);
        aggregate.insert((
            counts.iter().sum::<i64>(),
            (0..3).map(|i| counts[i] * witness.updates[i]).sum::<i64>(),
        ));
    }
    assert_eq!(local, all_local);
    assert!(aggregate.iter().eq(all_aggregates.keys()));

    let threads = std::thread::available_parallelism().map_or(1, usize::from);
    std::thread::scope(|scope| {
        for part in batches.chunks(batches.len().div_ceil(threads)) {
            scope.spawn(move || {
                for (i, batch) in part.iter().enumerate() {
                    let (bytes, output) =
                        (batch.encode().unwrap(), evaluate(batch).unwrap().output);
                    assert_eq!(check_constraints(&bytes, output), Ok(true), "{batch:?}");
                    // Control: the neighbouring results are refused.
                    if i % 16 == 0 {
                        for wrong in [output - 1, output + 1] {
                            assert_eq!(check_constraints(&bytes, wrong), Ok(false), "{batch:?}");
                        }
                    }
                }
            });
        }
    });
    eprintln!(
        "{} batches cover {} local and {} aggregate divisions",
        batches.len(),
        local.len(),
        aggregate.len()
    );
}
