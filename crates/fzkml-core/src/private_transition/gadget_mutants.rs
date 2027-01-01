//! Test-only underconstraint mutants of the shared arithmetic gadgets (S01-078).
//!
//! `proof::rounded` computes its own honest witness, so an adversarial witness
//! cannot be passed to it. Instead, `mirror_rounded` re-states the gadget with an
//! injectable witness and an optional omitted constraint. With no fault, the
//! mirror's R1CS matrices are asserted equal to the real gadget's, so the same
//! full assignment can be checked against the real gadget's constraints. Each
//! variant asserts: the mutant admits the adversarial assignment, the real gadget
//! rejects that same assignment, and the admitted output differs from
//! `crate::round_even`. Bound mutants are checked on the real private circuit by
//! counting violated constraint rows.
//!
//! This is a finite hand-picked corpus, not fuzzing, SMT or exhaustive search;
//! failing to find a counterexample is not evidence of soundness.
use super::tests::{fixture, opening, unchecked_circuit};
use super::*;
use crate::proof::rounded;
use ark_ff::Field;
use ark_r1cs_std::boolean::Boolean;
use ark_relations::r1cs::ConstraintMatrices;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Omit {
    /// `proof.rs` `rounded`: `n == d * q + r` dropped.
    Division,
    /// `proof.rs` `rounded`: `bound(q, -1024, 1024)` equalities dropped.
    QuotientRange,
    /// `bound(r, 0, max_d - 1)` equalities dropped (the only `r >= 0` check when d < max_d).
    RemainderLow,
    /// `bound(d - 1 - r, 0, max_d - 1)` equalities dropped (the only `r < d` check when d < max_d).
    RemainderHigh,
    /// `bound(gap, 0, max_d - 1)` equalities dropped.
    GapRange,
    /// `increment = greater` instead of `greater | (equal & parity)`.
    TieParity,
    /// `less + equal + greater == 1` dropped.
    SelectorSum,
    /// `(delta + 1 + gap) * less == 0` dropped.
    LessSign,
    /// `delta * equal == 0` dropped.
    EqualSign,
    /// `(delta - 1 - gap) * greater == 0` dropped.
    GreaterSign,
}

/// Every free witness value of `rounded`; bound bits are derived from the hints.
#[derive(Clone, Copy, Debug)]
pub(crate) struct RoundWitness {
    q: Fr,
    q_hint: i128,
    r: i128,
    less: bool,
    equal: bool,
    greater: bool,
    gap: i128,
}
impl RoundWitness {
    pub(crate) fn honest(n: i128, d: i128) -> Self {
        let (q, r) = (n.div_euclid(d), n.rem_euclid(d));
        let delta = 2 * r - d;
        Self {
            q: field(q),
            q_hint: q,
            r,
            less: delta < 0,
            equal: delta == 0,
            greater: delta > 0,
            gap: (delta.abs() - 1).max(0),
        }
    }
    /// The rounded result: the quotient plus the increment the selectors give.
    pub(crate) fn output(&self) -> i128 {
        self.q_hint + i128::from(self.greater || (self.equal && self.q_hint & 1 == 1))
    }
    fn small(q: i128, r: i128, less: bool, equal: bool, greater: bool, gap: i128) -> Self {
        Self {
            q: field(q),
            q_hint: q,
            r,
            less,
            equal,
            greater,
            gap,
        }
    }
}

/// Same allocations and constraints as `proof::bound`; `enforce = false` drops only
/// the two bit-sum equalities, keeping the witness layout.
pub(crate) fn mirror_bound(
    cs: ConstraintSystemRef<Fr>,
    v: &FpVar<Fr>,
    value: i128,
    low: i128,
    high: i128,
    enforce: bool,
) -> Result<Vec<Boolean<Fr>>, SynthesisError> {
    let width = 128 - (high - low).leading_zeros();
    let mut first = Vec::new();
    for (difference, expression) in [
        (value - low, v - field(low)),
        (high - value, FpVar::Constant(field(high)) - v),
    ] {
        let mut sum = FpVar::Constant(Fr::ZERO);
        let mut bits = Vec::new();
        for i in 0..width {
            let bit = Boolean::new_witness(cs.clone(), || Ok(((difference >> i) & 1) != 0))?;
            sum += FpVar::from(bit.clone()) * field(1_i128 << i);
            bits.push(bit);
        }
        if enforce {
            sum.enforce_equal(&expression)?;
        }
        if first.is_empty() {
            first = bits;
        }
    }
    Ok(first)
}

/// `proof::rounded` with an injected witness and at most one omitted constraint.
pub(crate) fn mirror_rounded(
    cs: ConstraintSystemRef<Fr>,
    n: &FpVar<Fr>,
    d: &FpVar<Fr>,
    d_value: i128,
    max_d: i128,
    w: RoundWitness,
    fault: Option<Omit>,
) -> Result<FpVar<Fr>, SynthesisError> {
    let keep = |f| fault != Some(f);
    let q = FpVar::new_witness(cs.clone(), || Ok(w.q))?;
    let parity = mirror_bound(
        cs.clone(),
        &q,
        w.q_hint,
        -1024,
        1024,
        keep(Omit::QuotientRange),
    )?[0]
        .clone();
    let r = FpVar::new_witness(cs.clone(), || Ok(field(w.r)))?;
    mirror_bound(cs.clone(), &r, w.r, 0, max_d - 1, keep(Omit::RemainderLow))?;
    mirror_bound(
        cs.clone(),
        &(d - field(1) - &r),
        d_value - 1 - w.r,
        0,
        max_d - 1,
        keep(Omit::RemainderHigh),
    )?;
    // Allocated also when the equality is omitted, to keep the witness layout.
    let recomposed = d * &q + &r;
    if keep(Omit::Division) {
        n.enforce_equal(&recomposed)?;
    }
    let delta = &r * field(2) - d;
    let less = Boolean::new_witness(cs.clone(), || Ok(w.less))?;
    let equal = Boolean::new_witness(cs.clone(), || Ok(w.equal))?;
    let greater = Boolean::new_witness(cs.clone(), || Ok(w.greater))?;
    let l = FpVar::from(less);
    let e = FpVar::from(equal.clone());
    let g = FpVar::from(greater.clone());
    let zero = FpVar::Constant(Fr::ZERO);
    if keep(Omit::SelectorSum) {
        (&l + &e + &g).enforce_equal(&FpVar::Constant(Fr::ONE))?;
    }
    let gap = FpVar::new_witness(cs.clone(), || Ok(field(w.gap)))?;
    mirror_bound(cs, &gap, w.gap, 0, max_d - 1, keep(Omit::GapRange))?;
    // The products are always allocated, so an omitted equality keeps the witness layout.
    let product = (&delta + field(1) + &gap) * l;
    if keep(Omit::LessSign) {
        product.enforce_equal(&zero)?;
    }
    let product = &delta * e;
    if keep(Omit::EqualSign) {
        product.enforce_equal(&zero)?;
    }
    let product = (delta - field(1) - gap) * g;
    if keep(Omit::GreaterSign) {
        product.enforce_equal(&zero)?;
    }
    // Same allocation order as `greater | (equal & parity)`.
    let tie = equal & parity;
    let increment = greater.clone() | tie;
    let increment = if keep(Omit::TieParity) {
        increment
    } else {
        greater
    };
    Ok(q + FpVar::from(increment))
}

/// Finalized matrices and the full assignment `[instance.., witness..]`.
pub(crate) struct Built {
    pub(crate) matrices: ConstraintMatrices<Fr>,
    pub(crate) assignment: Vec<Fr>,
}
pub(crate) fn finish(cs: ConstraintSystemRef<Fr>) -> Built {
    cs.finalize();
    let matrices = cs.to_matrices().expect("matrices");
    let inner = cs.borrow().expect("constraint system");
    let mut assignment = inner.instance_assignment.clone();
    assignment.extend(inner.witness_assignment.iter().copied());
    Built {
        matrices,
        assignment,
    }
}
/// Indices and residuals `<a,z>*<b,z> - <c,z>` of every violated row.
pub(crate) fn violated(matrices: &ConstraintMatrices<Fr>, z: &[Fr]) -> Vec<(usize, Fr)> {
    assert_eq!(
        z.len(),
        matrices.num_instance_variables + matrices.num_witness_variables,
        "assignment layout"
    );
    let eval = |row: &Vec<(Fr, usize)>| row.iter().map(|(c, i)| *c * z[*i]).sum::<Fr>();
    (0..matrices.num_constraints)
        .filter_map(|i| {
            let residual = eval(&matrices.a[i]) * eval(&matrices.b[i]) - eval(&matrices.c[i]);
            (residual != Fr::ZERO).then_some((i, residual))
        })
        .collect()
}

/// n and (optionally) d are public inputs, then the gadget, then a public claimed
/// result constrained equal to the gadget output.
fn round_system(
    n_value: i128,
    d_value: i128,
    d_public: bool,
    claimed: Fr,
    gadget: impl FnOnce(ConstraintSystemRef<Fr>, &FpVar<Fr>, &FpVar<Fr>) -> FpVar<Fr>,
) -> Built {
    let cs = ConstraintSystem::new_ref();
    let n = FpVar::new_input(cs.clone(), || Ok(field(n_value))).expect("n");
    let d = if d_public {
        FpVar::new_input(cs.clone(), || Ok(field(d_value))).expect("d")
    } else {
        FpVar::Constant(field(d_value))
    };
    let output = gadget(cs.clone(), &n, &d);
    FpVar::new_input(cs.clone(), || Ok(claimed))
        .expect("claimed")
        .enforce_equal(&output)
        .expect("output equality");
    finish(cs)
}

struct Case {
    n: i128,
    d: i128,
    d_public: bool,
    max_d: i128,
    fault: Omit,
    adversarial: RoundWitness,
    wrong_output: Fr,
}

/// Returns the real gadget's violated rows under the mutant-admitted assignment.
fn check_round_mutant(case: Case) -> Vec<(usize, Fr)> {
    let Case {
        n,
        d,
        d_public,
        max_d,
        fault,
        adversarial,
        wrong_output,
    } = case;
    let oracle = crate::round_even(n, d).expect("oracle operands");
    assert_ne!(field(oracle), wrong_output, "{fault:?}: not a wrong output");
    let real = round_system(n, d, d_public, field(oracle), |cs, nv, dv| {
        rounded(cs, nv, n, dv, d, max_d).expect("real gadget")
    });
    assert!(violated(&real.matrices, &real.assignment).is_empty());
    // The mirror without a fault is the real gadget, constraint for constraint.
    let mirror = round_system(n, d, d_public, field(oracle), |cs, nv, dv| {
        mirror_rounded(cs, nv, dv, d, max_d, RoundWitness::honest(n, d), None).expect("mirror")
    });
    assert!(
        mirror.matrices == real.matrices,
        "{fault:?}: mirror drifted"
    );
    assert_eq!(mirror.assignment, real.assignment);
    // The mutant admits the adversarial assignment and its wrong output.
    let mutant = round_system(n, d, d_public, wrong_output, |cs, nv, dv| {
        mirror_rounded(cs, nv, dv, d, max_d, adversarial, Some(fault)).expect("mutant")
    });
    assert!(
        violated(&mutant.matrices, &mutant.assignment).is_empty(),
        "{fault:?}: adversarial witness no longer satisfies the mutant"
    );
    // The real gadget rejects exactly that assignment.
    let rows = violated(&real.matrices, &mutant.assignment);
    assert!(
        !rows.is_empty(),
        "{fault:?}: real gadget admits a wrong output"
    );
    rows
}

#[test]
fn division_mutant_admits_an_unrelated_quotient() {
    // RNE(36/4) = 9. Without n = d * q + r: q = 10, r = 0 gives 10.
    let rows = check_round_mutant(Case {
        n: 36,
        d: 4,
        d_public: true,
        max_d: 12,
        fault: Omit::Division,
        adversarial: RoundWitness::honest(40, 4),
        wrong_output: field(10),
    });
    assert_eq!(rows.len(), 1);
}

#[test]
fn remainder_range_mutants_admit_wrong_rounding_that_the_gadget_rejects() {
    // Output-style rounding: public d = 4 (counts sum) with max_d = 12 (proof.rs `output`).
    // RNE(36/4) = 9. Without r >= 0: q = 10, r = -4 gives 10.
    let rows = check_round_mutant(Case {
        n: 36,
        d: 4,
        d_public: true,
        max_d: 12,
        fault: Omit::RemainderLow,
        adversarial: RoundWitness::small(10, -4, true, false, false, 11),
        wrong_output: field(10),
    });
    assert_eq!(
        rows.len(),
        1,
        "only the r >= 0 side of bound(r) fails for r = -4"
    );
    // Without r <= d - 1: q = 7, r = 8 gives 8.
    let rows = check_round_mutant(Case {
        n: 36,
        d: 4,
        d_public: true,
        max_d: 12,
        fault: Omit::RemainderHigh,
        adversarial: RoundWitness::small(7, 8, false, false, true, 11),
        wrong_output: field(8),
    });
    assert_eq!(
        rows.len(),
        2,
        "both sides of bound(d - 1 - r) fail for r = 8"
    );
}

#[test]
fn constant_divisor_still_rejects_negative_remainder_without_low_bound() {
    // With constant d = max_d = 16 (prediction/gradient rounding), r >= 0 is also
    // implied by bound(d - 1 - r, 0, 15) and by the gap range, so omitting
    // bound(r) alone does not admit the classic 104 = 16*7 + (-8) witness
    // (RNE(104/16) = 6). Bounded observation for this witness only.
    let (n, d) = (104, 16);
    let adversarial = RoundWitness::small(7, -8, true, false, false, 31);
    let mutant = round_system(n, d, false, field(7), |cs, nv, dv| {
        mirror_rounded(cs, nv, dv, d, 16, adversarial, Some(Omit::RemainderLow)).expect("mutant")
    });
    assert_eq!(
        violated(&mutant.matrices, &mutant.assignment).len(),
        4,
        "both sides of bound(d - 1 - r) and of bound(gap)"
    );
    assert_eq!(crate::round_even(n, d).expect("oracle"), 6);
}

#[test]
fn gap_range_mutant_flips_rounding_direction() {
    // 17/16: q = 1, r = 1, delta = -14 (round down, RNE = 1). Without the gap range,
    // greater = 1 with gap = delta - 1 = -15 rounds up to 2.
    let rows = check_round_mutant(Case {
        n: 17,
        d: 16,
        d_public: false,
        max_d: 16,
        fault: Omit::GapRange,
        adversarial: RoundWitness::small(1, 1, false, false, true, -15),
        wrong_output: field(2),
    });
    assert_eq!(rows.len(), 2, "both sides of bound(gap) fail for gap = -15");
}

#[test]
fn tie_parity_mutant_rounds_half_down() {
    // 24/16 = 1.5 is a tie with odd q = 1: RNE = 2, the mutant gives 1 with the honest
    // internal witness (a wrong-function mutant: honest completeness also breaks).
    let rows = check_round_mutant(Case {
        n: 24,
        d: 16,
        d_public: false,
        max_d: 16,
        fault: Omit::TieParity,
        adversarial: RoundWitness::honest(24, 16),
        wrong_output: field(1),
    });
    assert_eq!(rows.len(), 1, "only the output equality fails");
    // An even-q tie (8/16, q = 0) does not distinguish the mutant.
    let mutant = round_system(8, 16, false, field(0), |cs, nv, dv| {
        mirror_rounded(
            cs,
            nv,
            dv,
            16,
            16,
            RoundWitness::honest(8, 16),
            Some(Omit::TieParity),
        )
        .expect("mutant")
    });
    assert!(violated(&mutant.matrices, &mutant.assignment).is_empty());
    assert_eq!(crate::round_even(8, 16).expect("oracle"), 0);
}

#[test]
fn selector_mutants_flip_rounding_that_the_gadget_rejects() {
    // 25/16: q = 1, r = 9, delta = 2, RNE = 2. 17/16: q = 1, r = 1, delta = -14, RNE = 1.
    // Each wrong selector gives the other neighbour, and exactly the omitted row fails.
    for (n, fault, adversarial, wrong) in [
        // No selector set: every sign product is zero and nothing is added (truncation).
        (
            25,
            Omit::SelectorSum,
            RoundWitness::small(1, 9, false, false, false, 0),
            1,
        ),
        (
            25,
            Omit::LessSign,
            RoundWitness::small(1, 9, true, false, false, 0),
            1,
        ),
        // `equal` with odd q adds one although delta is not zero.
        (
            17,
            Omit::EqualSign,
            RoundWitness::small(1, 1, false, true, false, 0),
            2,
        ),
        (
            17,
            Omit::GreaterSign,
            RoundWitness::small(1, 1, false, false, true, 0),
            2,
        ),
    ] {
        let rows = check_round_mutant(Case {
            n,
            d: 16,
            d_public: false,
            max_d: 16,
            fault,
            adversarial,
            wrong_output: field(wrong),
        });
        assert_eq!(rows.len(), 1, "{fault:?}: {rows:?}");
    }
}

#[test]
fn quotient_range_mutant_admits_a_wrapped_quotient() {
    // 17/16 with r = 0 instead of 1: q = 17/16 in the field (not an integer), which
    // only the quotient range excludes. The parity bit is then unconstrained.
    // At circuit level the downstream prediction/gradient/update/output bounds are
    // additional checks on this value; this test covers the gadget alone.
    let q = field(17) * field(16).inverse().expect("invertible");
    let adversarial = RoundWitness {
        q,
        q_hint: 0,
        r: 0,
        less: true,
        equal: false,
        greater: false,
        gap: 15,
    };
    let rows = check_round_mutant(Case {
        n: 17,
        d: 16,
        d_public: false,
        max_d: 16,
        fault: Omit::QuotientRange,
        adversarial,
        wrong_output: q,
    });
    assert!(!rows.is_empty());
}

/// Violated rows of the real private circuit for one (possibly adversarial) witness.
fn circuit_rows(circuit: PrivateCircuit) -> Vec<(usize, Fr)> {
    let cs = ConstraintSystem::new_ref();
    circuit
        .generate_constraints(cs.clone())
        .expect("synthesize public test fixture");
    let built = finish(cs);
    violated(&built.matrices, &built.assignment)
}

#[test]
fn input_bounds_are_the_sole_guard_for_out_of_range_private_values() {
    // Consistent RNE witnesses with every intermediate value in range: the only
    // violated row is one side of the input bound, so omitting that bound (the
    // mutant) would admit the witness; `evaluate` rejects each batch.
    let base = Batch {
        w: 8,
        x: [1, 1, 1],
        y: [0, 0, 0],
        counts: [1, 2, 1],
    };
    assert!(circuit_rows(unchecked_circuit(base)).is_empty());
    let probes = [
        Batch {
            w: 33,
            y: [2, 2, 2],
            ..base
        },
        Batch {
            w: -33,
            y: [-2, -2, -2],
            ..base
        },
        Batch {
            x: [-33, 1, 1],
            y: [-16, 0, 0],
            ..base
        },
        Batch {
            x: [33, 1, 1],
            y: [16, 0, 0],
            ..base
        },
        Batch {
            y: [33, 0, 0],
            ..base
        },
        Batch {
            y: [-33, 0, 0],
            ..base
        },
    ];
    for bad in probes {
        assert_eq!(evaluate(&bad).unwrap_err(), ContractError("input-range"));
        let rows = circuit_rows(unchecked_circuit(bad));
        // A 7-bit bound side for -1 sums to 127, a residual of +/-128.
        assert_eq!(rows.len(), 1, "{bad:?}: {rows:?}");
        assert!(
            rows[0].1 == field(128) || rows[0].1 == -field(128),
            "{bad:?}"
        );
    }
}

#[test]
fn count_bounds_reject_zero_and_five() {
    let base = fixture();
    for counts in [[0, 2, 1], [5, 2, 1], [1, 2, 5]] {
        let bad = Batch { counts, ..base };
        assert_eq!(evaluate(&bad).unwrap_err(), ContractError("count-range"));
        // Both 2-bit sides of bound(count, 1, 4) fail; nothing else does.
        assert_eq!(circuit_rows(unchecked_circuit(bad)).len(), 2, "{counts:?}");
    }
}

#[test]
fn output_bound_alone_rejects_81_when_output_equality_is_omitted() {
    // No consistent witness reaches |output| > 80 (a weighted mean of updates bounded
    // by +/-80), so the output bound is checked against a claimed 81/-81 with the
    // existing OmitOutputEquality fault: then the bound is the only guard.
    let b = fixture();
    for output in [81_i64, -81] {
        let mut statement = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
        statement.output = output;
        let honest = PrivateCircuit::new(opening(b), evaluate(&b).expect("eval"), statement);
        assert_eq!(circuit_rows(honest.clone()).len(), 2, "bound and equality");
        let mut mutant = honest;
        mutant.fault = Some(TestFault::OmitOutputEquality);
        let rows = circuit_rows(mutant);
        assert_eq!(rows.len(), 1, "{output}: {rows:?}");
        assert!(rows[0].1 == field(256) || rows[0].1 == -field(256));
        let mut encoded = Statement {
            output,
            ..opening(b).statement(Context::synthetic([5; 32], b.counts), 9)
        };
        assert_eq!(
            Statement::decode(&encoded.encode()).unwrap_err(),
            ContractError("output-range")
        );
        encoded.output = 9;
        assert!(Statement::decode(&encoded.encode()).is_ok());
    }
}

#[test]
fn intermediate_bounds_are_implied_and_each_rejects_one_past_its_limit() {
    // Implied: over the whole input domain no honest intermediate leaves its bound. The
    // prediction, residual and gradient bounds are attained; the update bound (80) is not.
    let round = |n: i128, d: i128| crate::round_even(n, d).expect("bounded operands");
    let mut largest = [0_i128; 4];
    for w in -32..=32_i128 {
        for x in -32..=32_i128 {
            let prediction = round(w * x, 16);
            for y in -32..=32_i128 {
                let residual = prediction - y;
                let gradient = round(residual * x, 16);
                let update = w - round(gradient, 4);
                for (seen, value) in largest
                    .iter_mut()
                    .zip([prediction, residual, gradient, update])
                {
                    *seen = (*seen).max(value.abs());
                }
            }
        }
    }
    assert_eq!(largest, [64, 96, 192, 34]);
    // Enforced: an intermediate can only leave its bound together with an input. The
    // control moves the same input out of range with every intermediate inside, so the
    // extra violated rows belong to the named intermediate bound.
    let base = Batch {
        w: 8,
        x: [1, 1, 1],
        y: [0, 0, 0],
        counts: [1, 2, 1],
    };
    for (name, bad, intermediates, violations) in [
        // Prediction RNE(33*32/16) = 66; residual 34, gradient 68, update 16.
        (
            "prediction",
            Batch {
                w: 33,
                x: [32, 1, 1],
                y: [32, 2, 2],
                ..base
            },
            [66, 34, 68, 16],
            2,
        ),
        // Residual 62 + 35 = 97; gradient RNE(97*31/16) = 188.
        (
            "residual",
            Batch {
                w: 32,
                x: [31, 1, 1],
                y: [-35, 2, 2],
                ..base
            },
            [62, 97, 188, -15],
            2,
        ),
        // Gradient RNE(96*33/16) = 198 with prediction 64 and residual 96.
        (
            "gradient",
            Batch {
                w: 31,
                x: [33, 1, 1],
                y: [-32, 2, 2],
                ..base
            },
            [64, 96, 198, -19],
            2,
        ),
        // Update 81 at all three clients, then the claimed output 81: 1 + 3 + 1 rows.
        (
            "update",
            Batch {
                w: 81,
                x: [0; 3],
                y: [0; 3],
                ..base
            },
            [0, 0, 0, 81],
            5,
        ),
    ] {
        let witness = super::tests::unchecked_witness(&bad);
        let residual = witness.predictions[0] - bad.y[0];
        assert_eq!(
            [
                witness.predictions[0],
                residual,
                witness.gradients[0],
                witness.updates[0]
            ],
            intermediates,
            "{name}"
        );
        assert_eq!(evaluate(&bad).unwrap_err(), ContractError("input-range"));
        let rows = circuit_rows(unchecked_circuit(bad));
        assert_eq!(rows.len(), violations, "{name}: {rows:?}");
    }
    let control = Batch {
        w: 33,
        y: [2, 2, 2],
        ..base
    };
    assert_eq!(circuit_rows(unchecked_circuit(control)).len(), 1);
}

#[test]
fn wrong_domain_input_violates_only_the_domain_equality() {
    // Instance variable 1 is the contract domain (`public_inputs`, first element).
    let b = fixture();
    let statement = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
    assert_eq!(public_inputs(&statement)[0], domain());
    let cs = ConstraintSystem::new_ref();
    PrivateCircuit::new(opening(b), evaluate(&b).expect("eval"), statement)
        .generate_constraints(cs.clone())
        .expect("synthesize");
    let mut built = finish(cs);
    assert!(violated(&built.matrices, &built.assignment).is_empty());
    assert_eq!(built.assignment[1], domain());
    for other in [domain() + field(1), Fr::ZERO, Fr::ONE] {
        built.assignment[1] = other;
        assert_eq!(violated(&built.matrices, &built.assignment).len(), 1);
    }
}
