//! Client-to-recipient packet frame. STAND-IN for OS-28 (#216), which specifies the
//! reviewed encoding and its public-key encryption. This frame is NOT encrypted:
//! confidentiality rests on the 0700 socket directory and 0600 store files of one host
//! user (OS-11 (#199) "same-host sockets give no network confidentiality").
//! The frame binds context id, serial, contribution body and recipient index, which
//! `open` checks against the caller's expectation. It has no Debug or Serialize.
use super::crypto::{scalar_bytes, scalar_decode};
use super::roles::Packet;
use super::{Contribution, Id, Result, ensure};

const MAGIC: &[u8; 8] = b"FZKPKT01";
/// Exact frame length: magic, three ids, recipient byte, two scalars.
pub const PACKET_FRAME_BYTES: usize = 8 + 3 * 32 + 1 + 2 * 32;

/// Opaque per-recipient frame. Holder rule: the client until acknowledged, then only
/// the addressed recipient. Never logged; never accepted by the coordinator endpoint.
pub struct SealedPacket(Vec<u8>);
impl SealedPacket {
    pub fn seal(packet: &Packet) -> Result<Self> {
        let mut out = Vec::with_capacity(PACKET_FRAME_BYTES);
        out.extend_from_slice(MAGIC);
        out.extend_from_slice(&packet.context);
        out.extend_from_slice(&packet.serial);
        out.extend_from_slice(&packet.body);
        out.push(packet.recipient);
        out.extend_from_slice(&scalar_bytes(packet.share)?);
        out.extend_from_slice(&scalar_bytes(packet.blind)?);
        Ok(Self(out))
    }
    pub fn from_bytes(bytes: Vec<u8>) -> Result<Self> {
        ensure(
            bytes.len() == PACKET_FRAME_BYTES && bytes.starts_with(MAGIC),
            "packet-frame-encoding",
        )?;
        Ok(Self(bytes))
    }
    pub fn as_bytes(&self) -> &[u8] {
        &self.0
    }
    pub fn recipient(&self) -> u8 {
        self.0[8 + 96]
    }
    /// Open for `recipient`; the frame must name this contribution and context.
    pub fn open(&self, context: Id, recipient: u8, contribution: &Contribution) -> Result<Packet> {
        let b = &self.0;
        let id = |at: usize| -> Id { b[at..at + 32].try_into().unwrap_or([0; 32]) };
        ensure(
            id(8) == context
                && id(40) == contribution.credential.serial
                && id(72) == contribution.body()?
                && b[104] == recipient,
            "private-payload-routing",
        )?;
        Ok(Packet {
            context,
            serial: id(40),
            body: id(72),
            recipient,
            share: scalar_decode(&b[105..137])?,
            blind: scalar_decode(&b[137..169])?,
        })
    }
}
