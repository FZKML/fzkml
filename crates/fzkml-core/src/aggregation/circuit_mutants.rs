//! Test-only omitted-constraint mutants of relation C, the protected-aggregation circuit
//! `super::Circuit` (#36).
//!
//! `Circuit` computes its own honest witness and refuses out-of-range values before it
//! allocates anything, so an adversarial witness cannot be passed to it. `mirror` restates
//! the circuit with injected witness values and at most one omitted constraint. Without a
//! fault its R1CS matrices and assignment are asserted equal to those of `Circuit`, so a
//! mutant's assignment can be checked against the real constraints. For each fault with a
//! counterexample a test asserts three things: the mutant admits the assignment, the
//! statement is false under `holds`, which uses only `local_update` and `commit`, and in
//! `Circuit` exactly the omitted rows fail.
//!
//! This is a finite hand-picked corpus. A fault without a counterexample is recorded as
//! such; neither result is evidence of soundness.
use super::*;
use crate::private::gadget_mutants::{
    Built, Omit, RoundWitness, finish, mirror_bound, mirror_rounded, violated,
};
use ark_relations::r1cs::ConstraintSystem;

/// The omitted constraint. The `Range` faults drop both bit-sum equalities of one `bound`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Fault {
    /// Bits 248 and above of the context input are zero.
    ContextWidth,
    ParentRange,
    FeatureRange,
    LabelRange,
    PredictionRange,
    ResidualRange,
    GradientRange,
    /// `bound(update + 80, 0, 160)`: also the only link from the update to the committed bits.
    MessageLink,
    /// `bound(packed data, 0, 4224)`: also the only link from (x, y) to the committed bits.
    DataLink,
    /// `n == d * q + r` in the rounding of `w * x / 16`, `residual * x / 16`, `gradient / 4`.
    PredictionDivision,
    GradientDivision,
    StepDivision,
    /// The claimed output or data point equals the commitment to the committed bits.
    OutputPoint,
    DataPoint,
}

/// Every free value of the circuit.
#[derive(Clone)]
struct Values {
    context: CircuitField,
    w: i128,
    x: i128,
    y: i128,
    rounds: [RoundWitness; 3],
    /// Values behind the committed bits: update + 80, and the packed (x, y).
    message: i128,
    packed: i128,
    blind: Scalar,
    data_blind: Scalar,
    output: Point,
    data: Point,
}
fn rne(n: i128, d: i128) -> i128 {
    round_even(n, d).unwrap()
}
/// The scalar that `width` low bits of `v` encode; for a value in range, `v` itself.
fn scalar(v: i128, width: u32) -> Scalar {
    Scalar::from(v.rem_euclid(1 << width).unsigned_abs())
}
/// Bits that `bound` allocates for 0..=160 and for 0..=4224.
const MESSAGE_WIDTH: u32 = 8;
const PACKED_WIDTH: u32 = 13;
impl Values {
    /// The honest computation for (w, x, y), without the host's range refusals. `forced`
    /// replaces the result of one rounding step; the later steps follow from it.
    fn of(w: i128, x: i128, y: i128, forced: Option<(usize, i128)>) -> Self {
        let step = |i: usize, n: i128, d: i128| match forced {
            Some((at, result)) if at == i => RoundWitness::honest(result * d, d),
            _ => RoundWitness::honest(n, d),
        };
        let result = |i: usize, n: i128, d: i128| match forced {
            Some((at, result)) if at == i => result,
            _ => rne(n, d),
        };
        let p = result(0, w * x, 16);
        let g = result(1, (p - y) * x, 16);
        let update = w - result(2, g, 4);
        let mut values = Self {
            context: CircuitField::from(5u64),
            w,
            x,
            y,
            rounds: [step(0, w * x, 16), step(1, (p - y) * x, 16), step(2, g, 4)],
            message: update + 80,
            packed: x + 32 + 65 * (y + 32),
            blind: Scalar::from(17u64),
            data_blind: Scalar::from(23u64),
            output: Point::generator(),
            data: Point::generator(),
        };
        values.commit_to_bits();
        values
    }
    /// Set both points to what the circuit computes from the committed bits.
    fn commit_to_bits(&mut self) {
        let low = &self.context.into_bigint().to_bytes_le()[..31];
        self.output = commit(scalar(self.message, MESSAGE_WIDTH), self.blind)
            + Point::generator() * Scalar::from_le_bytes_mod_order(low);
        self.data = commit(scalar(self.packed, PACKED_WIDTH), self.data_blind);
    }
    /// The relation in `specs/aggregation-v2.json`, without the circuit.
    fn holds(&self) -> bool {
        let context = self.context.into_bigint();
        let small = |v: i128| i64::try_from(v).unwrap();
        let Ok(update) = local_update(small(self.w), small(self.x), small(self.y)) else {
            return false;
        };
        !context.to_bits_le()[248..].contains(&true)
            && self.output
                == commit(scalar(i128::from(update) + 80, MESSAGE_WIDTH), self.blind)
                    + Point::generator() * Scalar::from_le_bytes_mod_order(&context.to_bytes_le())
            && self.data
                == commit(
                    scalar(self.x + 32 + 65 * (self.y + 32), PACKED_WIDTH),
                    self.data_blind,
                )
    }
}

fn mirror(v: &Values, fault: Option<Fault>) -> Built {
    let cs = ConstraintSystem::new_ref();
    synthesize(cs.clone(), v, fault).unwrap();
    finish(cs)
}
fn synthesize(
    cs: ConstraintSystemRef<CircuitField>,
    v: &Values,
    fault: Option<Fault>,
) -> std::result::Result<(), SynthesisError> {
    let keep = |f| fault != Some(f);
    let division = |f| (!keep(f)).then_some(Omit::Division);
    let sixteen = FpVar::Constant(field(16));
    let context = FpVar::new_input(cs.clone(), || Ok(v.context))?;
    let context_bits = context.to_bits_le()?;
    if keep(Fault::ContextWidth) {
        for bit in &context_bits[248..] {
            bit.enforce_equal(&Boolean::FALSE)?;
        }
    }
    let w = FpVar::new_input(cs.clone(), || Ok(field(v.w)))?;
    mirror_bound(cs.clone(), &w, v.w, -32, 32, keep(Fault::ParentRange))?;
    let x = FpVar::new_witness(cs.clone(), || Ok(field(v.x)))?;
    let y = FpVar::new_witness(cs.clone(), || Ok(field(v.y)))?;
    mirror_bound(cs.clone(), &x, v.x, -32, 32, keep(Fault::FeatureRange))?;
    mirror_bound(cs.clone(), &y, v.y, -32, 32, keep(Fault::LabelRange))?;
    let p = v.rounds[0].output();
    let prediction = mirror_rounded(
        cs.clone(),
        &(&w * &x),
        &sixteen,
        16,
        16,
        v.rounds[0],
        division(Fault::PredictionDivision),
    )?;
    let enforce = keep(Fault::PredictionRange);
    mirror_bound(cs.clone(), &prediction, p, -64, 64, enforce)?;
    let residual = prediction - y.clone();
    let enforce = keep(Fault::ResidualRange);
    mirror_bound(cs.clone(), &residual, p - v.y, -96, 96, enforce)?;
    let gradient = mirror_rounded(
        cs.clone(),
        &(residual * &x),
        &sixteen,
        16,
        16,
        v.rounds[1],
        division(Fault::GradientDivision),
    )?;
    let g = v.rounds[1].output();
    let enforce = keep(Fault::GradientRange);
    mirror_bound(cs.clone(), &gradient, g, -192, 192, enforce)?;
    let step = mirror_rounded(
        cs.clone(),
        &gradient,
        &FpVar::Constant(field(4)),
        4,
        4,
        v.rounds[2],
        division(Fault::StepDivision),
    )?;
    let update = &w - step;
    let message = &update + field(80);
    let enforce = keep(Fault::MessageLink);
    let message_bits = mirror_bound(cs.clone(), &message, v.message, 0, 160, enforce)?;
    let packed = x + field(32) + (y + field(32)) * field(65);
    let enforce = keep(Fault::DataLink);
    let data_bits = mirror_bound(cs.clone(), &packed, v.packed, 0, 4224, enforce)?;
    let generator = EdwardsVar::new_constant(cs.clone(), Point::generator())?;
    let h = EdwardsVar::new_constant(cs.clone(), h_generator())?;
    let output = EdwardsVar::new_input(cs.clone(), || Ok(v.output))?;
    let data = EdwardsVar::new_input(cs.clone(), || Ok(v.data))?;
    let expected = generator.scalar_mul_le(message_bits.iter())?
        + h.scalar_mul_le(private_bits(cs.clone(), v.blind)?.iter())?
        + generator.scalar_mul_le(context_bits[..248].iter())?;
    if keep(Fault::OutputPoint) {
        output.enforce_equal(&expected)?;
    }
    let expected = generator.scalar_mul_le(data_bits.iter())?
        + h.scalar_mul_le(private_bits(cs, v.data_blind)?.iter())?;
    if keep(Fault::DataPoint) {
        data.enforce_equal(&expected)?;
    }
    Ok(())
}

/// The real circuit on the honest fixture (w, x, y) = (8, 16, 16).
fn real() -> Built {
    let v = honest();
    let cs = ConstraintSystem::new_ref();
    Circuit {
        context: v.context,
        w: 8,
        x: 16,
        y: 16,
        blind: v.blind,
        data_blind: v.data_blind,
        output: v.output,
        data: v.data,
    }
    .generate_constraints(cs.clone())
    .unwrap();
    finish(cs)
}
fn honest() -> Values {
    Values::of(8, 16, 16, None)
}

#[test]
fn mirror_without_a_fault_is_the_real_circuit() {
    let (real, mirror) = (real(), mirror(&honest(), None));
    assert!(mirror.matrices == real.matrices, "mirror drifted");
    assert_eq!(mirror.assignment, real.assignment);
    assert!(violated(&real.matrices, &real.assignment).is_empty());
    assert!(honest().holds());
}

/// Rows of `Circuit` that fail under `v`, after checking that the mutant admits `v` and
/// that `v` is not in the relation.
fn counterexample(real: &Built, fault: Fault, v: &Values) -> usize {
    let mutant = mirror(v, Some(fault));
    assert!(
        violated(&mutant.matrices, &mutant.assignment).is_empty(),
        "{fault:?}: the mutant does not admit the witness"
    );
    assert!(!v.holds(), "{fault:?}: the statement is true");
    let rows = violated(&real.matrices, &mutant.assignment).len();
    let omitted = real.matrices.num_constraints - mutant.matrices.num_constraints;
    assert!(
        (1..=omitted).contains(&rows),
        "{fault:?}: {rows} rows fail, {omitted} were omitted"
    );
    rows
}

#[test]
fn each_omitted_constraint_of_relation_c_admits_a_false_statement() {
    let real = real();
    let changed = |change: fn(&mut Values)| {
        let mut v = honest();
        change(&mut v);
        v
    };
    let wide_context = changed(|v| {
        v.context += CircuitField::from_bigint(ark_ff::BigInt::new([0, 0, 0, 1 << 56])).unwrap();
        // The circuit commits to the low 248 bits only, so the output stays the same.
        v.commit_to_bits();
    });
    assert!(wide_context.output == honest().output);
    let out_of_range_feature = Values::of(0, 33, 0, None);
    // Without the range of x, one data commitment opens to two different records.
    assert!(out_of_range_feature.data == Values::of(0, -32, 1, None).data);
    let other_message = changed(|v| {
        v.message += 1;
        v.commit_to_bits();
    });
    let other_data = changed(|v| {
        v.packed += 1;
        v.commit_to_bits();
    });
    let cases = [
        (Fault::ContextWidth, wide_context, 1),
        (Fault::ParentRange, Values::of(33, 0, 0, None), 1),
        (Fault::ParentRange, Values::of(-33, 0, 0, None), 1),
        (Fault::FeatureRange, out_of_range_feature, 1),
        (Fault::FeatureRange, Values::of(0, -33, 1, None), 1),
        (Fault::MessageLink, other_message, 2),
        (Fault::DataLink, other_data, 2),
        // The honest steps give 8, -8 and -2. Each case claims another result for one step.
        (
            Fault::PredictionDivision,
            Values::of(8, 16, 16, Some((0, 12))),
            1,
        ),
        (
            Fault::GradientDivision,
            Values::of(8, 16, 16, Some((1, -4))),
            1,
        ),
        (Fault::StepDivision, Values::of(8, 16, 16, Some((2, -3))), 1),
        (
            Fault::OutputPoint,
            changed(|v| v.output += Point::generator()),
            2,
        ),
        (
            Fault::DataPoint,
            changed(|v| v.data += Point::generator()),
            2,
        ),
    ];
    for (fault, values, rows) in cases {
        assert_eq!(counterexample(&real, fault, &values), rows, "{fault:?}");
    }
}

/// These bounds follow from others, so omitting one alone admits nothing new here. Each
/// still rejects a value past its limit in its own row.
#[test]
fn implied_bounds_of_relation_c_have_no_counterexample() {
    let real = real();
    // (fault, w, x, y, rows that fail in the real circuit)
    let cases = [
        // y = 33 and y = -33 also leave the packed range, whatever x is.
        (Fault::LabelRange, 0, -32, 33, 2),
        (Fault::LabelRange, 0, 32, -33, 2),
        // Prediction 66 needs w = 33; residual 97 needs y < -32; gradient 198 needs x = 33.
        (Fault::PredictionRange, 33, 32, 0, 2),
        (Fault::ResidualRange, 32, 31, -35, 3),
        (Fault::GradientRange, 31, 33, -32, 2),
    ];
    for (fault, w, x, y, rows) in cases {
        let values = Values::of(w, x, y, None);
        assert!(!values.holds());
        let mutant = mirror(&values, Some(fault));
        let failing = violated(&real.matrices, &mutant.assignment).len();
        assert_eq!(failing, rows, "{fault:?}");
        // One of those rows is the omitted one; the others still reject the witness.
        let left = violated(&mutant.matrices, &mutant.assignment).len();
        assert_eq!(left, rows - 1, "{fault:?}");
    }
    // Prediction and residual bounds leave y in +/-160; there no y outside +/-32 packs
    // into 0..=4224 for any x in range. So the label bound is implied.
    for y in (-160..=160_i128).filter(|y| y.abs() > 32) {
        for x in -32..=32 {
            assert!(!(0..=4224).contains(&(x + 32 + 65 * (y + 32))));
        }
    }
    // Over all inputs in range the other three stay within their limits.
    for w in -32..=32_i128 {
        for x in -32..=32 {
            let p = rne(w * x, 16);
            assert!(p.abs() <= 64);
            for y in -32..=32 {
                assert!((p - y).abs() <= 96 && rne((p - y) * x, 16).abs() <= 192);
            }
        }
    }
}
