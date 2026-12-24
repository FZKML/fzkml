//! Groth16 verification of relation v2 and the point and scalar encodings it reads.
use crate::{Context, ContractError, Contribution, Id, Result, ensure, hash};
use alloc::boxed::Box;
use alloc::vec;
use alloc::vec::Vec;
use ark_bn254::{Bn254, Fr as CircuitField};
use ark_ec::{AffineRepr, CurveGroup};
#[cfg(feature = "hosted")]
use ark_ed_on_bn254::Fr as Scalar;
use ark_ed_on_bn254::{EdwardsAffine, EdwardsProjective as Point};
use ark_ff::PrimeField;
use ark_groth16::{Groth16, PreparedVerifyingKey, Proof};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use once_cell::race::OnceBox;

/// Relation v2 identifier: `hash("protected-relation-v2", text of
/// specs/aggregation-v2.json)` (DEC-7). Bound in every `Context`.
pub fn relation_id() -> Result<Id> {
    static ID: OnceBox<Result<Id>> = OnceBox::new();
    *ID.get_or_init(|| {
        Box::new(hash(
            "protected-relation-v2",
            &include_str!("../../../specs/aggregation-v2.json"),
        ))
    })
}
/// The parent model as a public input: `v` as a field element. The prover's copy is
/// `fzkml_core::proof::field`; a test there compares the two.
pub fn field(v: i64) -> CircuitField {
    if v >= 0 {
        CircuitField::from(v as u64)
    } else {
        -CircuitField::from(v.unsigned_abs())
    }
}
pub fn encode_point(point: Point) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    point
        .into_affine()
        .serialize_compressed(&mut out)
        .map_err(|_| ContractError("point-encoding"))?;
    Ok(out)
}
pub fn decode_point(bytes: &[u8]) -> Result<Point> {
    ensure(bytes.len() == 32, "point-length")?;
    let point = EdwardsAffine::deserialize_compressed(bytes)
        .map(|p| p.into_group())
        .map_err(|_| ContractError("point-subgroup-encoding"))?;
    // The decoder ignores the sign bit when x = 0, so the identity has two encodings;
    // only the one `encode_point` writes is accepted (#35, noncanonical encodings).
    ensure(encode_point(point)? == bytes, "point-subgroup-encoding")?;
    Ok(point)
}
#[cfg(feature = "hosted")]
pub fn context_scalar(context: &Context) -> Result<Scalar> {
    Ok(Scalar::from_le_bytes_mod_order(&context.id()?[..31]))
}
pub fn context_field(context: &Context) -> Result<CircuitField> {
    Ok(CircuitField::from_le_bytes_mod_order(&context.id()?[..31]))
}

pub fn verify_proof(
    vk: &PreparedVerifyingKey<Bn254>,
    key_id: Id,
    context: &Context,
    contribution: &Contribution,
) -> Result<bool> {
    context.validate()?;
    ensure(
        context.proof_key == key_id && contribution.context == context.id()?,
        "proof-context",
    )?;
    ensure(contribution.proof.len() == 128, "proof-length")?;
    let output = decode_point(&contribution.output)?.into_affine();
    let data = decode_point(&contribution.data)?.into_affine();
    let proof = Proof::<Bn254>::deserialize_compressed(contribution.proof.as_slice())
        .map_err(|_| ContractError("proof-canonical-encoding"))?;
    // An element with the infinity flag decodes to the identity whatever its x bits, so
    // the decoder alone accepts noncanonical proofs; re-encode and compare, as the
    // private-transition envelope does (`private.rs`, `noncanonical-proof`).
    let mut canonical = Vec::with_capacity(128);
    proof
        .serialize_compressed(&mut canonical)
        .map_err(|_| ContractError("proof-canonical-encoding"))?;
    ensure(canonical == contribution.proof, "proof-canonical-encoding")?;
    let public = vec![
        context_field(context)?,
        field(context.parent.model),
        output.x,
        output.y,
        data.x,
        data.y,
    ];
    Groth16::<Bn254>::verify_proof(vk, &proof, &public)
        .map_err(|_| ContractError("private-transition-verification"))
}
