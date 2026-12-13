//! OS-03 (#192) across processes, through the public binaries only: `fzkml-keys setup`
//! writes the parameters (process 1), this test process loads the proving key from disk
//! and proves as a client (process 2), and a verifier-only copy of the registry is used by
//! `fzkml-verify contribution` (process 3). Rotation, revocation, a missing verifying key
//! and a registry entry for another relation are checked the same way. Research setup:
//! whoever ran `setup` can forge proofs.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, Envelope, FIRST_V2_KEY_EPOCH, KeyRegistry,
    Parameters, Profile, RecipientEncryptionKey, State, Witness, hex,
};
use rand::rngs::OsRng;
use serde_json::{Value, json};
use std::path::{Path, PathBuf};
use std::process::Command;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}
fn profile_path() -> PathBuf {
    root().join("specs/profiles/pilot-a1.json")
}
fn tempdir() -> PathBuf {
    let mut id = [0u8; 16];
    rand::RngCore::fill_bytes(&mut OsRng, &mut id);
    let path = std::env::temp_dir().join(format!("fzkml-keys-cli-{}", hex(&id)));
    std::fs::create_dir(&path).unwrap();
    path
}
/// Runs a binary; returns its exit code and parsed stdout (Null when empty).
fn run(bin: &str, args: &[&str]) -> (Option<i32>, Value) {
    let out = Command::new(bin).args(args).output().unwrap();
    let value = if out.stdout.is_empty() {
        Value::Null
    } else {
        serde_json::from_slice(&out.stdout).unwrap()
    };
    (out.status.code(), value)
}
fn keys(args: &[&str]) -> (Option<i32>, Value) {
    run(env!("CARGO_BIN_EXE_fzkml-keys"), args)
}
fn verify(keys: &Path, round: &Path, envelope: &Path) -> (Option<i32>, Value) {
    run(
        env!("CARGO_BIN_EXE_fzkml-verify"),
        &[
            "contribution",
            "--profile",
            profile_path().to_str().unwrap(),
            "--keys",
            keys.to_str().unwrap(),
            "--round",
            round.to_str().unwrap(),
            "--envelope",
            envelope.to_str().unwrap(),
        ],
    )
}
fn setup(dir: &Path, epoch: u32) -> (Option<i32>, Value) {
    keys(&[
        "setup",
        "--profile",
        profile_path().to_str().unwrap(),
        "--epoch",
        &epoch.to_string(),
        "--out",
        dir.to_str().unwrap(),
    ])
}
/// Copies the registry without proving keys, as a verifier would hold it.
fn publish(private: &Path, public: &Path) {
    let _ = std::fs::remove_dir_all(public);
    std::fs::create_dir(public).unwrap();
    let mut registry = KeyRegistry::load(private).unwrap();
    for record in &mut registry.keys {
        for name in [&record.verifying_key, &record.setup_record] {
            std::fs::copy(private.join(name), public.join(name)).unwrap();
        }
        record.proving_key = None;
    }
    registry.save(public).unwrap();
}
fn id(text: &Value) -> [u8; 32] {
    let text = text.as_str().unwrap();
    std::array::from_fn(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap())
}

struct Round {
    client: Client,
    issuer: [u8; 32],
    authority: [u8; 32],
    recipients: [[u8; 32]; 3],
    encryption: [[u8; 32]; 3],
}
impl Round {
    fn new() -> Self {
        let issuer = SigningKey::generate(&mut OsRng);
        let key = SigningKey::generate(&mut OsRng);
        let credential = Credential::issue(
            &issuer,
            [1; 32],
            [11; 32],
            key.verifying_key().to_bytes(),
            0,
            1000,
        )
        .unwrap();
        Self {
            client: Client::new(key, credential).unwrap(),
            issuer: issuer.verifying_key().to_bytes(),
            authority: SigningKey::generate(&mut OsRng).verifying_key().to_bytes(),
            recipients: std::array::from_fn(|_| {
                SigningKey::generate(&mut OsRng).verifying_key().to_bytes()
            }),
            encryption: std::array::from_fn(|_| RecipientEncryptionKey::generate().public_key()),
        }
    }
    fn context(&self, proof_key: [u8; 32], key_epoch: u32) -> Context {
        Context {
            version: CONTEXT_VERSION,
            profile_digest: Profile::pinned_digest(),
            relation_id: Parameters::relation_id().unwrap(),
            key_epoch,
            session: [8; 32],
            round: 0,
            parent: State::new(8),
            clients: [[1; 32], [2; 32], [3; 32]],
            weights: [1, 2, 1],
            recipients: self.recipients,
            recipient_encryption_keys: self.encryption,
            issuer: self.issuer,
            authority: self.authority,
            proof_key,
            dimensions: 1,
            encoding: "dense-rne-offset80-v1".into(),
            max_corrupt_recipients: 1,
            max_unavailable_recipients: 1,
            max_contributions_per_entity: 1,
            supersedes: None,
            expires_at: u64::from(u32::MAX),
            parent_release: None,
        }
    }
    /// Writes the trusted round file for `context`.
    fn write_round(&self, path: &Path, context: &Context) {
        let round = json!({"round_version": 1, "key_epoch": context.key_epoch, "context": context});
        std::fs::write(path, serde_json::to_vec(&round).unwrap()).unwrap();
    }
    /// Proves as client 1 with the proving key read from `private` and writes the envelope.
    fn write_envelope(&self, private: &Path, key_id: &Value, context: &Context, path: &Path) {
        let registry = KeyRegistry::load(private).unwrap();
        let record = registry
            .keys
            .iter()
            .find(|r| Some(r.key_id.as_str()) == key_id.as_str())
            .unwrap();
        let (parameters, _) =
            Parameters::load(&private.join(record.proving_key.as_ref().unwrap())).unwrap();
        let (c, _) = self
            .client
            .contribute(context, &parameters, Witness::new(16, 16))
            .unwrap();
        let profile = Profile::pilot_a1().unwrap();
        let envelope = Envelope::new(&profile, context.key_epoch, context, c).unwrap();
        std::fs::write(path, serde_json::to_vec(&envelope).unwrap()).unwrap();
    }
}

fn code(result: &(Option<i32>, Value)) -> (Option<i32>, &str) {
    (result.0, result.1["code"].as_str().unwrap_or(""))
}

#[test]
fn keys_resolve_by_relation_and_epoch_across_processes() {
    let (private, public) = (tempdir(), tempdir().join("public"));
    let work = tempdir();
    let epoch = FIRST_V2_KEY_EPOCH;

    // Process 1: setup writes parameters for epoch 3; `show` reports the key ID that the
    // verifying key hashes to.
    let first = setup(&private, epoch);
    assert_eq!(first.0, Some(0), "{}", first.1);
    assert_eq!(first.1["key_epoch"], epoch);
    assert_eq!(
        first.1["relation_id"],
        hex(&Parameters::relation_id().unwrap())
    );
    let shown = keys(&["show", private.to_str().unwrap()]);
    assert_eq!(shown.0, Some(0));
    assert_eq!(shown.1["keys"][0]["key_id"], first.1["key_id"]);
    assert_eq!(
        shown.1["keys"][0]["verifying_key_sha256"],
        first.1["key_id"]
    );
    // A second active key for the same relation and epoch is refused.
    assert_eq!(
        code(&setup(&private, epoch)),
        (Some(3), "key-registry-duplicate")
    );
    // Epochs 1 and 2 belong to relation v1.
    assert_eq!(code(&setup(&private, 2)), (Some(3), "key-epoch-mismatch"));

    // Process 2 (this one): prove from the stored proving key. Process 3: verify with a
    // verifier-only copy of the registry.
    let round = Round::new();
    let k3 = id(&first.1["key_id"]);
    let context3 = round.context(k3, epoch);
    let (round3, envelope3) = (work.join("round-3.json"), work.join("envelope-3.json"));
    round.write_round(&round3, &context3);
    round.write_envelope(&private, &first.1["key_id"], &context3, &envelope3);
    publish(&private, &public);
    let accepted = verify(&public, &round3, &envelope3);
    assert_eq!(accepted.0, Some(0), "{}", accepted.1);
    assert_eq!(accepted.1["key_epoch"], epoch);
    assert_eq!(accepted.1["proof_key"], first.1["key_id"]);
    // Restart: a second verifier process gives the same verdict bytes.
    assert_eq!(verify(&public, &round3, &envelope3), accepted);

    // Rotation: epoch 4 gets its own key. The epoch-3 contribution still verifies for its
    // epoch-3 round, and is refused for a round opened under epoch 4.
    let second = setup(&private, epoch + 1);
    assert_eq!(second.0, Some(0), "{}", second.1);
    assert_ne!(second.1["key_id"], first.1["key_id"]);
    publish(&private, &public);
    let context4 = round.context(id(&second.1["key_id"]), epoch + 1);
    let (round4, envelope4) = (work.join("round-4.json"), work.join("envelope-4.json"));
    round.write_round(&round4, &context4);
    round.write_envelope(&private, &second.1["key_id"], &context4, &envelope4);
    assert_eq!(verify(&public, &round3, &envelope3).0, Some(0));
    assert_eq!(verify(&public, &round4, &envelope4).0, Some(0));
    assert_eq!(
        code(&verify(&public, &round4, &envelope3)),
        (Some(3), "key-epoch-mismatch")
    );
    assert_eq!(
        code(&verify(&public, &round3, &envelope4)),
        (Some(3), "key-epoch-mismatch")
    );

    // Revocation, recorded by `fzkml-keys revoke` in the verifier's registry.
    let revoked = keys(&[
        "revoke",
        public.to_str().unwrap(),
        "--key-id",
        first.1["key_id"].as_str().unwrap(),
    ]);
    assert_eq!(revoked.0, Some(0), "{}", revoked.1);
    assert_eq!(
        code(&verify(&public, &round3, &envelope3)),
        (Some(3), "revoked-proof-key")
    );
    assert_eq!(verify(&public, &round4, &envelope4).0, Some(0));

    // A registry entry naming another relation for the epoch-4 key is a mismatch.
    let mut registry: Value =
        serde_json::from_slice(&std::fs::read(public.join("registry.json")).unwrap()).unwrap();
    let entry = registry["keys"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|k| k["key_id"] == second.1["key_id"])
        .unwrap();
    entry["relation_id"] = hex(&[9; 32]).into();
    let edited = work.join("edited");
    std::fs::create_dir(&edited).unwrap();
    for file in std::fs::read_dir(&public).unwrap() {
        let file = file.unwrap().path();
        std::fs::copy(&file, edited.join(file.file_name().unwrap())).unwrap();
    }
    std::fs::write(
        edited.join("registry.json"),
        serde_json::to_vec_pretty(&registry).unwrap(),
    )
    .unwrap();
    assert_eq!(
        code(&verify(&edited, &round4, &envelope4)),
        (Some(3), "key-epoch-mismatch")
    );

    // A registered key whose verifying-key file is missing: local I/O, exit 2, no verdict.
    let registry = KeyRegistry::load(&public).unwrap();
    let record = registry
        .keys
        .iter()
        .find(|r| Some(r.key_id.as_str()) == second.1["key_id"].as_str())
        .unwrap();
    std::fs::remove_file(public.join(&record.verifying_key)).unwrap();
    assert_eq!(verify(&public, &round4, &envelope4), (Some(2), Value::Null));
    let shown = keys(&["show", public.to_str().unwrap()]);
    assert_eq!(shown, (Some(2), Value::Null));
    // No registry at all: usage, exit 2.
    assert_eq!(
        verify(&work.join("absent"), &round4, &envelope4),
        (Some(2), Value::Null)
    );

    for dir in [private, public.parent().unwrap().to_path_buf(), work] {
        std::fs::remove_dir_all(dir).unwrap();
    }
}

/// A named edit of the registry rows, and the expected (exit, code) from `fzkml-verify`
/// and from `fzkml-keys show`.
type StaleRow = (
    &'static str,
    fn(&mut [Value]),
    (Option<i32>, &'static str),
    (Option<i32>, &'static str),
);

/// #192 (S01-007): a stale registry row is refused with the same code by
/// `fzkml-verify` (resolution) and `fzkml-keys show`, as `specs/key-file-v1.md` lists.
/// Audit-only fields (`parameters_id`, `setup_record`, `setup_record_sha256`) are not read
/// by resolution; `show` checks the setup-record digest. Edits a copy of the checked-in,
/// verifier-only pilot-a1 key directory; the epoch-3 row is the one `positive-001` uses.
#[test]
fn registry_stale_row_refused_consistently() {
    let vectors = root().join("specs/vectors/pilot-a1");
    let source = vectors.join("keys");
    let directory = tempdir();
    let dir = directory.join("keys");
    let cases: [StaleRow; 7] = [
        ("unchanged", |_| {}, (Some(0), "accepted"), (Some(0), "ok")),
        (
            "row names the e4 verifying file",
            |k| k[0]["verifying_key"] = k[1]["verifying_key"].clone(),
            (Some(3), "key-file-digest"),
            (Some(3), "key-file-digest"),
        ),
        (
            "epochs swapped between rows",
            |k| {
                k[0]["key_epoch"] = 4.into();
                k[1]["key_epoch"] = 3.into();
            },
            (Some(3), "key-epoch-mismatch"),
            (Some(3), "key-epoch-mismatch"),
        ),
        (
            "backend stale",
            |k| k[0]["backend"] = "groth16-bn254-arkworks-0.6".into(),
            (Some(3), "key-epoch-mismatch"),
            (Some(3), "key-epoch-mismatch"),
        ),
        (
            "setup record digest stale",
            |k| k[0]["setup_record_sha256"] = "00".repeat(32).into(),
            (Some(0), "accepted"),
            (Some(3), "key-file-digest"),
        ),
        (
            "parameters_id stale",
            |k| k[0]["parameters_id"] = "00".repeat(32).into(),
            (Some(0), "accepted"),
            (Some(0), "ok"),
        ),
        (
            "setup record names a missing file",
            |k| k[0]["setup_record"] = "setup-missing.json".into(),
            (Some(0), "accepted"),
            (Some(2), "no verdict"),
        ),
    ];
    for (name, edit, verify_expected, show_expected) in cases {
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir(&dir).unwrap();
        for entry in std::fs::read_dir(&source).unwrap() {
            let entry = entry.unwrap();
            std::fs::copy(entry.path(), dir.join(entry.file_name())).unwrap();
        }
        let mut registry: Value =
            serde_json::from_slice(&std::fs::read(dir.join("registry.json")).unwrap()).unwrap();
        let rows = registry["keys"].as_array_mut().unwrap();
        assert_eq!(
            (rows[0]["key_epoch"].as_u64(), rows[1]["key_epoch"].as_u64()),
            (Some(3), Some(4))
        );
        edit(rows);
        std::fs::write(
            dir.join("registry.json"),
            serde_json::to_vec(&registry).unwrap(),
        )
        .unwrap();
        let verified = verify(
            &dir,
            &vectors.join("round.json"),
            &vectors.join("positive-001/envelope.json"),
        );
        let verdict = match &verified {
            (Some(0), _) => "accepted",
            (_, Value::Null) => "no verdict",
            (_, value) => value["code"].as_str().unwrap(),
        };
        assert_eq!((verified.0, verdict), verify_expected, "verify: {name}");
        let shown = keys(&["show", dir.to_str().unwrap()]);
        let verdict = match &shown {
            (Some(0), _) => "ok",
            (_, Value::Null) => "no verdict",
            (_, value) => value["code"].as_str().unwrap(),
        };
        assert_eq!((shown.0, verdict), show_expected, "show: {name}");
    }
    std::fs::remove_dir_all(directory).unwrap();
}
