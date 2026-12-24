//! The witness-chain relation, loaded unchanged by every backend.
const ONE: usize = 0;
const Y: usize = 1;
/// A sparse row: (coefficient, variable index). Indexes 0 and 1 are the instance.
pub type Row = Vec<(i64, usize)>;

pub fn rows(n: usize) -> Vec<[Row; 3]> {
    let word = |i: usize| 2 + i;
    let state = |i: usize| if i == n { Y } else { 1 + n + i };
    let mut rows = vec![[vec![(1, state(1)), (-1, word(0))], vec![(1, ONE)], vec![]]];
    for i in 1..n {
        rows.push([
            vec![(1, state(i))],
            vec![(1, state(i))],
            vec![(1, state(i + 1)), (-1, word(i))],
        ]);
    }
    rows
}

pub fn word(index: usize) -> u64 {
    (index as u64)
        .wrapping_mul(6_364_136_223_846_793_005)
        .wrapping_add(17)
}

/// The same loader for both arkworks generations; only the crate paths differ.
macro_rules! adapter {
    ($name:ident, $ff:ident, $curve:ident, $relations:ident) => {
        pub mod $name {
            use super::{Row, rows, word};
            use $curve::Fr;
            use $ff::{BigInteger, Field, PrimeField};
            use $relations::r1cs::{
                ConstraintSynthesizer, ConstraintSystemRef, LinearCombination, SynthesisError,
                Variable,
            };

            #[derive(Clone)]
            pub struct Chain {
                n: usize,
                values: Vec<Fr>,
            }

            impl Chain {
                /// `changed` flips one bit of that word after the statement is fixed.
                pub fn new(n: usize, changed: Option<usize>) -> Self {
                    let words: Vec<Fr> = (0..n).map(|i| Fr::from(word(i))).collect();
                    let mut states = vec![words[0]];
                    for value in &words[1..] {
                        let last = states[states.len() - 1];
                        states.push(last * last + value);
                    }
                    let y = states[n - 1];
                    let mut values = vec![Fr::from(1_u64), y];
                    values.extend(&words);
                    values.extend(&states[..n - 1]);
                    if let Some(i) = changed {
                        values[2 + i] = Fr::from(word(i) ^ 1);
                    }
                    Self { n, values }
                }

                pub fn y(&self) -> Fr {
                    self.values[1]
                }

                pub fn y_bytes(&self) -> Vec<u8> {
                    self.y().into_bigint_bytes()
                }
            }

            trait Bytes {
                fn into_bigint_bytes(self) -> Vec<u8>;
            }

            impl Bytes for Fr {
                fn into_bigint_bytes(self) -> Vec<u8> {
                    adapter!(@bytes $name, self)
                }
            }

            impl ConstraintSynthesizer<Fr> for Chain {
                fn generate_constraints(
                    self,
                    cs: ConstraintSystemRef<Fr>,
                ) -> Result<(), SynthesisError> {
                    let mut variables = vec![Variable::One];
                    variables.push(cs.new_input_variable(|| Ok(self.y()))?);
                    for value in &self.values[2..] {
                        variables.push(cs.new_witness_variable(|| Ok(*value))?);
                    }
                    let load = |row: &Row| {
                        let mut sum = LinearCombination::zero();
                        for (coefficient, index) in row {
                            let magnitude = Fr::from(coefficient.unsigned_abs());
                            let signed = if *coefficient < 0 { -magnitude } else { magnitude };
                            sum += (signed, variables[*index]);
                        }
                        sum
                    };
                    for [a, b, c] in &rows(self.n) {
                        cs.enforce_constraint(load(a), load(b), load(c))?;
                    }
                    Ok(())
                }
            }

            #[allow(unused_imports)]
            use {BigInteger as _, Field as _, PrimeField as _};
        }
    };
    (@bytes v05, $value:expr) => { $value.into_bigint().to_bytes_le() };
    (@bytes v03, $value:expr) => { $value.into_repr().to_bytes_le() };
}

adapter!(v05, ark_ff, ark_bn254, ark_relations);
adapter!(v03, ark_ff_03, ark_bn254_03, ark_relations_03);
