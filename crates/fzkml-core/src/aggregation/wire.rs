//! Client-to-recipient packet encryption (OS-28 (#216), `specs/packet-encoding-v1.json`).
//!
//! HPKE base mode (RFC 9180) with DHKEM(X25519, HKDF-SHA256), HKDF-SHA256 and
//! ChaCha20-Poly1305, info `fzkml-packet-v1`, from the `hpke` crate (DEC-8). The
//! associated data binds context id, client serial, contribution body and recipient
//! index; the recipient recomputes it from its own context, the received contribution
//! and its own index, so a frame moved to another context, client, contribution or
//! recipient does not open. UNREVIEWED: the construction is proposed in the spec with
//! `confirmed_by_reviewer: false`; no independent cryptographic reviewer is named
//! (#107, DEC-10). Static recipient keys, no forward secrecy; sizes and timing are
//! visible. Neither `SealedPacket` nor `RecipientEncryptionKey` is `Serialize`, and
//! `Packet` stays without `Debug` and `Serialize`.
use super::crypto::{scalar_bytes, scalar_decode};
use super::roles::Packet;
use super::{Context, Contribution, Id, Result, ensure, hash};
use crate::ContractError;
use hpke::aead::{AeadTag, ChaCha20Poly1305};
use hpke::kdf::HkdfSha256;
use hpke::kem::X25519HkdfSha256;
use hpke::{Deserializable, Kem as _, OpModeR, OpModeS, Serializable};
use rand::RngCore;

type Kem = X25519HkdfSha256;
type EncappedKey = <Kem as hpke::Kem>::EncappedKey;
type PrivateKey = <Kem as hpke::Kem>::PrivateKey;
type PublicKey = <Kem as hpke::Kem>::PublicKey;

/// Format byte of the plaintext and of the frame.
pub const PACKET_FORMAT: u8 = 1;
/// Plaintext: format byte, share, blind (canonical compressed BabyJubJub scalars).
pub const PACKET_PLAINTEXT_BYTES: usize = 1 + 2 * 32;
/// Exact sealed frame: format, recipient index, encapsulated key, ciphertext with tag.
pub const PACKET_FRAME_BYTES: usize = 1 + 1 + 32 + PACKET_PLAINTEXT_BYTES + 16;
/// Upper bound checked before anything else; a longer frame is never parsed.
pub const PACKET_FRAME_LIMIT: usize = 256;
const INFO: &[u8] = b"fzkml-packet-v1";
const AAD_DOMAIN: &str = "sealed-packet-aad-v1";
const ENC: std::ops::Range<usize> = 2..34;
const CIPHERTEXT: std::ops::Range<usize> = 34..34 + PACKET_PLAINTEXT_BYTES;
const TAG: std::ops::Range<usize> = 34 + PACKET_PLAINTEXT_BYTES..PACKET_FRAME_BYTES;

/// `rand` 0.8's `OsRng` behind the `rand_core` 0.9 traits that `hpke` 0.13 takes.
struct SystemRng;
impl hpke::rand_core::RngCore for SystemRng {
    fn next_u32(&mut self) -> u32 {
        rand::rngs::OsRng.next_u32()
    }
    fn next_u64(&mut self) -> u64 {
        rand::rngs::OsRng.next_u64()
    }
    fn fill_bytes(&mut self, dest: &mut [u8]) {
        rand::rngs::OsRng.fill_bytes(dest)
    }
}
impl hpke::rand_core::CryptoRng for SystemRng {}

/// SHA-256 over the domain `sealed-packet-aad-v1` and the canonical JSON of
/// (context id, serial, contribution body, recipient index), as `hash()`.
pub(super) fn associated_data(context: Id, serial: Id, body: Id, recipient: u8) -> Result<Id> {
    hash(AAD_DOMAIN, &(context, serial, body, recipient))
}

/// A recipient's X25519 HPKE secret key. No `Debug`, `Serialize` or `Clone`; the bytes
/// leave only through `to_bytes` for the recipient's own 0600 key file.
///
/// ```compile_fail,E0277
/// use fzkml_core::aggregation::RecipientEncryptionKey;
/// fn needs_debug<T: std::fmt::Debug>(_: &T) {}
/// needs_debug(&RecipientEncryptionKey::generate());
/// ```
///
/// ```compile_fail,E0277
/// use fzkml_core::aggregation::RecipientEncryptionKey;
/// fn needs_serialize<T: serde::Serialize>(_: &T) {}
/// needs_serialize(&RecipientEncryptionKey::generate());
/// ```
///
/// Control: the public key is plain bytes.
///
/// ```
/// use fzkml_core::aggregation::RecipientEncryptionKey;
/// fn needs_debug<T: std::fmt::Debug>(_: &T) {}
/// needs_debug(&RecipientEncryptionKey::generate().public_key());
/// ```
pub struct RecipientEncryptionKey(PrivateKey);
impl RecipientEncryptionKey {
    pub fn generate() -> Self {
        Self(Kem::gen_keypair(&mut SystemRng).0)
    }
    pub fn from_bytes(secret: &[u8; 32]) -> Result<Self> {
        PrivateKey::from_bytes(secret)
            .map(Self)
            .map_err(|_| ContractError("sealed-packet-recipient"))
    }
    pub fn to_bytes(&self) -> [u8; 32] {
        self.0.to_bytes().into()
    }
    /// The public key a client seals to (carried, certified, in the run manifest).
    pub fn public_key(&self) -> [u8; 32] {
        Kem::sk_to_pk(&self.0).to_bytes().into()
    }
}

/// Opaque per-recipient sealed frame (`specs/packet-encoding-v1.json#/frame`). Holder
/// rule: the client until the addressed recipient acknowledges, then only that
/// recipient. Never logged; the coordinator endpoint refuses it. `Debug` prints only
/// the length and recipient index.
#[derive(Clone, PartialEq, Eq)]
pub struct SealedPacket(Vec<u8>);
impl std::fmt::Debug for SealedPacket {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SealedPacket")
            .field("bytes", &self.0.len())
            .field("recipient", &self.recipient())
            .finish()
    }
}
impl SealedPacket {
    /// Seal `packet` to its addressed recipient's HPKE public key. The associated data
    /// is taken from the packet's own context, serial, body and recipient index.
    pub fn seal(packet: &Packet, recipient_key: &[u8; 32]) -> Result<Self> {
        let mut plaintext = [0u8; PACKET_PLAINTEXT_BYTES];
        plaintext[0] = PACKET_FORMAT;
        plaintext[1..33].copy_from_slice(&scalar_bytes(packet.share)?);
        plaintext[33..65].copy_from_slice(&scalar_bytes(packet.blind)?);
        let aad = associated_data(packet.context, packet.serial, packet.body, packet.recipient)?;
        Self::seal_plaintext(plaintext, packet.recipient, &aad, recipient_key)
    }
    /// HPKE single-shot seal of an encoded plaintext (tests use it to build frames whose
    /// authenticated plaintext is malformed).
    pub(super) fn seal_plaintext(
        mut plaintext: [u8; PACKET_PLAINTEXT_BYTES],
        recipient: u8,
        aad: &[u8],
        recipient_key: &[u8; 32],
    ) -> Result<Self> {
        ensure((1..=3).contains(&recipient), "sealed-packet-recipient")?;
        let public = PublicKey::from_bytes(recipient_key)
            .map_err(|_| ContractError("sealed-packet-recipient"))?;
        // A low-order recipient key makes the X25519 output all-zero; HPKE refuses it.
        let (enc, tag) =
            hpke::single_shot_seal_in_place_detached::<ChaCha20Poly1305, HkdfSha256, Kem, _>(
                &OpModeS::Base,
                &public,
                INFO,
                &mut plaintext,
                aad,
                &mut SystemRng,
            )
            .map_err(|_| ContractError("sealed-packet-recipient"))?;
        let mut out = Vec::with_capacity(PACKET_FRAME_BYTES);
        out.push(PACKET_FORMAT);
        out.push(recipient);
        out.extend_from_slice(&enc.to_bytes());
        out.extend_from_slice(&plaintext);
        out.extend_from_slice(&tag.to_bytes());
        debug_assert_eq!(out.len(), PACKET_FRAME_BYTES);
        Ok(Self(out))
    }
    /// Structural checks only, before any decryption: size limit, format byte, exact
    /// length (ciphertext = plaintext + 16-byte tag) and a recipient index in 1..=3.
    pub fn from_bytes(bytes: Vec<u8>) -> Result<Self> {
        ensure(bytes.len() <= PACKET_FRAME_LIMIT, "sealed-packet-size")?;
        ensure(
            bytes.first() == Some(&PACKET_FORMAT),
            "sealed-packet-format",
        )?;
        ensure(bytes.len() == PACKET_FRAME_BYTES, "sealed-packet-size")?;
        ensure((1..=3).contains(&bytes[1]), "sealed-packet-recipient")?;
        Ok(Self(bytes))
    }
    pub fn as_bytes(&self) -> &[u8] {
        &self.0
    }
    /// The addressed recipient index from the frame header (bound by the AAD).
    pub fn recipient(&self) -> u8 {
        self.0.get(1).copied().unwrap_or(0)
    }
    /// Open as recipient `index` with its HPKE secret key. The associated data is
    /// recomputed from `context`, `contribution` and `index`; nothing is rebound.
    pub fn open(
        &self,
        secret: &RecipientEncryptionKey,
        context: &Context,
        contribution: &Contribution,
        index: u8,
    ) -> Result<Packet> {
        // Constructed only by `seal` or `from_bytes`, so the length is exact here.
        ensure(
            (1..=3).contains(&index) && self.recipient() == index,
            "sealed-packet-recipient",
        )?;
        let context = context.id()?;
        let serial = contribution.credential.serial;
        let body = contribution.body()?;
        let aad = associated_data(context, serial, body, index)?;
        let b = &self.0;
        let enc = EncappedKey::from_bytes(&b[ENC])
            .map_err(|_| ContractError("sealed-packet-authentication"))?;
        let tag = AeadTag::<ChaCha20Poly1305>::from_bytes(&b[TAG])
            .map_err(|_| ContractError("sealed-packet-authentication"))?;
        let mut buffer = [0u8; PACKET_PLAINTEXT_BYTES];
        buffer.copy_from_slice(&b[CIPHERTEXT]);
        hpke::single_shot_open_in_place_detached::<ChaCha20Poly1305, HkdfSha256, Kem>(
            &OpModeR::Base,
            &secret.0,
            &enc,
            INFO,
            &mut buffer,
            &aad,
            &tag,
        )
        .map_err(|_| ContractError("sealed-packet-authentication"))?;
        let decoded = (|| {
            ensure(buffer[0] == PACKET_FORMAT, "sealed-packet-format")?;
            let scalar = |range: std::ops::Range<usize>| {
                scalar_decode(&buffer[range])
                    .map_err(|_| ContractError("sealed-packet-scalar-encoding"))
            };
            Ok((scalar(1..33)?, scalar(33..65)?))
        })();
        let (share, blind) = decoded?;
        Ok(Packet {
            context,
            serial,
            body,
            recipient: index,
            share,
            blind,
        })
    }
}
