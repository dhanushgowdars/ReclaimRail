"""Seeds from a public random number that nobody could know when the lock was published.

The number comes from drand's "quicknet" network, which signs one numbered round every three
seconds. Its signature is checked here with the public key written below, so it does not matter
who delivered the file: a relay, a browser or a person. There is no network code here.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Final

# As published in drand's own client, https://github.com/drand/drand-client, lib/defaults.ts.
CHAIN: Final[Mapping[str, Any]] = {
    "network": "drand quicknet",
    "chain_hash": "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971",
    "public_key": (
        "83cf0f2896adee7eb8b5f01fcad3912212c437e0073e911fb90022d3e760183c"
        "8c4b450b6a0a6c3ac6a5776a2d1064510d1fec758c921cc22b0e17e63aaf4bcb"
        "5ed66304de9cf809bd274ca73bab4af5a6e9c76a4bc09e76eae8991ef5ece45a"
    ),
    "group_hash": "f477d5c89f21a17c863a7f937c6a6d15859414d2be09cd448d4279af331c5d3e",
    "scheme": "bls-unchained-g1-rfc9380",
    "beacon_id": "quicknet",
    "genesis_time": 1_692_803_367,
    "period_seconds": 3,
}
SIGNATURE_DOMAIN: Final = b"BLS_SIG_BLS12381G1_XMD:SHA-256_SSWU_RO_NUL_"
SEED_DOMAIN: Final = "reclaimrail/final-evaluation/v1"


class RandomnessError(RuntimeError):
    """The number cannot be used. It is never replaced by another round."""


def chain_hash(chain: Mapping[str, Any] = CHAIN) -> str:
    """drand names a network by the hash of its own facts, so the facts prove each other."""
    return sha256(
        int(chain["period_seconds"]).to_bytes(4, "big")
        + int(chain["genesis_time"]).to_bytes(8, "big")
        + bytes.fromhex(chain["public_key"])
        + bytes.fromhex(chain["group_hash"])
        + str(chain["beacon_id"]).encode()
    ).hexdigest()


def time_of(number: int) -> datetime:
    """When a round is published. Round 1 is published at the start of the network."""
    seconds = CHAIN["genesis_time"] + (number - 1) * CHAIN["period_seconds"]
    return datetime.fromtimestamp(seconds, UTC)


def first_round_from(moment: datetime) -> int:
    """The first round that is published at this moment or after it."""
    if moment.tzinfo is None:
        raise ValueError("The moment needs a time zone")
    start = datetime.fromtimestamp(CHAIN["genesis_time"], UTC)
    if moment < start:
        raise ValueError("The network did not exist yet")
    return -((start - moment) // timedelta(seconds=CHAIN["period_seconds"])) + 1


def signature_is_valid(number: int, signature: str) -> bool:
    # A development tool, not a part of the product: only the final evaluation needs it.
    from py_ecc.bls.g2_primitives import subgroup_check
    from py_ecc.bls.hash_to_curve import hash_to_G1
    from py_ecc.bls.point_compression import decompress_G1, decompress_G2
    from py_ecc.bls.typing import G1Compressed, G2Compressed
    from py_ecc.fields import optimized_bls12_381_FQ12 as FQ12
    from py_ecc.optimized_bls12_381.optimized_curve import G2, is_inf, neg
    from py_ecc.optimized_bls12_381.optimized_pairing import final_exponentiate, pairing

    key = bytes.fromhex(CHAIN["public_key"])
    try:
        raw = bytes.fromhex(signature)
        if len(raw) != 48:
            return False
        signed = decompress_G1(G1Compressed(int.from_bytes(raw, "big")))
        public = decompress_G2(
            G2Compressed((int.from_bytes(key[:48], "big"), int.from_bytes(key[48:], "big")))
        )
    except ValueError:
        return False
    if is_inf(signed) or not (subgroup_check(signed) and subgroup_check(public)):
        return False
    message = sha256(number.to_bytes(8, "big")).digest()
    point = hash_to_G1(message, SIGNATURE_DOMAIN, sha256)  # type: ignore[arg-type]
    both = pairing(G2, signed, final_exponentiate=False) * pairing(
        neg(public), point, final_exponentiate=False
    )
    return bool(final_exponentiate(both) == FQ12.one())


def checked_record(answer: Mapping[str, Any], number: int) -> dict[str, Any]:
    """The answer of a drand relay, reduced to what is proven. Anything doubtful is refused."""
    if chain_hash() != CHAIN["chain_hash"]:
        raise RandomnessError("The written network facts do not belong together")
    if answer.get("round") != number:
        raise RandomnessError(f"This is round {answer.get('round')}, the lock names {number}")
    signature = str(answer.get("signature", "")).lower()
    if not signature_is_valid(number, signature):
        raise RandomnessError("drand did not sign this. Ask another relay for the same round")
    value = sha256(bytes.fromhex(signature)).hexdigest()
    if answer.get("randomness") not in (None, value):
        raise RandomnessError("The random number does not follow from the signature")
    return {
        "chain_hash": CHAIN["chain_hash"],
        "round": number,
        "published_at": time_of(number).isoformat(),
        "signature": signature,
        "randomness": value,
    }


def derive_seeds(lock_sha256: str, record: Mapping[str, Any], sets: int) -> tuple[str, ...]:
    """The lock is part of the text, so another lock would give other purchases."""
    checked = checked_record(record, record["round"])
    if len(lock_sha256) != 64:
        raise ValueError("The whole hash of the lock is needed")
    seeds = tuple(
        f"final-{number:02d}-"
        + sha256(
            "|".join(
                (
                    SEED_DOMAIN,
                    lock_sha256,
                    checked["chain_hash"],
                    str(checked["round"]),
                    checked["randomness"],
                    f"{number:02d}",
                )
            ).encode()
        ).hexdigest()[:32]
        for number in range(1, sets + 1)
    )
    if len({seed[-32:] for seed in seeds}) != sets:
        raise RandomnessError("Two sets got the same number")
    return seeds
