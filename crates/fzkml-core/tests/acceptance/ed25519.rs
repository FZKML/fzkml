//! Ed25519 known answers and rejections. Uses only `ed25519_dalek` and `std`, and builds
//! keys from bytes, so the file also compiles alone against another version
//! (`docs/DEPENDENCY-ACCEPTANCE.md`, "Try a candidate version").
use ed25519_dalek::{Signature, Signer, SigningKey, Verifier, VerifyingKey};

fn unhex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).unwrap())
        .collect()
}
fn array<const N: usize>(text: &str) -> [u8; N] {
    unhex(text).try_into().unwrap()
}

/// RFC 8032 section 7.1, tests 1 to 3: secret key, public key, message, signature.
const RFC8032: [[&str; 4]; 3] = [
    [
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ],
    [
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ],
    [
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ],
];
/// Group order L, little-endian.
const ORDER: &str = "edd3f55c1a631258d69cf7a2def9de1400000000000000000000000000000010";

#[test]
fn rfc8032_keys_and_signatures_are_byte_identical() {
    for [secret, public, message, signature] in RFC8032 {
        let key = SigningKey::from_bytes(&array(secret));
        let message = unhex(message);
        assert_eq!(key.verifying_key().to_bytes(), array::<32>(public));
        assert_eq!(key.sign(&message).to_bytes(), array::<64>(signature));
        let public = VerifyingKey::from_bytes(&array(public)).unwrap();
        let signature = Signature::from_bytes(&array(signature));
        public.verify_strict(&message, &signature).unwrap();
    }
}

#[test]
fn wrong_key_message_and_every_changed_signature_bit_are_refused() {
    let [_, public, message, signature] = RFC8032[2];
    let (message, good) = (unhex(message), array::<64>(signature));
    let key = |text| VerifyingKey::from_bytes(&array(text)).unwrap();
    let signature = Signature::from_bytes(&good);
    for other in [RFC8032[0][1], RFC8032[1][1]] {
        assert!(key(other).verify_strict(&message, &signature).is_err());
    }
    assert!(key(public).verify_strict(b"\xaf\x83", &signature).is_err());
    for bit in 0..512 {
        let mut changed = good;
        changed[bit / 8] ^= 1 << (bit % 8);
        let changed = Signature::from_bytes(&changed);
        assert!(
            key(public).verify_strict(&message, &changed).is_err(),
            "{bit}"
        );
    }
}

/// `S + L` satisfies the same group equation. Accepting it would give a second signature
/// for one message, so certificate and contribution digests would no longer be unique.
#[test]
fn signature_with_unreduced_scalar_is_refused() {
    for [_, public, message, signature] in RFC8032 {
        let mut changed = array::<64>(signature);
        let mut carry = 0u16;
        for (byte, order) in changed[32..].iter_mut().zip(unhex(ORDER)) {
            let sum = u16::from(*byte) + u16::from(order) + carry;
            *byte = sum as u8;
            carry = sum >> 8;
        }
        assert_eq!(carry, 0);
        let public = VerifyingKey::from_bytes(&array(public)).unwrap();
        let changed = Signature::from_bytes(&changed);
        assert!(public.verify_strict(&unhex(message), &changed).is_err());
        assert!(public.verify(&unhex(message), &changed).is_err());
    }
}

/// Key and R are both the identity and S is zero: the plain equation holds for every
/// message. The control shows `verify` accepts it, so the refusal is `verify_strict`'s.
#[test]
fn small_order_key_is_refused_only_by_the_strict_check() {
    let mut identity = [0; 32];
    identity[0] = 1;
    let public = VerifyingKey::from_bytes(&identity).unwrap();
    let mut forged = [0; 64];
    forged[0] = 1;
    let forged = Signature::from_bytes(&forged);
    for message in [b"one".as_slice(), b"another"] {
        assert!(public.verify(message, &forged).is_ok());
        assert!(public.verify_strict(message, &forged).is_err());
    }
}

#[test]
fn bytes_that_are_not_a_curve_point_are_no_key() {
    let mut refused = 0;
    for y in 0u8..=255 {
        let mut bytes = [0; 32];
        bytes[0] = y;
        refused += usize::from(VerifyingKey::from_bytes(&bytes).is_err());
    }
    let mut two = [0; 32];
    two[0] = 2;
    assert!(VerifyingKey::from_bytes(&two).is_err());
    assert_eq!(refused, REFUSED_SMALL_Y);
}
/// How many of the 256 encodings y = 0..=255 with sign bit 0 are not on the curve; from
/// the curve equation in Python integers (`tests/test_dependency_acceptance.py`).
const REFUSED_SMALL_Y: usize = 128;

/// Release certificates of `specs/vectors/receipts-v2` (key epoch 3 then 4, round 0 then
/// 1): authority key, signed certificate ID, signature. Repeated here as plain bytes so a
/// candidate version is tried on real historical signatures without the rest of the crate.
pub const CERTIFICATES: [[&str; 3]; 4] = [
    [
        "bd5d2f47b2f11fa3aa8f8a3844b9f72559f663b9082f4301efd3e1457b85f27d",
        "fb3fa66c6c2666acfe0020a1231388909690d57ec5ceb93b4d37be5fdd5157bd",
        "bd0ff32b2bea7f785ea775c31b08d282e79892e614d741f582e1ee998746e57bfb531273e6369cb512616acf5548b099f4c4a3a8f7d2bce064844270a9ce6301",
    ],
    [
        "5ac2f4a20ddb54a90504d6101517c6ba5ed6360cb574994a35cd68fd79613ca7",
        "5f38f9d75aef284c03dc94a2567a07d8119d6ffe1dbcdd4c451524efab38a2be",
        "7ae557b9077645fabef97e3d9cbb71dfada7a373e3f09149a7b2bf32e3dbf781cb463d79baedcd38aca93536aae1a30e9ff0e3c79de456a15bfbde9c67df5e0b",
    ],
    [
        "59648878e9c565b2f89e46f37ba3fd1b5baaedb865ef58a02fc9e05a2f4ba44f",
        "14f03502f00b3cd8a1c27822f0eb38a8b6793990288d4c6876002aee2da1e5f7",
        "1ca3c37281e2dcf346568729e34d1a579a1779589e72b7db8fccc2ed762fcb9e9523de674621f0b1c2b0de3b1eae646c03751152dde3bfd2071f3dfbe5ef840b",
    ],
    [
        "c8c61d35414ed3bfc39c86a664eacfaf3cb10ecf97982e7d5af537bb3e44774d",
        "b987477fe46e90efcc42b90fc36fec6212941f593e537ac472ac3ee8b27cbf09",
        "f1f23d622a0a06f5fd223ace93918d2c3d53a5c28ca50cbcfaab5f92756f19115dd984bd4fdbc7923dcda24577b2745b41b00c9267ee7f453c9630cae5f66e06",
    ],
];

#[test]
fn historical_certificate_signatures_verify_only_with_their_own_key() {
    for (i, [_, id, signature]) in CERTIFICATES.iter().enumerate() {
        let signature = Signature::from_bytes(&array(signature));
        for (j, [authority, ..]) in CERTIFICATES.iter().enumerate() {
            let key = VerifyingKey::from_bytes(&array(authority)).unwrap();
            assert_eq!(key.verify_strict(&unhex(id), &signature).is_ok(), i == j);
        }
    }
}
